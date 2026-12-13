import copy, unittest, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import compile_dmtiles as c


def tile(*features):
    return {"nodes": [], "places": [], "features": list(features)}


class SlimOversizedTileTest(unittest.TestCase):
    house = [1, {"building": "house", "name": "Hall", "addr:street": "High Street", "source": "survey"}, [], []]
    road = [2, {"highway": "residential", "source:maxspeed": "GB:nsl_single"}, [], []]

    def test_tile_within_the_limit_is_left_alone(self):
        tiles = {"a": tile(copy.deepcopy(self.house))}
        c.slim_oversized(tiles, limit=10_000)
        self.assertEqual(tiles["a"]["features"][0], self.house)

    def test_oversized_tile_drops_spare_building_details_only(self):
        house, road = copy.deepcopy(self.house), copy.deepcopy(self.road)
        tiles = {"a": tile(house, road), "b": tile(house)}
        c.slim_oversized(tiles, limit=10)
        self.assertEqual(house[1], {"building": "house", "name": "Hall"})
        self.assertEqual(road, self.road)
        self.assertIs(tiles["b"]["features"][0], house)     # the neighbouring tile holds the same copy


if __name__ == "__main__":
    unittest.main()
