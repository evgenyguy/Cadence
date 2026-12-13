"""Exercise the shipped inference and score pipeline using the bundled demo."""

from contextlib import ExitStack
import http.client
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.parse import urlsplit
import wave
import xml.etree.ElementTree as ET


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class WebView:
    """Small DevTools client for the one test window on the hosted runner."""

    def __init__(self, port):
        import websocket
        self.serial = 0
        for attempt in range(6):
            try:
                pages = self.read(port, "/json/list")
            except OSError as exc:
                if not attempt:
                    print("Test bridge connection", type(exc).__name__, exc.errno)
                pages = []
            if not attempt:
                print("Test WebView2 pages found", len(pages))
            for item in pages:
                url = item.get("url", "")
                ws = item.get("webSocketDebuggerUrl", "")
                if not re.fullmatch(r"http://127\.0\.0\.1:\d{1,5}/[a-zA-Z0-9_-]{24,64}/", url):
                    continue
                if not re.fullmatch(rf"ws://(?:127\.0\.0\.1|localhost):{port}/devtools/page/[\w-]+", ws):
                    continue
                self.base = urlsplit(url)
                self.socket = websocket.create_connection(ws, timeout=10, suppress_origin=True,
                                                          http_no_proxy=["127.0.0.1", "localhost"])
                return
            time.sleep(0.3)
        raise RuntimeError("Could not attach to the hosted test WebView2 instance")

    @staticmethod
    def read(port, path):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            require(response.status == 200, f"Local service returned HTTP {response.status}")
            return json.loads(response.read())
        finally:
            conn.close()

    def call(self, method, **params):
        self.serial += 1
        self.socket.send(json.dumps(dict(id=self.serial, method=method, params=params)))
        while True:
            response = json.loads(self.socket.recv())
            if response.get("id") == self.serial:
                require("result" in response, f"WebView2 failed to execute {method}")
                return response["result"]

    def evaluate(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        require("exceptionDetails" not in result, "WebView2 could not evaluate the test action")
        return result["result"].get("value")

    def status(self):
        return self.evaluate("""(() => {
            const get = id => document.getElementById(id)
            const text = id => get(id)?.textContent || ''
            const open = get('modal').open
            const sheet = document.querySelector('#paper img.page')
            return {
                title: text('title'), demo: !get('badge').hidden,
                error: open && text('why'), stage: open && text('stage'),
                pct: open ? parseInt(text('pct')) || 0 : 0,
                page: Boolean(sheet?.complete && sheet.naturalWidth > 0),
                revision: sheet && new URL(sheet.src).searchParams.get('v'),
                notes: Object.fromEntries(Array.from(document.querySelectorAll('#parts [data-part]'),
                    line => [line.dataset.part, Number(line.querySelector('.count').textContent)]))
            }
        })()""")

    def wait_for_demo(self):
        for _ in range(150):
            state = self.status()
            require(not state["error"], "Demo failed to load in the desktop viewer")
            if state["title"] == "Harbor Lights" and state["demo"] and state["page"]:
                return state["revision"]
            time.sleep(0.2)
        raise RuntimeError("The bundled score did not render in the desktop viewer")

    def wait_for_score(self, title, previous):
        start = time.monotonic()
        progress = 0
        last = ""
        while True:
            state = self.status()
            elapsed = time.monotonic() - start
            stage = state["stage"]
            if state["error"]:
                # The HTML dialog may include a local filename. Keep CI output anonymous.
                raise RuntimeError(f"{title} displayed an error at {progress}% after {elapsed:.1f}s")
            if stage and stage != last:
                print(f"{title} +{elapsed:.1f}s {state['pct']}% {stage}", flush=True)
                last = stage
            progress = max(progress, state["pct"])
            if state["title"] == title and not state["demo"] and state["page"]:
                require(progress > 0, "Transcription completed without showing positive progress")
                require(state["revision"] and state["revision"] != previous, "Score page was not replaced")
                notes = state["notes"]
                require(notes.get("bass") and notes.get("drums"), "Missing bass or percussion notes")
                print(f"{title} +{elapsed:.1f}s complete, {sum(notes.values())} notes", flush=True)
                return
            if elapsed > 300 or (elapsed > 90 and not progress):
                job = self.read(self.base.port, self.base.path + "job")
                detail = f"UI {progress}% {last}, engine {job.get('state')} {job.get('progress', 0)}%"
                if job.get("state") == "working" and not job.get("progress"):
                    detail += ". Check worker startup and imports before decoding"
                raise RuntimeError(f"{title} timed out after {elapsed:.1f}s. {detail}")
            time.sleep(0.2)


def check_window(engine, port, session, wheel):
    require(os.environ.get("GITHUB_ACTIONS") == "true", "Only available on the hosted runner")
    require(session.resolve().parent == Path(tempfile.gettempdir()).resolve()
            and re.fullmatch(r"Cadence-[a-f0-9]{32}", session.name), "Unexpected session folder")
    sys.path.insert(0, str(wheel))
    view = WebView(port)
    try:
        # Reproduce the first cold request after the native recorder closes.
        # Simulate only its PCM file and completion event. No device is opened.
        restore = "document.getElementById('demo').click(), document.getElementById('replace')?.click()"
        source = engine / "sample" / "all.wav"
        target = session / "capture.wav"
        import audioop
        with wave.open(str(source), "rb") as wav:
            stereo = wav.readframes(wav.getnframes())
            rate = wav.getframerate()
        for channels, name in ((1, "Microphone"), (2, "System audio")):
            previous = view.wait_for_demo()
            raw = audioop.tomono(stereo, 2, 0.5, 0.5) if channels == 1 else stereo
            pcm, _ = audioop.ratecv(raw, 2, channels, rate, 48000, None)
            with target.open("xb") as f, wave.open(f, "wb") as wav:
                wav.setparams((channels, 2, 48000, 0, "NONE", ""))
                wav.writeframes(pcm)
            view.evaluate(f"captureName={json.dumps(name)}, window.cadenceEvent({{type:'recorded'}})")
            view.wait_for_score(name + " recording", previous)
            require(not target.exists(), "The desktop app did not consume capture.wav")
            view.evaluate(restore)

        # Use the actual file input, then restore the clean demo so the normal
        # close test can finish without a save confirmation.
        previous = view.wait_for_demo()
        root = view.call("DOM.getDocument", depth=0)["root"]["nodeId"]
        node = view.call("DOM.querySelector", nodeId=root, selector="#file")["nodeId"]
        view.call("DOM.setFileInputFiles", nodeId=node, files=[str(source)])
        view.wait_for_score(source.stem, previous)
        view.evaluate(restore)
        view.wait_for_demo()
    finally:
        view.socket.close()


def check_engine(engine, runtime):
    # Import from the installed release, never from the workflow checkout.
    sys.path.insert(0, str(engine))
    import imageio_ffmpeg
    import mido
    import soundfile
    import torch
    import transcribe
    from exports import midi_file, pdf_file
    from projects import project_stream, read_project
    from score import render_score

    require(Path(transcribe.__file__).resolve().parent == engine, "Wrong engine module")
    require(Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve().is_relative_to(runtime),
            "The bundled FFmpeg executable did not load")
    require(torch.version.cuda is None, "Expected the CPU version of Torch")
    print(f"Using Python {sys.version.split()[0]} and Torch {torch.__version__}")

    with tempfile.TemporaryDirectory(prefix="cadence-check-") as temp:
        folder = Path(temp)
        # Pass the original audio through both models. Do not reuse score.json.
        source = engine / "sample" / "all.wav"
        data = transcribe.analyze(source, folder, "Harbor Lights",
                                  lambda pct, name: print(f"{pct:.0f}% {name}", flush=True))
        require(abs(data["duration"] - 19.2) < 0.1, "Unexpected audio duration")
        require(not data["assumedTempo"] and abs(data["bpm"] - 100) < 1, "Incorrect tempo")
        require(data["key"] == "C major", "Incorrect key")
        require([c["name"] for c in data["chords"]] == "C G Am F C Dm G C".split(),
                "Unexpected chord progression")
        parts = {p["id"]: p["notes"] for p in data["parts"]}
        require("bass" in parts and "drums" in parts and len(parts) >= 3, "Missing instruments")
        require({36, 38, 42} <= {n["pitch"] for n in parts["drums"]}, "Missing percussion")
        require(any(n["pitch"] == 36 and n["start"] < 0.15 for n in parts["bass"]),
                "Expected the opening bass C")
        opening = {note["pitch"] for part, events in parts.items() if part not in ("drums", "bass")
                   for note in events if note["start"] < 0.15}
        require({60, 64, 67} <= opening, "Missing notes in opening C major chord")
        for part in parts:
            audio = soundfile.info(folder / (part + ".wav"))
            require(audio.channels == 1 and abs(audio.duration - data["duration"]) < 0.01,
                    f"Invalid separated audio for {part}")
        print("Detected", data["bpm"], "BPM,", data["key"], {p: len(n) for p, n in parts.items()})

        xml, pages = render_score(data)
        document = ET.fromstring(xml)
        require(len(document.findall("part")) == len(parts) and document.findall(".//note/pitch"),
                "MusicXML missing notes or parts")
        require(pages and all(ET.fromstring(page).tag.endswith("svg") for page in pages),
                "Missing score pages")
        pdf = pdf_file(data["title"], pages)
        require(pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF") and len(pdf) > 10_000,
                "Failed to create a printable PDF")
        midi = mido.MidiFile(file=io.BytesIO(midi_file(data)), charset="utf8")
        require(len(midi.tracks) == len(parts) + 1 and any(m.type == "note_on" for m in midi),
                "MIDI missing notes or tracks")
        print(f"Exported {len(pages)} score pages, {len(pdf)} PDF bytes and {len(midi.tracks)} MIDI tracks")

        with ExitStack() as stack:
            length, blocks = project_stream(data, folder, stack)
            saved = b"".join(blocks)
        restored = folder / "restored"
        restored.mkdir()
        reopened = read_project(io.BytesIO(saved), length, restored)
        require(reopened == data, "Score changed while reopening a saved project")
        for name in ["all", *parts]:
            wav = name + ".wav"
            require((restored / wav).read_bytes() == (folder / wav).read_bytes(),
                    f"The reopened {wav} audio changed")
        print("Verified project save and reopen with identical notes and audio")


def main():
    runtime = Path(sys.executable).resolve().parent
    engine = runtime.parent / "engine"
    require(sys.platform == "win32" and sys.version_info[:2] == (3, 12), "Expected bundled Windows Python")
    require(Path(sys.prefix).resolve() == runtime, "Unexpected Python installation")
    paths = [Path(p).resolve() for p in sys.path]
    require(engine in paths and all(p == engine or p.is_relative_to(runtime) for p in paths),
            "The release does not have an isolated module search path")
    if sys.argv[1:2] == ["--ui"]:
        try:
            check_window(engine, int(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
        except RuntimeError as exc:
            sys.exit(str(exc))
        except Exception as exc:
            sys.exit(f"Desktop interaction failed with {type(exc).__name__}. Check the WebView2 connection.")
    else:
        check_engine(engine, runtime)


if __name__ == "__main__":
    main()
