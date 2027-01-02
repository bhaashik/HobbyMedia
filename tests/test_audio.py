import json
import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
    from scipy.io import wavfile
    from hobby_media.audio import (apply_pauses, compare_starts, mix_tracks,
                                   plan_pauses, check_binding, reserve_outputs, rms)
    from hobby_media.separation import separate_pcm
    from hobby_media.timeline import sha256_file
    from hobby_media.audio_cli import main
    AVAILABLE=True
except ImportError:
    AVAILABLE=False


@unittest.skipUnless(AVAILABLE,"Install the audio extra")
class AudioTests(unittest.TestCase):
    def setUp(self):
        self.sr=1000
        self.x=np.zeros((4000,2),np.float32)
        self.x[100:1000,0]=.3
        self.x[100:1000,1]=.2
        self.x[2000:3100,0]=.2
        self.x[2000:3100,1]=.4
        self.cues=[{"source_groups":[1],"start":.1,"end":1.},
                   {"source_groups":[2],"start":2.,"end":3.1}]
        self.ref=[{"source_groups":[1],"start":.1},{"source_groups":[2],"start":1.3}]

    def test_quiet_cut_preserves_vocal(self):
        cuts,cap=plan_pauses(self.x,self.sr,self.cues,self.ref,reference_duration=3.3)
        y,shifted=apply_pauses(self.x,self.sr,self.cues,cuts)
        cut=sum(q["end_sample"]-q["start_sample"] for q in cuts)
        self.assertGreaterEqual(cut,650)
        self.assertLessEqual(cut,750)
        self.assertEqual(len(y),len(self.x)-cut)
        np.testing.assert_array_equal(self.x[100:1000],y[100:1000])
        np.testing.assert_array_equal(self.x[2000:3100],y[2000-cut:3100-cut])
        self.assertLess(compare_starts(shifted,self.ref)["mean_absolute_seconds"],.05)

    def test_no_cut_no_silence(self):
        x=self.x.copy()
        x[1000:2000]=.1
        cuts,cap=plan_pauses(x,self.sr,self.cues)
        self.assertEqual(cuts,[])
        self.assertEqual(cap,0)
        y,c=apply_pauses(x,self.sr,self.cues,cuts)
        np.testing.assert_array_equal(x,y)

    def test_no_cut_when_already_aligned(self):
        cuts,cap=plan_pauses(self.x,self.sr,self.cues,self.cues,reference_duration=4)
        self.assertEqual(cuts,[])

    def test_reject_unsafe_cut_and_mismatch(self):
        with self.assertRaisesRegex(ValueError,"protected"):
            apply_pauses(self.x,self.sr,self.cues,[{"after_cue":1,"start_sample":500,"end_sample":1300}])
        with self.assertRaisesRegex(ValueError,"same lyric grouping"):
            compare_starts(self.cues,[{"source_groups":[1,2],"start":0.}])

    def test_mix_exact_linear_gain_and_stereo(self):
        v=np.array([[.8,.8],[.2,.2],[-.1,-.1],[.8,.8]],np.float32)
        a=np.array([[.4,-.2],[.5,.7]],np.float32)
        y,r=mix_tracks(v,a,10,relative_db=-6,backing_offset=.1)
        expected=v.copy()
        expected[1:3]+=a*10**(r["accompaniment_gain_db"]/20)
        expected*=10**(r["master_gain_db"]/20)
        np.testing.assert_allclose(y,expected,atol=1e-7)
        self.assertLessEqual(np.max(abs(y)),10**(-1/20)+1e-7)
        self.assertAlmostEqual(r["output_seconds"],.4)
        self.assertAlmostEqual(r["accompaniment_output_rms_dbfs"]-r["vocal_output_rms_dbfs"],-6)
        self.assertEqual(r["pitch_shift_semitones"],0)
        self.assertFalse(r["time_stretch"])

    def test_negative_offset_preserves_full_both_tracks(self):
        y,r=mix_tracks(self.x,self.x[:2000],self.sr,backing_offset=-.3)
        self.assertEqual(len(y),4300)
        self.assertEqual(r["vocal_start_seconds"],.3)
        self.assertEqual(r["accompaniment_start_seconds"],0.)

    def test_mdx_identity_stereo_and_residual(self):
        # Synthetic noise only; small spectral settings exercise chunk joins and
        # channel packing, not the actual neural model.
        x=np.random.default_rng(8).normal(0,.03,(875,2)).astype(np.float32)
        x[:,1]*=.3
        b,v=separate_pcm(x,lambda inp:inp,n_fft=64,hop=16,freq=33,frames=12,overlap=.25)
        np.testing.assert_allclose(b,x,atol=2e-7)
        np.testing.assert_allclose(v,0,atol=2e-7)
        b,v=separate_pcm(x,lambda inp:inp*.5,n_fft=64,hop=16,freq=33,frames=12)
        np.testing.assert_allclose(b,x*.5,atol=2e-7)
        np.testing.assert_allclose(b+v,x,atol=2e-7)

    def test_binding_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"audio.wav"
            p.write_bytes(b"mock audio")
            with self.assertRaisesRegex(ValueError,"sha256"):
                check_binding({"audio_sha256":"stale"},p,1.)
            check_binding({"audio_sha256":sha256_file(p),"duration_seconds":1},p,1.)
            with self.assertRaises(ValueError):
                reserve_outputs([p],[p])
            with self.assertRaises(FileExistsError):
                reserve_outputs([p])


if __name__=="__main__":unittest.main()
