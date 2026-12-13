"""Test the boundary between a stopped Mac recorder and the local service."""
import shutil
import time
import unittest
from tests import test_server
from server import SAMPLE

class RecordedInput(unittest.TestCase):
    setUp = test_server.ServerTests.setUp
    request = test_server.ServerTests.request
    post = test_server.ServerTests.post
    get_json = test_server.ServerTests.get_json

    def wait_for_job(self):
        deadline = time.monotonic()+90
        while time.monotonic() < deadline:
            job = self.get_json("job")
            if job["state"] != "working":
                return job["state"]
            time.sleep(.15)
        self.fail("The recording did not finish processing.")

    def test_recorded_audio(self):
        self.post("recording",status=400)
        path = self.server.studio.directory / "capture.wav"
        shutil.copyfile(SAMPLE / "all.wav",path)
        self.post("recording?title=Mac%20audio")
        self.assertFalse(path.exists())
        self.assertEqual(self.wait_for_job(),"ready")
        data = self.get_json("score")
        self.assertEqual(data["title"],"Mac audio")
        self.assertFalse(data["demo"])
        self.assertAlmostEqual(data["bpm"],100,delta=.3)
        self.assertIn("bass",[p["id"] for p in data["parts"]])
        folder = self.server.studio.folder
        self.assertEqual((folder/"all.wav").read_bytes()[:4], b"RIFF")
        self.post("demo")
        self.assertFalse(folder.exists())

    def test_cancel_preserves_previous_score(self):
        path = self.server.studio.directory / "capture.wav"
        shutil.copyfile(SAMPLE / "all.wav",path)
        self.post("recording")
        self.post("cancel")
        self.assertEqual(self.wait_for_job(),"cancelled")
        self.assertTrue(self.get_json("score")["demo"])
