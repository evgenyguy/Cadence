"""Exercise the native host's pipe settings and a stopped microphone recording."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request


def exercise(python, engine, watch=True, deadline=75):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        shutil.copyfile(engine / "sample/all.wav", folder / "capture.wav")
        script = ("import faulthandler, runpy\n"
                  "faulthandler.dump_traceback_later(35)\n"
                  "runpy.run_path('server.py',run_name='__main__')\n")
        cmd = [str(python), "-E", "-s", "-B", "-X", "utf8", "-u", "-c", script,
               "--session", directory]
        if watch:
            cmd.append("--watch-stdin")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with subprocess.Popen(cmd, cwd=engine, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              creationflags=flags, stderr=subprocess.PIPE) as proc:
            success = False
            try:
                base = proc.stdout.readline().decode().strip()
                if not base.startswith("http://127.0.0.1:"):
                    raise RuntimeError("Server did not start")
                http = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                def get(path, data=None):
                    with http.open(base + path, data, timeout=15) as r:
                        return json.load(r)

                get("pages/all")
                start = time.monotonic()
                get("recording?title=Microphone%20recording", b"")
                last = None
                while (elapsed := time.monotonic() - start) < deadline:
                    job = get("job")
                    if job != last:
                        print(f"{elapsed:.1f}s {job}", flush=True)
                        last = job
                    if job["state"] != "working":
                        break
                    time.sleep(.35)
                result = get("score")
                if (job["state"] != "ready" or result["demo"] or result["title"] != "Microphone recording"
                        or not any(p["id"] == "bass" and p["count"] for p in result["parts"])):
                    raise RuntimeError("No new recording score. Last stage: " + str(job))
                if not get("pages/all")["count"]:
                    raise RuntimeError("Missing score pages")
                success = True
            finally:
                proc.stdin.close()
                try:
                    proc.wait(timeout=6 if watch else .1)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    if success and watch:
                        raise RuntimeError("Engine failed to close on host exit")
                if not success or (watch and proc.returncode):
                    print(proc.stderr.read().decode(errors="replace")[-7500:])
            if watch and proc.returncode:
                raise RuntimeError("Unexpected exit code " + str(proc.returncode))


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    python, engine = root / "runtime/python.exe", root / "engine"
    try:
        exercise(python, engine)
    except Exception:
        print("Retesting without the stdin watcher for comparison", flush=True)
        exercise(python, engine, watch=False)
        raise
