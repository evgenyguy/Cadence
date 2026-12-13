"""Rebuild the built-in recording and its unedited transcription."""
from pathlib import Path
import json
import tempfile

def build(directory):
    from demo import write_demo
    from transcribe import analyze
    directory.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        source = Path(d) / "Harbor Lights.wav"
        write_demo(source)
        result = analyze(source, directory, source.stem, lambda p, s:print(int(p), s, flush=True))
    print(result["bpm"], result["key"], result["offset"], result["chords"])
    for part in result["parts"]:
        print(part["id"],len(part["notes"]))
    (directory/"score.json").write_text(json.dumps(result,ensure_ascii=False),encoding="utf8")

if __name__ == "__main__":
    build(Path(__file__).resolve().parent / "sample")
