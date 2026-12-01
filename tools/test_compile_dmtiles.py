import unittest
from compile_dmtiles import lane_problem, camera_direction, bearing

class LaneChecks(unittest.TestCase):
    def test_good_tags_pass(self):
        self.assertEqual("", lane_problem({"turn:lanes": "left;through|right", "lanes": "2"}))
        self.assertEqual("", lane_problem({"turn:lanes:forward": "|through", "lanes:forward": "2"}))
        self.assertEqual("", lane_problem({"highway": "primary"}))

    def test_unknown_value_or_wrong_count_is_dropped(self):
        self.assertEqual("unknown value", lane_problem({"turn:lanes": "left|straight"}))
        self.assertEqual("lane count", lane_problem({"turn:lanes": "left|through", "lanes": "3"}))

class CameraDirection(unittest.TestCase):
    coords = {1: (53.0, -2.0), 2: (53.001, -2.0), 3: (53.002, -2.0)}   # drawn northwards

    def test_forward_is_along_the_way(self):
        self.assertEqual(0, camera_direction({"direction": "forward"}, [1, 2, 3], 1, self.coords))

    def test_backward_is_reversed_and_last_node_uses_previous_segment(self):
        self.assertEqual(180, camera_direction({"direction": "backward"}, [1, 2, 3], 2, self.coords))

    def test_other_directions_left_alone(self):
        self.assertIsNone(camera_direction({"direction": "90"}, [1, 2, 3], 1, self.coords))
        self.assertIsNone(camera_direction({}, [1, 2, 3], 1, self.coords))

    def test_bearing_east(self):
        self.assertAlmostEqual(90, bearing((53.0, -2.0), (53.0, -1.999)), delta=0.1)

if __name__ == "__main__":
    unittest.main()
