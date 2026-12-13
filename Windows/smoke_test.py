"""Exercise the shipped inference and score pipeline using the bundled demo."""

from contextlib import ExitStack
import io
from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as ET


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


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
    check_engine(engine, runtime)


if __name__ == "__main__":
    main()
