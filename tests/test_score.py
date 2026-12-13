"""Regression tests for printed scores and their editable MusicXML source."""

from concurrent.futures import ThreadPoolExecutor
import unittest
import xml.etree.ElementTree as ET

from score import render_score


def note(pitch, start, end):
    return {"pitch": pitch, "start": start, "end": end, "velocity": 90}


def line(key, *notes):
    return {"id": key, "name": key.title(), "notes": list(notes)}


def song(*parts, **changes):
    data = dict(title="Coast & <Lights>", bpm=120, duration=4, offset=0,
                meter=4, parts=parts, chords=[])
    data.update(changes)
    return data


class TestScore(unittest.TestCase):
    def assert_complete_measures(self, root, meter=4):
        for measure in root.findall("part/measure"):
            position = 0
            for event in measure:
                if event.tag == "note" and event.find("chord") is None:
                    position += int(event.findtext("duration"))
                if event.tag == "backup":
                    self.assertEqual(position, meter * 4)
                    position -= int(event.findtext("duration"))
            self.assertEqual(position, meter * 4)

    def test_score_chords_tempo_and_escaping(self):
        data = song(line("vocals", note(60, 0, 1), note(64, 0, 0.5), note(67, 0, 1)),
                    line("bass", note(40, 0, 1)),
                    chords=[{"name": "F#m", "time": 0}, {"name": "Bb", "time": 1}])
        xml, pages = render_score(data)
        root = ET.fromstring(xml)
        self.assertEqual(root.findtext("work/work-title"), data["title"])
        self.assertEqual(len(root.findall("part")), 2)
        self.assert_complete_measures(root)
        self.assertEqual(root.findtext(".//metronome/per-minute"), "120")
        self.assertEqual(len(root.findall(".//harmony")), 2)
        self.assertEqual(root.findtext(".//harmony/kind"), "minor")
        self.assertEqual(root.findtext(".//harmony/offset"), "8")
        self.assertTrue(root.findall(".//note/chord"))
        self.assertEqual(len(pages), 1)
        svg = ET.fromstring(pages[0])
        self.assertEqual(svg.get("viewBox"), "0 0 2100 2970")
        self.assertIn(data["title"], "".join(svg.itertext()))
        self.assertIn("♯", pages[0])
        self.assertIn("♭", pages[0])
        self.assertIn("♩", pages[0])
        self.assertNotRegex(pages[0], "[\ue000-\uf8ff]")

    def test_accidentals_and_key_signature(self):
        data = song(line("vocals", note(66, 0, .5), note(65, .5, 1),
                         note(66, 1, 1.5), note(66, 2, 3)), key="G major")
        root = ET.fromstring(render_score(data)[0])
        self.assertEqual(root.findtext(".//key/fifths"), "1")
        self.assertEqual([a.text for a in root.findall(".//accidental")], ["natural", "sharp"])
        self.assertEqual([a.text for a in root.findall(".//pitch/step")], ["F"] * 4)

    def test_individual_parts_and_percussion(self):
        data = song(line("drums", note(36, 0, .1), note(42, 0, .1), note(38, .25, .35)),
                    line("bass", note(36, 0, 2)), chords=[{"name": "C", "time": 0}])
        root = ET.fromstring(render_score(data, "drums")[0])
        self.assertEqual(len(root.findall("part")), 1)
        self.assertEqual(root.findtext(".//clef/sign"), "percussion")
        self.assertEqual(len(root.findall(".//unpitched")), 3)
        self.assertEqual(root.findtext(".//notehead"), "x")
        self.assertEqual(root.findtext(".//beam"), "begin")
        self.assert_complete_measures(root)
        root = ET.fromstring(render_score(data, "bass")[0])
        self.assertEqual(root.findtext(".//part-name"), "Bass")
        self.assertEqual(root.findtext(".//clef/sign"), "F")
        self.assertEqual(root.findtext(".//transpose/octave-change"), "-1")
        self.assertEqual(root.findtext(".//pitch/octave"), "3")
        self.assertEqual(root.findtext(".//harmony/root/root-step"), "C")
        with self.assertRaises(ValueError):
            render_score(data, "missing")

    def test_cross_bar_ties_meter_and_offset(self):
        for beats in (2, 3, 4, 6):
            with self.subTest(meter=beats):
                end = beats * .5
                data = song(line("piano", note(48, 0, .1), note(48, .25, end + .5),
                                 note(72, end, end + .5)), meter=beats, offset=.25,
                            duration=2 * end + .25)
                root = ET.fromstring(render_score(data)[0])
                self.assertEqual(root.findtext(".//time/beats"), str(beats))
                self.assertEqual(root.findtext(".//staves"), "2")
                self.assertEqual(len(root.findall("part/measure")), 2)
                self.assert_complete_measures(root, beats)
                self.assertEqual(len(root.findall(".//tie[@type='start']")), 2)
                self.assertEqual(len(root.findall(".//tie[@type='stop']")), 2)

    def test_blank_rest_and_trailing_silence(self):
        root = ET.fromstring(render_score(song())[0])
        self.assertEqual(len(root.findall(".//rest[@measure='yes']")), 2)
        data = song(line("vocals", note(60, 0, 2)), duration=2.25)
        self.assertEqual(len(ET.fromstring(render_score(data)[0]).findall("part/measure")), 1)

    def test_multiple_pages_from_worker_threads(self):
        notes = [note(60 + i % 9, i / 4, (i + 1) / 4) for i in range(480)]
        data = song(line("vocals", *notes), duration=120)
        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(render_score, [data, song(line("guitar"))])
        self.assertGreater(len(first[1]), 1)
        self.assertEqual(len(second[1]), 1)
        for page in first[1]:
            self.assertEqual(ET.fromstring(page).get("viewBox"), "0 0 2100 2970")


if __name__ == "__main__":
    unittest.main()
