import tempfile
import unittest
from pathlib import Path
from hobby_media.cli import read_groups, align, ass_time, srt_time, write_ass

class AlignmentTests(unittest.TestCase):
    def test_script_detection_and_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"sample.txt"
            p.write_text("सच\nਸਚੁ।।\nsach\ntruth\n\nਨਾਮ\nनाम\nnām\nname\n", encoding="utf-8")
            self.assertEqual(read_groups(p)[0]["gurmukhi"], "ਸਚੁ।।")
            self.assertEqual(read_groups(p)[1]["devanagari"], "नाम")

    def test_alignment_requires_matching_counts(self):
        group = dict(gurmukhi="ਨਾਮ", devanagari="नाम", roman="name", english="name")
        with self.assertRaisesRegex(ValueError, "review alignment"):
            align([group]*2, [(0,1)])
        cues = align([group]*2, [(0,1)], [1])
        self.assertEqual(cues[0].source_groups, [1,2])
        self.assertEqual(cues[0].text["english"], "name  /  name")

    def test_timestamp_formats(self):
        self.assertEqual(ass_time(62.123), "0:01:02.12")
        self.assertEqual(srt_time(62.123), "00:01:02,123")

    def test_scroll_subtitles(self):
        group = dict(gurmukhi="ਨਾਮ", devanagari="नाम", roman="name", english="name")
        cues = align([group]*2, [(0,1),(1.5,2)])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"scroll.ass"
            write_ass(cues,p,2,"Sample")
            result=p.read_text()
            self.assertIn(r"\move(",result)
            self.assertIn("Noto Sans Gurmukhi",result)
            self.assertIn("Noto Sans Devanagari",result)

if __name__ == "__main__":
    unittest.main()
