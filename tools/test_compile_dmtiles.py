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


from compile_dmtiles import lane_connections, turn_angle

class LaneConnections(unittest.TestCase):
    def test_turn_angle_sign(self):
        self.assertEqual(-90, turn_angle(0, 270))
        self.assertEqual(90, turn_angle(350, 80))

    def test_each_lane_reaches_its_exit(self):
        # Heading north into a junction: road 10 goes left (west), 20 ahead (north), 30 right (east).
        exits = [(10, 270), (20, 0), (30, 90)]
        self.assertEqual([[10, 20], [30]], lane_connections("left;through|right", 0, exits))

    def test_unknown_or_unmatched_arrows_get_nothing(self):
        self.assertEqual([[], [20]], lane_connections("sharp_left|through", 0, [(20, 5)]))

from compile_dmtiles import bearing

class BackwardLanes(unittest.TestCase):
    def test_backward_arrival_heading_is_reversed(self):
        # A road drawn north (1 -> 2): travelling backward arrives at node 1 heading south.
        a, b = (53.0, -2.0), (53.001, -2.0)
        self.assertAlmostEqual(180, bearing(b, a), delta=0.1)
        # Heading south, an exit to the east is a left turn.
        self.assertEqual([[30], [20]], lane_connections("left|through", 180, [(30, 90), (20, 180)]))

if __name__ == "__main__":
    unittest.main()
