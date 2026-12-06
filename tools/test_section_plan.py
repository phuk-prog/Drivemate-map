import unittest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import section_plan as sp
import uk_region_packs as uk

SRC_NEW, SRC_OLD = "a" * 64, "b" * 64

def region_in(section, source, shards=16):
    cell = uk.shard_cells(section, shards)[0][0]
    return {"id": cell, "parentSourceSha256": source}

class SectionPlanTest(unittest.TestCase):
    def test_no_catalog_builds_first_sections_within_budget(self):
        p = sp.plan(None, SRC_NEW, 16, 4)
        self.assertEqual(p["build"], [0, 1, 2, 3])
        self.assertEqual(len(p["missing"]), 16)
        self.assertFalse(p["complete"])

    def test_missing_sections_come_before_stale_ones(self):
        cat = {"regions": [region_in(5, SRC_OLD), region_in(6, SRC_NEW)]}
        p = sp.plan(cat, SRC_NEW, 16, 16)
        self.assertEqual(p["stale"], [5])
        self.assertLess(p["build"].index(0), p["build"].index(5))

    def test_complete_when_every_section_is_current(self):
        cat = {"regions": [region_in(i, SRC_NEW) for i in range(16)]}
        p = sp.plan(cat, SRC_NEW, 16, 4)
        self.assertEqual(p["build"], [])
        self.assertTrue(p["complete"])

    def test_source_change_marks_every_section_stale(self):
        cat = {"regions": [region_in(i, SRC_OLD) for i in range(16)]}
        p = sp.plan(cat, SRC_NEW, 16, 4)
        self.assertEqual(len(p["stale"]), 16)
        self.assertEqual(p["build"], [0, 1, 2, 3])

    def test_unchanged_section_verified_for_new_source_is_current(self):
        verified = dict(region_in(3, SRC_OLD), verifiedForSourceSha256=SRC_NEW)
        cat = {"regions": [region_in(i, SRC_NEW) for i in range(16) if i != 3] + [verified]}
        p = sp.plan(cat, SRC_NEW, 16, 4)
        self.assertTrue(p["complete"])

    def test_verification_for_an_older_source_is_stale(self):
        old = dict(region_in(3, SRC_OLD), verifiedForSourceSha256="c" * 64)
        p = sp.plan({"regions": [old]}, SRC_NEW, 16, 16)
        self.assertEqual(p["stale"], [3])

if __name__ == "__main__":
    unittest.main()
