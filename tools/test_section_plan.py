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
    def test_cached_lookup_preserves_every_base_cell_and_split_assignment(self):
        for section in range(16):
            for cid,_ in uk.shard_cells(section,16):
                self.assertEqual(sp.section_of(cid,16),section)
                self.assertEqual(sp.section_of(cid+'-1-3',16),section)
        self.assertIsNone(sp.section_of('unknown',16))

    def test_invalid_plans_never_report_empty_coverage_as_complete(self):
        for shards,budget in ((0,4),(16,0),(257,4),(16,-1)):
            with self.assertRaises(ValueError):sp.plan(None,SRC_NEW,shards,budget)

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

if __name__ == "__main__":
    unittest.main()
