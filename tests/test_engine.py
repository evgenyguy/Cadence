"""Integration checks. Run after setup with the real local models and FFmpeg.

All audio is synthesized for these tests. No existing recordings are used.
"""

from pathlib import Path
import subprocess
import tempfile
import unittest

import imageio_ffmpeg
import numpy as np
import soundfile as sf

from demo import write_demo
import transcribe as engine


def _vowels():
    """Synthetic vowel formants and vibrato, not a recording of a singer."""
    sr = engine.SR
    phrase = np.zeros(4 * sr, dtype=np.float32)
    formants = [(730, 1090, 2440), (530, 1840, 2480), (570, 840, 2410), (660, 1100, 2390)]
    for i, pitch in enumerate((57, 60, 62, 64)):
        t = np.arange(round(0.86 * sr)) / sr
        vibrato = 0.17 * np.sin(2 * np.pi * 5.5 * t) - 0.4 * np.exp(-19 * t)
        fundamental = 440 * 2 ** ((pitch - 69 + vibrato) / 12)
        phase = np.cumsum(fundamental) * 2 * np.pi / sr
        note = np.zeros_like(t)
        for harmonic in range(1, 27):
            frequency = fundamental * harmonic
            gain = sum(level * np.exp(-0.5 * ((frequency - center) / width) ** 2)
                       for center, width, level in zip(formants[i], (95, 140, 220), (1, 0.65, 0.42)))
            note += np.sin(phase * harmonic) * (0.12 + gain) / harmonic ** 0.82
        note *= np.minimum(t / 0.05, 1) * np.clip((0.86 - t) / 0.07, 0, 1)
        phrase[i * sr:i * sr + len(t)] = 0.42 * note / np.max(np.abs(note))
    return phrase


def _matches(notes, t, pitch, tolerance=0.12):
    return any(n["pitch"] == pitch and abs(n["start"] - t) <= tolerance for n in notes)


class EngineTests(unittest.TestCase):
    def test_quiet_leakage_is_not_a_solo(self):
        sr = engine.SR
        tone = np.sin(440 * 2 * np.pi * np.arange(sr) / sr).astype(np.float32)
        mix = np.concatenate([.25*tone,.25*tone,.001*tone])
        stem = np.concatenate([.15*tone,.00005*tone,.0009*tone])
        events = [dict(start=i,end=i+1) for i in range(3)]
        self.assertEqual(engine.audible_events(events,stem,mix), [events[0],events[2]])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.source = self.directory / "test input.wav"

    def test_decode_formats(self):
        # Encode a mono test tone at a non-native sample rate. Check that the
        # decoder returns the right channel count, sample rate, length and pitch.
        rate = 32000
        t = np.arange(2 * rate) / rate
        sf.write(self.source, 0.35 * np.sin(2 * np.pi * 440 * t), rate)
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        listing = subprocess.check_output([ffmpeg, "-hide_banner", "-encoders"], text=True, timeout=15)
        codecs = {"wav": None, "mp3": "libmp3lame", "m4a": "aac", "aac": "aac",
                  "flac": "flac", "aiff": "pcm_s16be", "ogg": "libvorbis"}
        for extension, codec in codecs.items():
            with self.subTest(extension=extension):
                source = self.source
                if codec:
                    if not any(line.split()[1:2] == [codec] for line in listing.splitlines()):
                        self.skipTest(f"FFmpeg does not provide the {codec} encoder")
                    source = self.source.with_suffix("." + extension)
                    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(self.source),
                                    "-c:a", codec, str(source)], check=True, timeout=15)
                decoded = self.directory / "decoded.wav"
                self.assertAlmostEqual(engine.decode(source, decoded), 2.0, delta=0.1)
                data, sr = sf.read(decoded, dtype="float32")
                self.assertEqual((sr, data.shape[1]), (44100, 2))
                self.assertGreater(np.std(data[:, 0]), 0.05)
                strongest = np.argmax(np.abs(np.fft.rfft(data[:sr, 0])))
                self.assertAlmostEqual(strongest, 440, delta=1)

    def test_reject_silence_and_short_recordings(self):
        for duration, message in ((2, "silent"), (0.25, "at least one second")):
            with self.subTest(duration=duration):
                sf.write(self.source, np.zeros(round(engine.SR * duration)), engine.SR)
                with self.assertRaisesRegex(ValueError, message):
                    engine.analyze(self.source, self.directory, "Silence", lambda *_: None)

    def test_polyphonic_pitch_model(self):
        t = np.arange(2 * engine.SR) / engine.SR
        pitches = (60, 64, 67)
        audio = sum(0.17 * np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t)
                    for p in pitches) * np.exp(-2 * t)
        notes = engine.pitched_notes(audio.astype(np.float32))
        for pitch in pitches:
            self.assertTrue(_matches(notes, 0, pitch), notes)

    def test_synthetic_vowels(self):
        sf.write(self.source, _vowels(), engine.SR)
        result = engine.analyze(self.source, self.directory, "Vowels", lambda *_: None)
        parts = {p["id"]: p["notes"] for p in result["parts"]}
        self.assertIn("vocals", parts)
        for i, pitch in enumerate((57, 60, 62, 64)):
            self.assertTrue(_matches(parts["vocals"], i, pitch), parts["vocals"])
        # A harmonic can prompt an extra note, even in this simple example.
        self.assertLessEqual(len(parts["vocals"]), 6)

    def test_full_polyphonic_demo(self):
        write_demo(self.source)
        progress = []
        result = engine.analyze(self.source, self.directory, "Harbor Lights",
                                lambda percent, text: progress.append(percent))
        self.assertEqual(progress, sorted(progress))
        self.assertAlmostEqual(result["duration"], 19.2, delta=0.01)
        self.assertFalse(result["assumedTempo"])
        self.assertAlmostEqual(result["bpm"], 100, delta=0.3)
        self.assertEqual(result["key"], "C major")
        self.assertEqual([c["name"] for c in result["chords"]], "C G Am F C Dm G C".split())
        parts = {p["id"]: p["notes"] for p in result["parts"]}
        self.assertIn("bass", parts)
        self.assertIn("drums", parts)
        for name, notes in parts.items():
            info = sf.info(self.directory / (name + ".wav"))
            self.assertEqual((info.samplerate, info.channels), (44100, 1))
            self.assertAlmostEqual(info.duration, result["duration"], delta=0.01)
            self.assertGreater(len(notes), 0)
            for event in notes:
                self.assertTrue(0 <= event["start"] < event["end"] <= result["duration"])
                self.assertTrue(0 <= event["pitch"] <= 127)
                self.assertTrue(1 <= event["velocity"] <= 127)
        # The model may group the synthesized keys and lead together in Other.
        harmony = [n for name, notes in parts.items() if name not in ("bass", "drums") for n in notes]
        for pitch in (60, 64, 67, 76):
            self.assertTrue(_matches(harmony, 0, pitch), pitch)
        roots = (36, 43, 45, 41, 36, 38, 43, 36)
        aligned = sum(_matches(parts["bass"], 2.4 * i, root) for i, root in enumerate(roots))
        self.assertGreaterEqual(aligned, 7)
        for pitch, offset in ((36, 0), (38, 0.6), (42, 0.3)):
            hits = sum(_matches(parts["drums"], 1.2 * i + offset, pitch, 0.06) for i in range(14))
            self.assertGreaterEqual(hits, 12, pitch)


if __name__ == "__main__":
    unittest.main()
