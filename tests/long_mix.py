"""Reproduce the longer synthetic mix check with python -m tests.long_mix."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import numpy as np
import soundfile as sf

from exports import pdf_file
from score import render_score
from tests.test_engine import _vowels
from transcribe import analyze


def run(folder):
    source = Path(__file__).resolve().parent.parent / "sample/all.wav"
    instrumental, sr = sf.read(source, dtype="float32")
    mix = np.tile(instrumental, (7, 1)) * .65
    phrase = np.repeat(_vowels(), 2)[:, None] * .75
    expected = []
    for start in range(5, 125, 10):
        mix[start * sr:start * sr + len(phrase)] += phrase
        expected.extend((start + i, p) for i, p in enumerate([57, 60, 62, 64]))
    audio = folder / "song.wav"
    sf.write(audio, mix, sr)
    begin = monotonic()
    result = analyze(audio, folder, "Full length mix", lambda *_: None)
    elapsed = monotonic() - begin
    vocals = next((p["notes"] for p in result["parts"] if p["id"] == "vocals"), [])
    matches = sum(any(n["pitch"] == p and abs(n["start"] - t) < .15 for n in vocals)
                  for t, p in expected)
    _, pages = render_score(result)
    pdf = pdf_file(result["title"], pages)
    print(f"{result['duration']} seconds of synthetic audio, {elapsed:.1f} seconds of analysis")
    print(f"{matches} of {len(expected)} vocal pitches matched within 150 ms, {len(vocals)} predictions")
    print(f"{result['bpm']} BPM, {result['key']}, {len(pages)} pages, {len(pdf)} PDF bytes")


if __name__ == "__main__":
    with TemporaryDirectory() as temporary:
        run(Path(temporary))
