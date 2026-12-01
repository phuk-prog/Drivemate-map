import unittest
from pathlib import Path
import audit_tile_sizes as a

ROOT = Path(__file__).resolve().parents[1]

class Audit(unittest.TestCase):
    def test_hilbert_tile_ids(self):
        self.assertEqual((0, 0, 0), a.zxy(0))
        self.assertEqual([(1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0)], [a.zxy(i) for i in range(1, 5)])
        self.assertEqual(5, a.first_id(2))

    def test_pilot_map_is_within_phone_limits(self):
        r = a.audit(ROOT / "pilot/wells-z12-16.pmtiles", max_zoom=16)
        self.assertGreater(r["tiles"], 50)
        self.assertGreater(r["max_features"], 0)
        self.assertEqual([], r["over_limit"])

    def test_dense_tiles_are_reported_with_their_place(self):
        old = a.MAX_FEATURES
        try:
            a.MAX_FEATURES = 10
            r = a.audit(ROOT / "pilot/wells-z12-16.pmtiles", max_zoom=16)
        finally:
            a.MAX_FEATURES = old
        self.assertTrue(r["over_limit"])
        t = r["over_limit"][0]
        self.assertTrue(12 <= t["z"] <= 16)
        self.assertIn("largest_layers", t)

    def test_zoom_cap_skips_detail_tiles(self):
        self.assertEqual(0, a.audit(ROOT / "pilot/wells-z12-16.pmtiles", max_zoom=11)["tiles"])

if __name__ == "__main__":
    unittest.main()
