import json
import unittest
from pathlib import Path
from score import render_score
from score_map import measures


class NavigationTest(unittest.TestCase):
    def test_bars_on_score_and_each_part(self):
        score=json.loads((Path(__file__).parents[1]/"sample/score.json").read_text())
        for part in ("all", "drums", "bass", "other"):
            _,pages=render_score(score,part)
            boxes=measures(pages)
            self.assertEqual(len(boxes),len(pages))
            self.assertEqual(sum(map(len,boxes)),8)
            for i,page in enumerate(boxes):
                for x,y,w,h in page:
                    self.assertTrue(0<x<x+w<=1)
                    self.assertTrue(0<y<y+h<=1)

    def test_unknown_svg_layout_keeps_score_usable(self):
        self.assertEqual(measures(["<svg/>"]),[])
