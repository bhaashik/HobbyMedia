import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path

from hobby_media.lyrics import Track, read_groups, validate_tracks
from hobby_media.project import create_alignment, init_project, load_project, load_timeline, render_project
from hobby_media.timeline import materialize_cues, read_json, write_json


class LyricsTests(unittest.TestCase):
    def test_arbitrary_tracks(self):
        tracks=(Track("devanagari"), Track("urdu"), Track("roman"), Track("english"))
        rows=[{"devanagari":"नमस्ते", "urdu":"آداب", "roman":"namaste", "english":"hello"}]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"lyrics.txt"
            path.write_text("\n".join(rows[0].values()), encoding="utf-8")
            self.assertEqual(read_groups(path, tracks, "blocks"), rows)
            path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            self.assertEqual(read_groups(path, tracks, "json"), rows)
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                read_groups(path, tracks, "json")

    def test_bad_tracks(self):
        with self.assertRaises(ValueError):
            validate_tracks((Track("roman"), Track("roman")))
        with self.assertRaises(ValueError):
            Track("x", active="invalid")

    def test_invalid_cue_order_and_text(self):
        groups=[{"roman":"one"}, {"roman":"two"}]
        for cues in (
            [{"start":0,"end":1,"source_groups":[2,1]}],
            [{"start":0,"end":1,"source_groups":[1,2],"text":{"roman":"wrong"}}],
            [{"start":0,"end":1,"source_groups":[1]}],
            [{"start":0,"end":1,"source_groups":[1]}, {"start":.9,"end":2,"source_groups":[2]}],
        ):
            with self.assertRaises(ValueError):
                materialize_cues({"cues":cues},groups,2)


@unittest.skipUnless(shutil.which("ffprobe"), "ffprobe required")
class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        audio=self.root/"audio.wav"
        with wave.open(str(audio),"wb") as f:
            f.setparams((1,2,8000,0,"NONE","not compressed"))
            f.writeframes(b"\0\0"*16000)
        text=self.root/"lyrics.txt"
        text.write_text("नमस्ते\nhello\n\nफिर मिलेंगे\ngoodbye\n",encoding="utf-8")
        self.manifest=init_project(self.root/"song","Example",audio,text,["devanagari","english"])
        self.data=read_json(self.manifest)
        self.data["alignment"]={"method":"import","path":"timings.json"}
        write_json(self.manifest,self.data)
        write_json(self.manifest.parent/"timings.json",{"cues":[
            {"start":.1,"end":.8,"source_groups":[1]},
            {"start":1.1,"end":1.9,"source_groups":[2]}]})

    def test_import_export_and_stale_data(self):
        p=load_project(self.manifest)
        timeline=create_alignment(p)
        self.assertEqual(len(timeline["cues"]),2)
        self.assertEqual(timeline["timebase"],"seconds")
        base=render_project(p,no_render=True)
        self.assertIn("नमस्ते\nhello",base.with_suffix(".srt").read_text())
        self.assertIn(r"\move(",base.with_suffix(".ass").read_text())
        with self.assertRaisesRegex(ValueError,"--force"):
            create_alignment(p)
        p.lyrics.write_text("changed\nhello\n\nफिर मिलेंगे\ngoodbye\n",encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"stale"):
            load_timeline(p)

    def test_export_collision(self):
        self.data["output"]="."
        self.data["output_name"]="timings"
        write_json(self.manifest,self.data)
        with self.assertRaisesRegex(ValueError,"conflict"):
            load_project(self.manifest)

    def test_single_mode(self):
        p=load_project(self.manifest)
        create_alignment(p)
        self.data["render"]["mode"]="single"
        write_json(self.manifest,self.data)
        base=render_project(load_project(self.manifest),no_render=True)
        self.assertNotIn(r"\move(",base.with_suffix(".ass").read_text())

if __name__=="__main__":
    unittest.main()
