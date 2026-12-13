"""Private, single-session bridge for the desktop UI and local models."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import argparse
import json
import os
import re
import secrets
import signal
import shutil
import sys
import tempfile
import threading
import time
import traceback

from exports import pdf_file, midi_file
from projects import CHORD, KEY, MAX_CHORDS, MAX_PROJECT, MAX_NOTES, project_stream, read_project

ROOT = Path(__file__).resolve().parent
SAMPLE = ROOT / "sample"
MAX_UPLOAD = 512 * 1024 * 1024
MAX_HISTORY = 32
TYPES = {"pdf":"application/pdf", "mid":"audio/midi", "musicxml":"application/vnd.recordare.musicxml+xml",
         "wav":"audio/wav","svg":"image/svg+xml", "html":"text/html", "js":"text/javascript","css":"text/css"}

def clean_title(text):
    return " ".join("".join(c for c in str(text) if c.isprintable()).split())[:80] or "Untitled"

class Cancelled(Exception):
    pass

def adjusted(data, values):
    if not isinstance(values, dict):
        raise ValueError("Expected a score adjustment.")
    result = data.copy()
    for key, low, high in [("bpm",30,300), ("offset",0,min(data["duration"]-.01,10))]:
        number = float(values.get(key,data[key]))
        if not low <= number <= high:
            raise ValueError(f"Check the {key} value.")
        result[key] = number
    result["meter"] = int(values.get("meter",data["meter"]))
    if result["meter"] not in (2,3,4,5,6,7):
        raise ValueError("Use 2 to 7 quarter notes per bar.")
    result["title"] = clean_title(values.get("title",data["title"]))
    if "key" in values:
        if not KEY.fullmatch(values["key"]):
            raise ValueError("Choose a major or minor key.")
        result["key"] = values["key"]
    if "meter" in values:
        result["meterSet"] = True
    if "bpm" in values:
        result["assumedTempo"] = False
    if "chords" in values:
        if len(values["chords"]) > MAX_CHORDS:
            raise ValueError("The score contains too many chords.")
        chords = []
        for item in values["chords"]:
            name = str(item["name"])
            time = float(item["time"])
            if not 0 <= time <= result["duration"] or not CHORD.fullmatch(name):
                raise ValueError("Check the chord names and their times.")
            chords.append(dict(time=time,name=name))
        result["chords"] = sorted(chords,key=lambda c:c["time"])
    if "notes" in values:
        part = values.get("part")
        result["parts"] = [p.copy() for p in data["parts"]]
        line = next((p for p in result["parts"] if p["id"] == part),None)
        if line is None:
            raise ValueError("Select a part to edit its notes.")
        if len(values["notes"]) + sum(len(p["notes"]) for p in data["parts"] if p["id"] != part) > MAX_NOTES:
            raise ValueError("The score contains too many notes.")
        notes = []
        for item in values["notes"]:
            start,end = float(item["start"]),float(item["end"])
            pitch,v = int(item["pitch"]),int(item["velocity"])
            if not (0 <= start < end <= data["duration"]+.001 and 1 <= v <= 127 and
                    (pitch in [36,38,42] if part=="drums" else 21 <= pitch <= 108)):
                raise ValueError("Check note pitches, start times and durations.")
            notes.append(dict(start=start,end=end,pitch=pitch,velocity=v))
        line["notes"] = sorted(notes,key=lambda n:n["start"])
    return result

class Studio:
    def __init__(self, directory):
        self.directory = directory
        self.lock = threading.RLock()
        self.renderer = ThreadPoolExecutor(1,thread_name_prefix="engraving")
        self.cancel = threading.Event()
        self.revision = 0
        self.opening = False
        self.job = {"state":"ready"}
        self.folder = SAMPLE
        self.demo()

    def demo(self):
        self.install(json.loads((SAMPLE / "score.json").read_text(encoding="utf8")), SAMPLE)

    def install(self, data, folder):
        with self.lock:
            old = self.folder
            self.folder = folder
            self.past, self.future = [], []
            self._set_score(data)
            if old != SAMPLE and old != folder:
                shutil.rmtree(old,ignore_errors=True)

    def _set_score(self, data):
        self.data = data
        self.revision += 1
        self.cache = {}
        self.job = {"state":"ready"}

    def adjust(self, values):
        with self.lock:
            updated = adjusted(self.data, values)
            if updated == self.data:
                return
            self.past.append(self.data)
            self.future.clear()
            self._set_score(updated)
            # adjusted() replaces edited lists and shares the others. Bound
            # both history depth and the number of retained note/chord records.
            del self.past[:-MAX_HISTORY]
            seen = set()
            budget = 2 * MAX_NOTES
            for i in range(len(self.past) - 1, -1, -1):
                old = self.past[i]
                for events in [old["chords"], *(p["notes"] for p in old["parts"])]:
                    if id(events) not in seen:
                        seen.add(id(events))
                        budget -= len(events)
                if budget < 0:
                    del self.past[:i + 1]
                    break

    def restore(self, redo=False):
        with self.lock:
            source, target = (self.future, self.past) if redo else (self.past, self.future)
            if source:
                target.append(self.data)
                self._set_score(source.pop())

    def snapshot(self):
        with self.lock:
            return dict(self.data, revision=self.revision, demo=self.folder==SAMPLE,
                        canUndo=bool(self.past), canRedo=bool(self.future),
                        parts=[dict(id=p["id"],name=p["name"],weak=p.get("weak",False),
                                    count=len(p["notes"])) for p in self.data["parts"]])

    def progress(self, pct, label):
        if self.cancel.is_set():
            raise Cancelled
        self.job = dict(state="working",progress=int(pct),label=label)

    def worker(self, source, folder, title):
        try:
            from transcribe import analyze
            result = analyze(source,folder,title,self.progress)
            self.progress(99,"Writing sheet music")
            self.install(result,folder)
        except Cancelled:
            self.job = {"state":"cancelled"}
        except Exception as exc:
            traceback.print_exc()
            message = str(exc) if isinstance(exc, ValueError) else "Analysis failed. Try a different recording."
            self.job = dict(state="error",message=message)
        finally:
            source.unlink(missing_ok=True)
            if self.folder != folder:
                shutil.rmtree(folder, ignore_errors=True)

    def rendering(self, part):
        with self.lock:
            if part not in self.cache:
                def engrave(data):
                    from score import render_score
                    return render_score(data, part)
                # An isolated renderer avoids sharing the toolkit across request threads.
                self.cache[part] = self.renderer.submit(engrave,self.data)
            future = self.cache[part]
        return future.result()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self, status, mime, length, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        for key,value in (headers or {}).items():
            self.send_header(key,value)
        self.end_headers()

    def send(self, content, ext="json", status=200):
        if ext=="json":
            content = json.dumps(content,allow_nan=False)
        if isinstance(content,str):
            content = content.encode("utf8")
        self.respond(status,TYPES.get(ext,"application/json"),len(content))
        if self.command != "HEAD":
            self.wfile.write(content)

    def audio(self, filename):
        with filename.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            start, end = 0, size-1
            headers = {"Accept-Ranges":"bytes"}
            match = re.fullmatch(r"bytes=(\d*)-(\d*)",self.headers.get("Range",""))
            if match:
                first,last = match.groups()
                if first:
                    start,end = int(first), min(int(last or end),end)
                else:
                    start = max(0,size-int(last or 0))
                if start > end:
                    self.respond(416,"audio/wav",0,{"Content-Range":f"bytes */{size}"})
                    return
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            count = end-start+1
            self.respond(206 if match else 200,"audio/wav",count,headers)
            if self.command == "HEAD":
                return
            stream.seek(start)
            while count:
                block = stream.read(min(count,256*1024))
                if not block:
                    break
                self.wfile.write(block)
                count -= len(block)

    def get(self, path):
        studio = self.server.studio
        if path in ("","app.js","style.css"):
            filename = ROOT / "ui" / (path or "index.html")
            return self.send(filename.read_bytes(),filename.suffix[1:])
        if path == "score":
            return self.send(studio.snapshot())
        if path == "job":
            return self.send(studio.job)
        if path == "export/all.cadence":
            with ExitStack() as handles:
                with studio.lock:
                    size, blocks = project_stream(studio.data, studio.folder, handles)
                self.respond(200, "application/vnd.cadence-project", size)
                if self.command != "HEAD":
                    for block in blocks:
                        self.wfile.write(block)
                return
        match = re.fullmatch(r"(pages|page|notes|export)/([a-z]+)(?:/(\d+))?(?:\.(wav|pdf|musicxml|mid|svg))?",path)
        if match:
            mode,part,idx,ext = match.groups()
            with studio.lock:
                data,folder = studio.data, studio.folder
            line = next((p for p in data["parts"] if p["id"]==part),None)
            if part!="all" and line is None:
                return self.send({"message":"Unknown part"},status=404)
            if mode=="notes" and line:
                return self.send(line["notes"])
            if mode=="export" and ext=="wav":
                return self.audio(folder/(part+".wav"))
            if mode=="export" and ext=="mid":
                return self.send(midi_file(data,part),"mid")
            xml,pages = studio.rendering(part)
            if mode=="pages":
                from score_map import measures
                return self.send({"count":len(pages), "bars":measures(pages)})
            if mode=="page" and idx and int(idx)<len(pages):
                return self.send(pages[int(idx)],"svg")
            if mode=="export" and ext=="musicxml":
                return self.send(xml,ext)
            if mode=="export" and ext=="pdf":
                return self.send(pdf_file(data["title"],pages),ext)
        self.send({"message":"Not found"},status=404)

    def open_project(self, length):
        studio = self.server.studio
        with studio.lock:
            if studio.opening or studio.job["state"] == "working":
                return self.send({"message":"Another song is loading."}, status=409)
            studio.opening = True
        # Keep current playback and score reads available during large uploads.
        folder = None
        try:
            self.connection.settimeout(30)
            folder = Path(tempfile.mkdtemp(dir=studio.directory))
            score = read_project(self.rfile, length, folder)
            with studio.lock:
                studio.install(score, folder)
                folder = None
                snapshot = studio.snapshot()
        finally:
            if folder is not None:
                shutil.rmtree(folder, ignore_errors=True)
            with studio.lock:
                studio.opening = False
        self.send(snapshot)

    def post(self,path,params):
        studio = self.server.studio
        length = int(self.headers.get("Content-Length",0))
        if path=="project":
            if length < 0 or length > MAX_PROJECT:
                return self.send({"message":"Choose a Cadence project up to 1 GiB."},status=413)
            return self.open_project(length)
        if length < 0 or length > MAX_UPLOAD:
            return self.send({"message":"Choose a file smaller than 512 MB."},status=413)
        with studio.lock:
            if studio.opening:
                return self.send({"message":"A project is opening."},status=409)
            if path=="cancel":
                studio.cancel.set()
                return self.send({})
            if studio.job["state"]=="working":
                return self.send({"message":"An analysis is already running."},status=409)
            if path=="demo":
                studio.demo()
                return self.send(studio.snapshot())
            if path in ("undo", "redo"):
                studio.restore(redo=path=="redo")
                return self.send(studio.snapshot())
            if path=="adjust":
                if not 0 < length < 8*1024*1024:
                    raise ValueError("Invalid score size.")
                values = json.loads(self.rfile.read(length))
                studio.adjust(values)
                return self.send(studio.snapshot())
            if path not in ("import","recording"):
                return self.send({"message":"Unknown command"},status=404)
            folder = Path(tempfile.mkdtemp(dir=studio.directory))
            try:
                source = folder/"input"
                title = clean_title(params.get("title",["Recording"])[0])
                if path=="import":
                    if not length:
                        raise ValueError("The file is empty.")
                    with source.open("wb") as f:
                        while length:
                            chunk=self.rfile.read(min(1024*1024,length))
                            if not chunk:
                                raise ValueError("The transfer stopped early.")
                            f.write(chunk)
                            length -= len(chunk)
                else:
                    capture = studio.directory/"capture.wav"
                    if not capture.exists():
                        raise ValueError("No recording was found.")
                    capture.replace(source)
                studio.cancel.clear()
                studio.progress(0,"Loading analysis tools")
                threading.Thread(target=studio.worker,args=(source,folder,title),daemon=True).start()
            except Exception:
                shutil.rmtree(folder,ignore_errors=True)
                raise
        self.send({"state":"working"})

    def dispatch(self):
        try:
            url = urlsplit(self.path)
            origin = self.server.origin
            if (self.headers.get("Host")!=origin[7:] or not url.path.startswith(self.server.prefix)
                    or self.headers.get("Origin",origin)!=origin):
                return self.send({"message":"Invalid session"},status=403)
            path = url.path[len(self.server.prefix):]
            if self.command=="POST":
                return self.post(path,parse_qs(url.query))
            return self.get(path)
        except (BrokenPipeError,ConnectionResetError):
            return
        except (ValueError,KeyError,TypeError,OverflowError) as error:
            self.send({"message":str(error)},status=400)
        except Exception:
            traceback.print_exc()
            self.send({"message":"Could not prepare this score."},status=500)

    do_GET = do_HEAD = do_POST = dispatch

def create_server(folder):
    studio = Studio(folder)
    server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
    server.studio = studio
    server.origin = f"http://127.0.0.1:{server.server_port}"
    server.prefix = f"/{secrets.token_urlsafe(24)}/"
    return server

def wait_for_host_exit():
    """The host keeps its end of an otherwise empty pipe open for its lifetime."""
    if sys.platform != "win32":
        while sys.stdin.buffer.read(1):
            pass
        return

    import _winapi
    import msvcrt
    # A pending CRT read locks descriptor 0. Native libraries can inspect
    # that descriptor while importing NumPy, freezing the entire interpreter.
    # Check the Windows handle directly, without starting a blocking read.
    pipe = msvcrt.get_osfhandle(sys.stdin.fileno())
    while True:
        try:
            _winapi.PeekNamedPipe(pipe)
        except BrokenPipeError:
            return
        time.sleep(.25)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--session",type=Path)
    parser.add_argument("--parent",type=int)
    parser.add_argument("--watch-stdin", action="store_true")
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="cadence-") as directory:
        session = args.session or Path(directory)
        server = create_server(session)
        def stop(*_):
            threading.Thread(target=server.shutdown,daemon=True).start()
        signal.signal(signal.SIGTERM, stop)
        if args.watch_stdin:
            # The Windows host owns the other end of this pipe. The pipe also
            # closes if the window crashes, unlike the Windows parent PID.
            def watch_input():
                try:
                    wait_for_host_exit()
                finally:
                    stop()
            threading.Thread(target=watch_input,daemon=True).start()
        if args.parent:
            def check_parent():
                while os.getppid() == args.parent:
                    time.sleep(1)
                stop()
            threading.Thread(target=check_parent,daemon=True).start()
        print(server.origin+server.prefix,flush=True)
        try:
            server.serve_forever()
        finally:
            server.server_close()
            server.studio.renderer.shutdown(wait=False,cancel_futures=True)
            if server.studio.folder != SAMPLE:
                shutil.rmtree(server.studio.folder,ignore_errors=True)

if __name__ == "__main__":
    main()
