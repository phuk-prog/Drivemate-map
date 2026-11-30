import unittest
from compare_reference_lines import compare

class ReferenceLineTest(unittest.TestCase):
    def test_identical_geometry(self):
        a={"road":[(-1.92,52.47),(-1.919,52.47)]}
        r=compare(a,a)
        self.assertAlmostEqual(r["features"][0]["referenceToCandidate"]["maxMetres"],0)
    def test_offset_and_missing(self):
        a={"road":[(-1.92,52.47),(-1.919,52.47)],"missing":[(-1.92,52.47),(-1.918,52.47)]}
        b={"road":[(-1.92,52.4701),(-1.919,52.4701)],"extra":[(-1.92,52.47),(-1.918,52.47)]}
        r=compare(a,b)
        self.assertEqual(r["missing"],["missing"])
        self.assertEqual(r["unmatchedCandidate"],["extra"])
        self.assertAlmostEqual(r["features"][0]["referenceToCandidate"]["meanMetres"],11.12,places=1)
    def test_truncated_line_detected_bidirectionally(self):
        a={"r":[(-1.92,52.47),(-1.918,52.47)]}
        b={"r":[(-1.92,52.47),(-1.919,52.47)]}
        r=compare(a,b)["features"][0]
        self.assertGreater(r["referenceToCandidate"]["maxMetres"],60)
        self.assertAlmostEqual(r["candidateToReference"]["maxMetres"],0)
