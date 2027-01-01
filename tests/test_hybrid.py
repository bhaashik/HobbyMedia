import unittest
from hobby_media.hybrid import combine

class HybridTests(unittest.TestCase):
    def setUp(self):
        self.groups=[{"gurmukhi":x,"devanagari":x,"roman":x,"english":x} for x in ["a","b"]]
        self.pause={"audio":"test.wav","duration_seconds":5,"cues":[{"source_groups":[1,2],"start":1,"end":4}]}
    def ctc(self, split):
        return {"audio":"test.wav","duration_seconds":5,"cues":[
            {"source_groups":[1],"text":self.groups[0],"start":1.1,"end":1.8},
            {"source_groups":[2],"text":self.groups[1],"start":split,"end":3.9},
        ]}
    def test_explicit_consent_required(self):
        with self.assertRaisesRegex(ValueError,"provisional"):
            combine(self.groups,self.pause,[self.ctc(2),self.ctc(2.1)])
    def test_agreement(self):
        d=combine(self.groups,self.pause,[self.ctc(2),self.ctc(2.1)],allow_provisional_splits=True)
        self.assertEqual(d["cues"][0]["end"],2.05)
        self.assertEqual(d["cues"][1]["start"],2.05)
        self.assertTrue(d["hybrid_diagnostics"][1]["internal_split_provisional"])
    def test_disagreement(self):
        with self.assertRaisesRegex(ValueError,"disagree"):
            combine(self.groups,self.pause,[self.ctc(2),self.ctc(2.5)],allow_provisional_splits=True)
