import unittest

try:
    import numpy as np
except ImportError:
    np=None

if np is not None:
    from hobby_media.ctc import ctc_viterbi, log_softmax, encode_groups, normalize_gurmukhi, wav2vec2_geometry


@unittest.skipIf(np is None, "Install hobby-media[ctc] for CTC tests")
class CTCAlignmentTests(unittest.TestCase):
    def test_known_monotone_path(self):
        # 0=blank, 1=a, 2=b; high acoustic evidence at chosen frames.
        logits = np.full((7,3),-8.0)
        logits[np.arange(7),[0,1,1,0,2,2,0]]=8
        spans=ctc_viterbi(log_softmax(logits),[1,2],blank=0)
        self.assertEqual([x[:2] for x in spans],[(1,3),(4,6)])
        self.assertTrue(all(x[2]>-.01 for x in spans))

    def test_repeated_tokens_need_blank(self):
        logits=np.full((5,2),-8.0)
        logits[np.arange(5),[0,1,0,1,0]]=8
        spans=ctc_viterbi(log_softmax(logits),[1,1],blank=0)
        self.assertEqual([x[:2] for x in spans],[(1,2),(3,4)])
        with self.assertRaisesRegex(ValueError,"Too few"):
            ctc_viterbi(log_softmax(logits[:2]),[1,1],0)

    def test_group_tokens_and_normalization(self):
        vocab={"|":0,"ਕ":1,"ਾ":2,"ਨ":3,"ਮ":4}
        groups=[{"gurmukhi":"ਕਾ ॥"},{"gurmukhi":"ਨਾਮ"}]
        target,ranges,normalized=encode_groups(groups,vocab)
        self.assertEqual(target,[1,2,0,3,2,4])
        self.assertEqual(ranges,[(0,2),(3,6)])
        self.assertEqual(normalized,["ਕਾ","ਨਾਮ"])
        with self.assertRaisesRegex(ValueError,"Unsupported"):
            normalize_gurmukhi("ਕx",vocab)

    def test_geometry(self):
        self.assertEqual(wav2vec2_geometry({"conv_kernel":[10,3,3,3,3,2,2],"conv_stride":[5,2,2,2,2,2,2]}),(320,400))

if __name__=="__main__":
    unittest.main()
