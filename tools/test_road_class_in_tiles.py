"""Route preferences need a road class on every routing edge (quality-lab Phase 2.2).

The Android router decides 'avoid motorways / ferries / unpaved' from the compiled way tags, so every way in a
compiled tile must carry `highway`. This compiles the committed Wells extract and checks that, and that unpaved
surfaces stay visible to the avoidance rule. Network-free.
"""
import gzip, hashlib, json, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compile_dmtiles as c

OSM = Path(__file__).resolve().parent.parent / "osm" / "wells-somerset-2026-11-18.osm"


class RoadClassInTilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        c.compile_tiles(OSM, cls.dir.name, hashlib.sha256(OSM.read_bytes()).hexdigest(), max_source_bytes=50_000_000)
        cls.rows = []
        for f in sorted(Path(cls.dir.name).glob("*.dmt.gz")):
            cls.rows += json.loads(gzip.open(f).read())["features"]

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_every_routing_way_has_a_road_class(self):
        self.assertGreater(len(self.rows), 500)
        missing = [r[0] for r in self.rows if not r[1].get("highway") and r[1].get("route") != "ferry"]
        self.assertEqual([], missing)

    def test_road_classes_are_ordinary_osm_values(self):
        classes = {r[1].get("highway") for r in self.rows if r[1].get("highway")}
        self.assertTrue({"residential", "primary"} & classes, classes)
        for k in classes:
            self.assertRegex(k, r"^[a-z_]+$")

    def test_surface_tags_survive_for_unpaved_avoidance(self):
        surfaces = [r[1].get("surface") for r in self.rows if r[1].get("surface")]
        self.assertTrue(surfaces, "no surface tags kept: 'avoid unpaved' could not work")


if __name__ == "__main__":
    unittest.main()
