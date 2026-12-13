"""Regression checks against synthesized signals with known musical content."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

import demo
from rhythm import analyze_mix, drum_notes


SR = 22050


class RhythmTests(unittest.TestCase):
    def test_silence(self):
        for size in (0, 1250, SR * 3):
            audio = np.zeros(size, dtype=np.float32)
            self.assertEqual(analyze_mix(audio, SR),
                             {"bpm": 0.0, "offset": 0.0, "chords": [], "key": "Unknown"})
            self.assertEqual(drum_notes(audio, SR, 0), [])

    def test_pulse_with_leading_silence(self):
        t = np.arange(round(SR * 0.05)) / SR
        click = np.exp(-80 * t) * np.sin(2 * np.pi * 990 * t)
        for tempo in (72, 96, 127.5, 144):
            with self.subTest(tempo=tempo):
                audio = np.zeros(SR * 12, dtype=np.float32)
                for beat in np.arange(0.18, 11.95, 60 / tempo):
                    i = round(beat * SR)
                    audio[i:i + len(click)] = click
                result = analyze_mix(audio, SR)
                self.assertAlmostEqual(result["bpm"], tempo, delta=0.25)
                self.assertAlmostEqual(result["offset"], 0.18, delta=0.025)
                self.assertEqual(result["chords"], [])

    def test_chord_quality_and_roots(self):
        t = np.arange(2 * SR) / SR
        for name, pitches in (("F#m", (54, 57, 61)), ("Bb", (58, 62, 65)), ("Am", (60, 64, 69))):
            with self.subTest(name=name):
                audio = sum(0.22 * np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * t) for p in pitches)
                analysis = analyze_mix(audio, SR)
                self.assertEqual(analysis["chords"], [{"name": name, "time": 0.0}])
                self.assertEqual(analysis["bpm"], 0.0)
        single = np.sin(2 * np.pi * 440 * t)
        self.assertEqual(analyze_mix(single, SR)["chords"], [])

    def test_drums_in_isolation(self):
        t = np.arange(round(0.25 * SR)) / SR
        rng = np.random.default_rng(39)
        kick = np.sin(2 * np.pi * (63 * t + 1.2 * (1 - np.exp(-80 * t)))) * np.exp(-18 * t)
        snare = (0.3 * rng.standard_normal(t.size) + 0.4 * np.sin(2 * np.pi * 185 * t)) * np.exp(-22 * t)
        highpass = signal.butter(4, 6400, "highpass", fs=SR, output="sos")
        hat = 0.28 * signal.sosfilt(highpass, rng.standard_normal(t.size)) * np.exp(-54 * t)
        audio = np.zeros(SR * 4, dtype=np.float32)
        for n in range(16):
            i = round(0.25 * n * SR)
            audio[i:i + len(t)] = (kick, hat, snare, hat)[n % 4]
        notes = drum_notes(audio, SR, 120)
        self.assertEqual([n["pitch"] for n in notes], [36, 42, 38, 42] * 4)
        for i, note in enumerate(notes):
            self.assertAlmostEqual(note["start"], 0.25 * i, delta=0.025)
            self.assertTrue(note["start"] < note["end"] <= 4)
            self.assertTrue(0 < note["velocity"] < 128)

    def test_polyphonic_demo(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "demo.wav"
            demo.write_demo(path)
            stereo, sr = sf.read(path, dtype="float32")
        self.assertEqual(sr, 2 * SR)
        self.assertEqual(stereo.shape, (round(19.2 * sr), 2))
        self.assertLess(np.max(np.abs(stereo)), 1)
        self.assertGreater(np.std(stereo[:, 0] - stereo[:, 1]), 0.01)
        audio = signal.resample_poly(stereo.mean(axis=1), 1, 2)
        result = analyze_mix(audio, SR)
        self.assertAlmostEqual(result["bpm"], 100, delta=0.25)
        self.assertAlmostEqual(result["offset"], 0, delta=0.025)
        self.assertEqual(result["key"], "C major")
        chords = result["chords"]
        self.assertEqual([c["name"] for c in chords], ["C", "G", "Am", "F", "C", "Dm", "G", "C"])
        for i, chord in enumerate(chords):
            self.assertAlmostEqual(chord["time"], 2.4 * i, delta=0.04)


if __name__ == "__main__":
    unittest.main()
