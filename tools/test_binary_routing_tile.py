import unittest
from binary_routing_tile import encode,decode

class BinaryRoutingTest(unittest.TestCase):
    def test_roundtrip(self):
        tile={"nodes":[[7,53400000,-2300000,[[9,8,"1068_-46",10,123000,15000]],[[11,12,1]]]],"places":[["Sale",53400000,-2300000,"town"]],"features":[]}
        data=encode(tile)
        self.assertEqual(decode(data,"dmb1"),tile)
        for i in range(len(data)):
            with self.assertRaises(ValueError):decode(data[:i],"dmb1")
        with self.assertRaises(ValueError):decode(data+b"x","dmb1")
    def test_features_never_silently_dropped(self):
        with self.assertRaises(ValueError):encode({"nodes":[],"places":[],"features":[1]})
