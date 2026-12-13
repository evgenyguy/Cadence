"""Exercise history and portable projects over the real loopback API."""

import copy
from hashlib import sha256
import json
import unittest

from projects import HEADER, MAGIC, VERSION, SIZE, MAX_PROJECT, MAX_SCORE
from server import MAX_HISTORY, SAMPLE
from tests import test_server


def project_bytes(score, tracks=b""):
    raw = json.dumps(score, ensure_ascii=False, separators=(",", ":")).encode("utf8")
    body = HEADER.pack(MAGIC, VERSION, len(raw)) + raw + tracks
    return body + sha256(body).digest()


class ProjectTests(unittest.TestCase):
    setUp = test_server.ServerTests.setUp
    request = test_server.ServerTests.request
    post = test_server.ServerTests.post
    get_json = test_server.ServerTests.get_json
    xml = test_server.ServerTests.xml

    def save(self):
        headers, project = self.request("export/all.cadence")
        self.assertEqual(headers.get_content_type(), "application/vnd.cadence-project")
        self.assertEqual(project[-32:], sha256(project[:-32]).digest())
        return project

    def load(self, body, status=200):
        _, response = self.request("project", "POST", body, {"Origin": self.server.origin}, status)
        return json.loads(response)

    def test_score_and_note_history(self):
        start = self.get_json("score")
        self.assertFalse(start["canUndo"] or start["canRedo"])
        self.assertEqual(self.post("undo"), start)
        original = self.get_json("notes/bass")
        update = dict(title="New score", meter=3, key="D minor", offset=.1,
                      chords=[{"time": .1, "name": "Dm"}], bpm=90)
        edited = self.post("adjust", update)
        self.assertTrue(edited["canUndo"])
        self.assertFalse(edited["canRedo"])
        self.assertEqual(self.post("adjust", update), edited)
        changed = self.post("adjust", {"part": "bass", "notes": []})
        self.assertEqual(self.get_json("notes/bass"), [])
        self.assertEqual(self.xml("bass").findall(".//pitch"), [])
        previous = self.post("undo")
        self.assertGreater(previous["revision"], changed["revision"])
        self.assertEqual(previous, {**edited, "revision": previous["revision"], "canRedo": True})
        self.assertEqual(self.get_json("notes/bass"), original)
        self.assertTrue(self.xml("bass").findall(".//pitch"))
        first = self.post("undo")
        self.assertEqual(first, {**start, "revision": first["revision"], "canRedo": True})
        self.assertEqual(self.post("undo"), first)
        restored = self.post("redo")
        self.assertEqual(restored, {**previous, "revision": restored["revision"]})
        self.assertEqual(self.get_json("notes/bass"), original)
        last = self.post("redo")
        self.assertEqual(last, {**changed, "revision": last["revision"]})
        self.assertEqual(self.get_json("notes/bass"), [])
        self.assertEqual(self.post("redo"), last)

    def test_history_branching_limit_and_reset(self):
        for i in range(MAX_HISTORY + 4):
            self.post("adjust", {"title": f"Version {i}"})
        for _ in range(MAX_HISTORY):
            earliest = self.post("undo")
        self.assertFalse(earliest["canUndo"])
        self.assertEqual(earliest["title"], "Version 3")
        self.post("adjust", {"bpm": 0}, status=400)
        self.assertEqual(self.get_json("score"), earliest)
        self.assertEqual(self.post("redo")["title"], "Version 4")
        branch = self.post("adjust", {"title": "Branch"})
        self.assertFalse(branch["canRedo"])
        self.assertEqual(self.post("redo"), branch)
        reset = self.post("demo")
        self.assertFalse(reset["canUndo"] or reset["canRedo"])
        self.assertEqual(self.post("undo"), reset)

    def test_project_roundtrip_all_audio_and_edits(self):
        values = dict(title="שיר & Music", meter=3, key="Bb major", offset=.2,
                      chords=[{"time": .2, "name": "Bb"}], bpm=123.5)
        self.post("adjust", values)
        notes = [dict(start=.2, end=.61, pitch=36, velocity=90)]
        saved = self.post("adjust", {"part": "bass", "notes": notes})
        project = self.save()
        self.assertEqual(self.get_json("score"), saved)
        headers, _ = self.request("export/all.cadence", method="HEAD")
        self.assertEqual(int(headers["Content-Length"]), len(project))
        self.post("adjust", {"title": "Discarded"})
        opened = self.load(project)
        self.assertEqual(opened, {**saved, "revision": opened["revision"], "demo": False,
                                  "canUndo": False, "canRedo": False})
        self.assertEqual(self.post("undo"), opened)
        self.assertEqual(self.get_json("notes/bass"), notes)
        self.assertEqual(self.xml("bass").findtext("work/work-title"), values["title"])
        for name in ["all", *(p["id"] for p in saved["parts"])]:
            self.assertEqual(self.request(f"export/{name}.wav")[1], (SAMPLE / (name + ".wav")).read_bytes())
        self.assertEqual(self.save(), project)
        folder = self.server.studio.folder
        self.post("adjust", {"key": "F major"})
        self.assertEqual(self.post("undo")["key"], "Bb major")
        self.load(project)
        self.assertFalse(folder.exists())
        self.post("demo")
        self.assertEqual(list(self.server.studio.directory.iterdir()), [])

    def test_damaged_project_preserves_audio_and_history(self):
        project = self.save()
        self.load(project)
        current = self.post("adjust", {"title": "Keep this"})
        folder = self.server.studio.folder
        _, _, size = HEADER.unpack_from(project)
        with_bad_wav = bytearray(project[:-32])
        with_bad_wav[HEADER.size + size + SIZE.size] = 0
        with_bad_wav.extend(sha256(with_bad_wav).digest())
        for damaged in (b"", b"Not a project", HEADER.pack(MAGIC, VERSION + 1, 0) + bytes(40),
                        HEADER.pack(MAGIC, VERSION, MAX_SCORE + 1) + bytes(40),
                        project[:-1], project[:-32] + bytes(32), with_bad_wav, project + b"unexpected"):
            with self.subTest(byte_count=len(damaged)):
                self.assertTrue(self.load(damaged, 400)["message"])
                self.assertEqual(self.get_json("score"), current)
                self.assertEqual(list(self.server.studio.directory.iterdir()), [folder])
        self.assertEqual(self.request("export/all.wav")[1], (SAMPLE / "all.wav").read_bytes())
        self.assertEqual(self.post("undo")["title"], self.sample["title"])

    def test_invalid_score_and_track_metadata(self):
        initial = self.get_json("score")
        invalid = [
            {"duration": 901}, {"title": "Bad\u0000name"}, {"bpm": float("nan")},
            {"waveform": [0, 1]}, {"parts": []}, {"unknown": "field"},
            {"parts": [self.sample["parts"][0]] * 2},
        ]
        for part_edit in ({"id": "../outside"}, {"name": "Invalid"}, {"weak": "false"},
                          {"notes": [dict(start=0, end=2, pitch=260, velocity=80)]}):
            parts = copy.deepcopy(self.sample["parts"])
            parts[0].update(part_edit)
            invalid.append({"parts": parts})
        for changes in invalid:
            with self.subTest(field=next(iter(changes))):
                result = self.load(project_bytes({**self.sample, **changes}), 400)
                self.assertIn("score", result["message"])
        self.assertIn("length", self.load(project_bytes(self.sample, SIZE.pack(0xffffffff)), 400)["message"])
        self.assertEqual(self.get_json("score"), initial)
        self.assertEqual(list(self.server.studio.directory.iterdir()), [])
        self.assertGreaterEqual(MAX_PROJECT, 850 * 1024 ** 2)
        self.request("project", method="POST", headers={"Content-Length": str(MAX_PROJECT + 1)}, status=413)

    def test_projects_obey_session_and_busy_checks(self):
        for path in ("project", "undo", "redo"):
            self.request(path, method="POST", headers={"Origin": "https://invalid.example"}, status=403)
        self.request("export/bass.cadence", status=404)
        self.server.studio.job = {"state": "working"}
        for path in ("project", "undo", "redo"):
            self.request(path, method="POST", status=409)


if __name__ == "__main__":
    unittest.main()
