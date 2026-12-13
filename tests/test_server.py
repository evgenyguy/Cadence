"""HTTP integration checks using only Cadence's built-in recording."""

from http.client import HTTPConnection
import io
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
import xml.etree.ElementTree as ET

import mido

from server import SAMPLE, create_server


class ServerTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.server = create_server(folder)
        self.addCleanup(self.server.studio.renderer.shutdown)
        self.addCleanup(self.server.server_close)
        thread = Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.sample = json.loads((SAMPLE / "score.json").read_text(encoding="utf8"))

    def request(self, path, method="GET", body=None, headers=None, status=200):
        target = path if path.startswith("/") else self.server.prefix + path
        connection = HTTPConnection(*self.server.server_address, timeout=30)
        try:
            connection.request(method, target, body=body, headers=headers or {})
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, f"{method} {path} returned {data[:180]!r}")
            if method != "HEAD":
                self.assertEqual(int(response.headers["Content-Length"]), len(data))
            else:
                self.assertFalse(data)
            return response.headers, data
        finally:
            connection.close()

    def get_json(self, path):
        headers, data = self.request(path)
        self.assertEqual(headers.get_content_type(), "application/json")
        return json.loads(data)

    def post(self, path, value=None, status=200):
        headers = {"Content-Type": "application/json", "Origin": self.server.origin}
        body = json.dumps(value).encode() if value is not None else b""
        _, data = self.request(path, "POST", body, headers, status)
        return json.loads(data)

    def midi(self, part):
        headers, data = self.request(f"export/{part}.mid")
        self.assertEqual(headers.get_content_type(), "audio/midi")
        return mido.MidiFile(file=io.BytesIO(data), charset="utf8")

    def xml(self, part):
        headers, data = self.request(f"export/{part}.musicxml")
        self.assertEqual(headers.get_content_type(), "application/vnd.recordare.musicxml+xml")
        root = ET.fromstring(data)
        self.assertEqual(root.tag, "score-partwise")
        return root

    def test_demo_score_and_pages(self):
        state = self.get_json("score")
        self.assertTrue(state["demo"])
        self.assertEqual(state["title"], self.sample["title"])
        self.assertEqual(self.get_json("job")["state"], "ready")
        expected = {p["id"]: len(p["notes"]) for p in self.sample["parts"]}
        self.assertEqual({p["id"]: p["count"] for p in state["parts"]}, expected)
        for part in state["parts"]:
            self.assertNotIn("notes", part)
            self.assertEqual(len(self.get_json("notes/" + part["id"])), part["count"])
        for part in ["all", *expected]:
            with self.subTest(part=part):
                count = self.get_json(f"pages/{part}")["count"]
                self.assertGreater(count, 0)
                headers, image = self.request(f"page/{part}/0.svg")
                self.assertEqual(headers.get_content_type(), "image/svg+xml")
                svg = ET.fromstring(image)
                self.assertEqual(svg.get("viewBox"), "0 0 2100 2970")
                self.assertIn(state["title"], "".join(svg.itertext()))
                self.request(f"page/{part}/{count}.svg", status=404)

    def test_printable_and_editable_exports(self):
        for part in ("all", "bass"):
            with self.subTest(part=part):
                lines = [p for p in self.sample["parts"] if part in ("all", p["id"])]
                names = [line["name"] for line in lines]
                score = self.xml(part)
                self.assertEqual([p.text for p in score.findall(".//part-name")], names)
                self.assertEqual(len(score.findall("part")), len(lines))
                self.assertTrue(score.findall(".//harmony"))
                midi = self.midi(part)
                self.assertEqual(midi.tracks[0].name, self.sample["title"])
                self.assertEqual([t.name for t in midi.tracks[1:]], names)
                for track, line in zip(midi.tracks[1:], lines):
                    notes = [m for m in track if m.type == "note_on" and m.velocity]
                    self.assertEqual(len(notes), len(line["notes"]))
                    if line["id"] == "drums":
                        self.assertTrue(all(m.channel == 9 for m in notes))
                headers, pdf = self.request(f"export/{part}.pdf")
                self.assertEqual(headers.get_content_type(), "application/pdf")
                self.assertTrue(pdf.startswith(b"%PDF-"))
                self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
                self.assertRegex(pdf, rb"/MediaBox\s*\[\s*0\s+0\s+595\.\d+\s+841\.\d+")
                self.assertIn(b"/Subtype /Image", pdf)

    def test_audio_playback_and_seeking(self):
        for part in ("all", "drums"):
            with self.subTest(part=part):
                expected = (SAMPLE / (part + ".wav")).read_bytes()
                path = f"export/{part}.wav"
                headers, _ = self.request(path, "HEAD")
                self.assertEqual(int(headers["Content-Length"]), len(expected))
                self.assertEqual(headers["Accept-Ranges"], "bytes")
                self.assertEqual(headers.get_content_type(), "audio/wav")
                self.assertEqual(self.request(path)[1], expected)
                last = len(expected) - 1
                for value, lo, hi in [("0-1", 0, 1), ("48-128", 48, 128),
                                      ("-32", last - 31, last), (f"{last-5}-", last - 5, last),
                                      (f"{last-4}-{last+8}", last - 4, last)]:
                    headers, chunk = self.request(path, headers={"Range": f"bytes={value}"}, status=206)
                    self.assertEqual(headers["Content-Range"], f"bytes {lo}-{hi}/{len(expected)}")
                    self.assertEqual(chunk, expected[lo:hi + 1])
                headers, chunk = self.request(path, headers={"Range": f"bytes={last+1}-"}, status=416)
                self.assertEqual(headers["Content-Range"], f"bytes */{len(expected)}")
                self.assertEqual(chunk, b"")

    def test_adjust_full_score_part_and_restore_demo(self):
        start = self.get_json("score")
        original = self.get_json("notes/bass")
        drums = self.get_json("notes/drums")
        self.xml("all")
        self.xml("bass")
        title = "לילה & Music"
        changes = dict(title=title, bpm=120, meter=3, offset=.1, key="Bb major",
                       chords=[dict(time=1.6, name="G"), dict(time=.1, name="Bb")])
        changed = self.post("adjust", changes)
        self.assertGreater(changed["revision"], start["revision"])
        self.assertEqual(changed["chords"], list(reversed(changes["chords"])))
        self.assertEqual(self.get_json("score"), changed)
        score = self.xml("all")
        self.assertEqual(score.findtext("work/work-title"), title)
        self.assertEqual(score.findtext(".//metronome/per-minute"), "120")
        self.assertEqual(score.findtext(".//time/beats"), "3")
        self.assertEqual(score.findtext(".//key/fifths"), "-2")
        self.assertTrue(changed["meterSet"])
        self.assertEqual(score.findtext(".//root/root-alter"), "-1")
        notes = [dict(pitch=40, start=.1, end=.6, velocity=79)]
        edited = self.post("adjust", dict(part="bass", notes=notes))
        self.assertGreater(edited["revision"], changed["revision"])
        self.assertEqual(self.get_json("notes/bass"), notes)
        self.assertEqual(self.get_json("notes/drums"), drums)
        self.assertEqual(len(self.xml("bass").findall(".//pitch")), 1)
        midi = self.midi("bass")
        self.assertEqual(midi.tracks[0].name, title)
        events = [m for m in midi.tracks[1] if m.type in ("note_on", "note_off")]
        self.assertEqual([(m.note, m.velocity, m.time) for m in events],
                         [(40, 79, 0), (40, 0, midi.ticks_per_beat)])
        restored = self.post("demo")
        self.assertGreater(restored["revision"], edited["revision"])
        self.assertEqual(restored, {**start, "revision": restored["revision"]})
        self.assertEqual(self.get_json("notes/bass"), original)
        self.assertEqual(self.xml("bass").findtext("work/work-title"), start["title"])

    def test_invalid_edits_leave_score_unchanged(self):
        state = self.get_json("score")
        for value in ([], {"bpm": 0}, {"meter": 0}, {"offset": -1}, {"key":"H major"},
                      {"chords": [{"name": "invalid", "time": 0}]},
                      {"part": "drums", "notes": [dict(pitch=70, start=0, end=1, velocity=80)]},
                      {"part": "bass", "notes": [dict(pitch=40, start=1, end=0, velocity=85)]}):
            with self.subTest(edit=value):
                error = self.post("adjust", value, status=400)
                self.assertTrue(error["message"])
        self.assertEqual(self.get_json("score"), state)

    def test_session_boundaries_and_unknown_paths(self):
        self.request("/score", status=403)
        self.request("score", headers={"Host": "invalid.example"}, status=403)
        self.request("score", headers={"Origin": "https://invalid.example"}, status=403)
        self.request("demo", method="POST", headers={"Origin": "null"}, status=403)
        for path in ("unknown", "export/missing.wav", "notes/all", "page/all/-1.svg",
                     "export/bass.unavailable"):
            with self.subTest(path=path):
                self.request(path, status=404)
        self.post("unknown", status=404)
        self.post("recording", status=400)
        self.post("import", status=400)
        self.assertEqual(self.get_json("job")["state"], "ready")


if __name__ == "__main__":
    unittest.main()
