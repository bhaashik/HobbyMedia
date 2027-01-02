import io
import json
import tempfile
from pathlib import Path
import threading
import subprocess
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer

try:
    import numpy as np
    from scipy.io import wavfile
    from hobby_media.recording import basic_feedback, capture_metadata, forced_feedback
    from hobby_media.studio import Studio, Handler, reference_cues
    from hobby_media.timeline import sha256_file, write_json
    AVAILABLE=True
except ImportError:
    AVAILABLE=False


@unittest.skipUnless(AVAILABLE,"Install audio extra")
class RecordingTests(unittest.TestCase):
    def setUp(self):
        self.rate=44100
        self.total=2.4
        self.x=np.zeros((round(self.total*self.rate),2),np.float32)
        rng=np.random.default_rng(2)
        for a,b in [(.2,.8),(1.3,1.9)]:
            self.x[round(a*self.rate):round(b*self.rate)]=rng.normal(0,.05,(round(b*self.rate)-round(a*self.rate),2))
        self.cues=[{"source_groups":[1],"start":.2,"end":.8},
                   {"source_groups":[2],"start":1.3,"end":1.9}]
        self.meta={"mode":"reference","reference_offset_seconds":0.,
                   "reference_played_seconds":2.4,"elapsed_seconds":2.4,"latency_correction_ms":0.}

    def test_basic_feedback_candidate(self):
        f=basic_feedback(self.x,self.rate,self.total,self.cues,self.meta)
        self.assertEqual(f["activity_sections"],2)
        self.assertTrue(f["phase_feedback"]["provisional"])
        self.assertLess(f["phase_feedback"]["mean_absolute_onset_error_seconds"],.03)
        self.assertTrue(f["playback_complete"])
        self.assertAlmostEqual(f["duration_difference_seconds"],0.)

    def test_no_fabricated_partial_or_mismatch(self):
        f=basic_feedback(self.x,self.rate,self.total,self.cues,{**self.meta,"reference_played_seconds":1.})
        self.assertIsNone(f["phase_feedback"])
        self.assertFalse(f["playback_complete"])
        f=basic_feedback(self.x,self.rate,self.total,self.cues[:1],self.meta)
        self.assertIsNone(f["phase_feedback"])

    def test_capture_metadata_rejects_invalid(self):
        with self.assertRaises(ValueError):capture_metadata({**self.meta,"mode":"accompaniment"},self.total,False)
        with self.assertRaises(ValueError):capture_metadata({**self.meta,"elapsed_seconds":9999},self.total,False)
        with self.assertRaises(ValueError):capture_metadata({**self.meta,"latency_correction_ms":float("nan")},self.total,False)

    def test_ctc_group_merge_low_evidence(self):
        result={"cues":[{"source_groups":[1],"start":.3,"end":.6},{"source_groups":[2],"start":.7,"end":1.1}],
                "ctc_diagnostics":[{"source_group":1,"geometric_mean_token_probability":.6,"fraction_tokens_below_0_1":.2},
                                   {"source_group":2,"geometric_mean_token_probability":.03,"fraction_tokens_below_0_1":.7}]}
        f=forced_feedback(result,[{"source_groups":[1,2],"start":.1}],{**self.meta,"reference_offset_seconds":.1})
        self.assertAlmostEqual(f["phrases"][0]["estimated_delay_seconds"],.1)
        self.assertTrue(f["phrases"][0]["evidence"]["low_evidence"])

    def test_ref_timeline_binding_and_onsets(self):
        groups=[{"roman":"first"},{"roman":"second"}]
        rows=reference_cues({"cues":[{"source_groups":[1],"start":.2},
                                    {"source_groups":[2],"start":1.3}]},groups,self.total)
        self.assertEqual(rows[0]["display_until"],1.3)
        self.assertNotIn("end",rows[0])
        with self.assertRaises(ValueError):
            reference_cues({"cues":[{"source_groups":[1],"start":.2}]},groups,self.total)

    def test_session_upload_select_and_range(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); audio=p/"ref.wav";wavfile.write(audio,self.rate,self.x)
            lyric=p/"lyrics.json";write_json(lyric,[{"roman":"first"},{"roman":"second"}])
            timing=p/"timing.json";write_json(timing,{"audio_sha256":sha256_file(audio),
                 "duration_seconds":self.total,"lyrics_sha256":sha256_file(lyric),"cues":self.cues})
            project=p/"project.json";write_json(project,{"schema_version":1,"title":"Synthetic test",
                 "audio":"ref.wav","lyrics":"lyrics.json","lyrics_format":"json","tracks":[{"id":"roman"}],
                 "alignment":{"method":"pause"},"output":"output"})
            session=p/"recordings"
            studio=Studio(project,audio,timing,session,accompaniment=audio)
            server=ThreadingHTTPServer(("127.0.0.1",0),Handler);server.studio=studio
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            addr=f"http://127.0.0.1:{server.server_port}"
            try:
                with urlopen(addr+"/api/config") as r:
                    cfg=json.load(r)
                self.assertEqual(cfg["title"],"Synthetic test")
                self.assertTrue(cfg["has_accompaniment"])
                with urlopen(Request(addr+"/media/reference",headers={"Range":"bytes=0-7"})) as r:
                    self.assertEqual(r.status,206);self.assertEqual(len(r.read()),8)
                headers={"Content-Type":"audio/wav","X-Studio-Token":cfg["token"],
                         "X-Recording-Metadata":json.dumps(self.meta)}
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(Request(addr+"/api/takes",data=b"x",headers={**headers,"X-Studio-Token":"bad"}))
                self.assertEqual(ctx.exception.code,403)
                with urlopen(Request(addr+"/api/takes",data=audio.read_bytes(),headers=headers)) as r:
                    row=json.load(r)
                self.assertEqual(row["status"],"ready")
                folder=session/"takes"/row["id"];self.assertTrue((folder/row["raw_name"]).is_file())
                self.assertEqual(sha256_file(folder/row["raw_name"]),sha256_file(audio))
                with urlopen(Request(addr+"/api/takes/"+row["id"]+"/select",data=b"",headers={"X-Studio-Token":cfg["token"]})) as r:
                    self.assertEqual(json.load(r)["selected"],row["id"])
                with urlopen(addr+"/api/takes") as r:
                    self.assertEqual(json.load(r)["selected"],row["id"])
                self.assertEqual(sha256_file(audio),row["audio_sha256"])
                # Browser-style Opus/WebM container from a synthetic fixture.
                webm=p/"capture.webm"
                subprocess.run(["ffmpeg","-v","error","-i",str(audio),"-c:a","libopus",str(webm)],check=True)
                with urlopen(Request(addr+"/api/takes",data=webm.read_bytes(),
                                     headers={**headers,"Content-Type":"audio/webm;codecs=opus"})) as r:
                    other=json.load(r)
                self.assertNotEqual(other["id"],row["id"])
                self.assertEqual(other["mime"],"audio/webm")
                self.assertEqual(len(studio.list_takes()),2)
                self.assertEqual(studio.selected(),row["id"])

                with self.assertRaises(ValueError):Studio(project,audio,timing,session)
            finally:
                server.shutdown();server.server_close();studio.close();t.join(timeout=2)

if __name__=="__main__":unittest.main()
