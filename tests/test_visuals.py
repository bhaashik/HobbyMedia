import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import wave

from hobby_media.timeline import Cue, write_json
from hobby_media.visuals import resolve_storyboard, scene_report, render_visuals
from hobby_media.captions import write_ass
from hobby_media.lyrics import Track


class StoryboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/"still.ppm").write_bytes(b"P6\n4 2\n255\n"+bytes([10,50,100])*8)
        self.path=self.root/"storyboard.json"
        self.assets={"still":{"path":"still.ppm","kind":"image","source":"Test asset",
                              "license":"Original test material","credit":"Test"}}
        self.cues=[Cue(.13,.8,[1],{"english":"First"}),Cue(1.16,1.9,[2,3],{"english":"Second"})]
        self.rows=[{"start":0,"asset":"still","theme":"Beginning"},
                   {"start_group":2,"asset":"still","theme":"Second"}]

    def write(self):
        write_json(self.path,{"schema_version":1,"assets":self.assets,"scenes":self.rows})
        return resolve_storyboard(self.path,self.cues,2.02,30)

    def test_anchors_and_frames(self):
        scenes=self.write()
        self.assertEqual(scenes[1].start,1.16)
        self.assertEqual(scenes[1].first_frame,round(1.16*30))
        self.assertEqual(sum(s.frames for s in scenes),math.ceil(2.02*30))
        self.assertEqual(scenes[-1].end,2.02)
        self.assertEqual(scene_report(scenes,30)["scenes"][1]["credit"],"Test")

    def test_merged_group_has_no_independent_onset(self):
        self.rows[1]["start_group"]=3
        with self.assertRaisesRegex(ValueError,"no independent cue"):
            self.write()

    def test_ambiguous_and_unordered_anchors(self):
        self.rows[1]["start"]=1.0
        with self.assertRaisesRegex(ValueError,"exactly one"):
            self.write()
        del self.rows[1]["start_group"]
        self.rows[1]["start"]=0
        with self.assertRaisesRegex(ValueError,"strictly increase"):
            self.write()

    def test_provenance_required(self):
        del self.assets["still"]["source"]
        with self.assertRaisesRegex(ValueError,"Asset source"):
            self.write()

    def test_missing_asset(self):
        self.assets["still"]["path"]="missing.jpg"
        with self.assertRaisesRegex(ValueError,"not found"):
            self.write()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
    def test_mixed_image_video_render(self):
        # A tiny synthetic silent recording and a video that has audio;
        # the video soundtrack must be discarded.
        video=self.root/"motion.mp4"
        subprocess.run(["ffmpeg","-y","-v","error","-f","lavfi","-i","color=c=red:s=320x180:r=30",
                        "-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-t","1.2",
                        "-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac",str(video)],check=True)
        audio=self.root/"source.wav"
        with wave.open(str(audio),"wb") as f:
            f.setparams((1,2,16000,0,"NONE","not compressed"))
            f.writeframes(bytes(2*32320))
        self.assets["video"]={**self.assets["still"],"path":"motion.mp4","kind":"video"}
        self.rows[1]["asset"]="video"
        self.rows[0]["motion"]="zoom_in"
        scenes=self.write()
        base=self.root/"render"
        write_ass(self.cues,base.with_suffix(".ass"),2.02,"Synthetic",
                  tracks=(Track("english"),))
        result=render_visuals(audio,base,2.02,scenes,width=320,height=180,fps=30)
        d=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams",
                                              "-of","json",str(result)]))
        self.assertEqual([s["codec_type"] for s in d["streams"]],["video","audio"])
        self.assertEqual(d["streams"][1]["channels"],1)
        self.assertEqual(int(d["streams"][0]["nb_frames"]),math.ceil(2.02*30))
