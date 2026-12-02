import unittest
from benchmark_dmtiles_uk import Archive, candidate_pairs, directed_lower_bounds
class EndpointTest(unittest.TestCase):
    def test_origin_not_sink_and_target_not_source(self):
        ar=Archive.__new__(Archive)
        ar.allowed=None
        k="1060_-40"
        nodes={1:[1,53000000,-2000000,[],[]],2:[2,53000020,-2000000,[[1,1,k,100,2200,200]],[]],3:[3,53000100,-2000000,[],[]]}
        ar.tiles={k:{}};ar.load=lambda key:nodes
        self.assertEqual(ar.near((53,-2),True)[1][0],2)
        self.assertEqual(ar.near((53,-2),False)[1][0],1)
        ar.allowed=set()
        self.assertIsNone(ar.near((53,-2),True))
    def test_candidate_order_is_deterministic(self):
        self.assertEqual(list(candidate_pairs(3,2)),[(0,0),(1,0),(0,1),(2,0),(1,1),(2,1)])

    def test_isolated_nearest_origin_tries_next_legal_candidate(self):
        ar=Archive.__new__(Archive);ar.allowed=None
        k="1060_-40"
        # Node 1 reaches only node 2, which cannot reverse without an explicit rule.
        # Node 3 has a separate directed path to node 4.
        nodes={
            1:[1,53000000,-2000000,[[1,2,k,10,2200,200]],[]],
            2:[2,53000010,-2000000,[[2,1,k,10,2200,200]],[]],
            3:[3,53000030,-2000000,[[3,4,k,20,1000000,100000]],[]],
            4:[4,53009000,-2000000,[],[]]}
        ar.tiles={k:{"crossing_ms":{}}};ar.doc={"global_rules":{}}
        ar.load=lambda key:nodes
        result=ar.route((53,-2),(53.009,-2),100,5)
        self.assertTrue(result["ok"])
        self.assertEqual(result["origin_node"],3)
        self.assertEqual(result["target_node"],4)
        self.assertEqual(result["attempts"][0]["reason"],"Directed road search exhausted")
        self.assertLessEqual(result["expanded"],100)
        self.assertFalse(ar.route((53,-2),(53.009,-2),2,5)["ok"])

class DirectedBoundsTest(unittest.TestCase):
    def test_prunes_disconnected_and_wrong_direction_cells(self):
        tiles={"A":{"crossing_ms":{"B":100}},"B":{"crossing_ms":{"C":200}},
               "C":{"crossing_ms":{"D":10}},"D":{"crossing_ms":{}},
               "E":{"crossing_ms":{"D":50}}}
        self.assertEqual(directed_lower_bounds(tiles,"C"),{"C":0,"B":200,"A":300})
        self.assertEqual(directed_lower_bounds(tiles,"C",{"A","C"}),{"C":0})
        self.assertEqual(directed_lower_bounds(tiles,"C",{"A","B"}),{})
    def test_missing_metadata_disables_pruning(self):
        self.assertIsNone(directed_lower_bounds({"A":{},"B":{"crossing_ms":{}}},"B"))
    def test_invalid_crossing_is_rejected(self):
        with self.assertRaises(ValueError):
            directed_lower_bounds({"A":{"crossing_ms":{"B":0}},"B":{"crossing_ms":{}}},"B")

if __name__=="__main__":unittest.main()
