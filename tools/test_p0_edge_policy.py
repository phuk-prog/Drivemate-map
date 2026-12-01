import unittest
from verify_unified_geometry import validate_edge_policy

class EdgePolicyTest(unittest.TestCase):
    def test_one_way_roundabout_and_reverse(self):
        validate_edge_policy({"highway":"residential","oneway":"yes"},True)
        with self.assertRaises(ValueError):
            validate_edge_policy({"highway":"residential","oneway":"yes"},False)
        validate_edge_policy({"highway":"residential","oneway":"-1"},False)
        with self.assertRaises(ValueError):
            validate_edge_policy({"highway":"primary","junction":"roundabout"},False)
        validate_edge_policy({"highway":"primary","junction":"roundabout","oneway":"no"},False)
    def test_access_and_conditions(self):
        for tags in ({"highway":"service","access":"private"},
                     {"highway":"residential","motor_vehicle:conditional":"no @ (Mo-Fr)"},
                     {"highway":"footway"},{"highway":"residential","area":"yes"}):
            with self.assertRaises(ValueError):validate_edge_policy(tags,True)
        validate_edge_policy({"highway":"service","access":"private","motorcar":"yes"},True)
