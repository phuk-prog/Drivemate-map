"""Fresh mutation checks; uses no historic DriveMate fixtures or test utilities."""
import copy
import json
from pathlib import Path
import unittest
from map_metadata import evaluate

class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.snap=json.loads(Path(__file__).with_name("release-metadata-snapshot.json").read_text())
    def assert_check(self,snap,id,status):
        actual=[c["status"] for c in evaluate(snap) if c["id"]==id]
        self.assertEqual(actual,[status])
    def mutate(self,kind):
        s=copy.deepcopy(self.snap)
        return s,next(p for p in s["release_probes"] if p["kind"]==kind)
    def test_current_snapshot(self):
        checks=evaluate(self.snap)
        self.assertFalse([x for x in checks if x["status"]=="FAIL"])
        self.assert_check(self.snap,"routing.manifest","PASS")
        self.assert_check(self.snap,"map.overview_digest","PASS")
        self.assert_check(self.snap,"search.gzip","PASS")
        self.assert_check(self.snap,"data.bytes","BLOCKED")
    def test_corrupt_digest_metadata(self):
        s,p=self.mutate("overview_map")
        next(a for a in p["assets"] if a["name"]=="uk-base.pmtiles")["digest"]="sha256:"+"0"*64
        self.assert_check(s,"map.overview_digest","FAIL")
    def test_missing_digest(self):
        s,p=self.mutate("search")
        next(a for a in p["assets"] if a["name"]=="uk.dmsearch.gz")["digest"]=None
        self.assert_check(s,"search.gzip","BLOCKED")
    def test_chunk_gap_and_total(self):
        s,p=self.mutate("routing_core")
        p["assets"]=[a for a in p["assets"] if a["name"]!="uk.dmcore.001.gz"]
        self.assert_check(s,"uk.dmcore.chunk_metadata","FAIL")
        self.assert_check(s,"routing.compressed_total","FAIL")
    def test_duplicate_asset(self):
        s,p=self.mutate("overview_map")
        p["assets"].append(p["assets"][0].copy())
        self.assert_check(s,"overview_map.assets","FAIL")
    def test_region_missing(self):
        s,p=self.mutate("overview_map")
        p["assets"]=[a for a in p["assets"] if a["name"]!="wales.pmtiles"]
        self.assert_check(s,"map.region_asset.wales","FAIL")
    def test_wrong_release(self):
        s,p=self.mutate("routing_core")
        p["tag"]="different"
        self.assert_check(s,"routing_core.identity","FAIL")
    def test_bad_region_coordinates(self):
        s,p=self.mutate("overview_map")
        s["region_catalogue"]["content"]["regions"][0]["bbox"]=[2,3,-2,4]
        self.assert_check(s,"map.region_bbox.uk-base","FAIL")
    def test_missing_pin_cannot_pass(self):
        s=copy.deepcopy(self.snap)
        del s["app_data_pins"]["search"]["gz_sha256"]
        self.assert_check(s,"search.pin","FAIL")
    def test_unavailable_probe(self):
        s,p=self.mutate("routing_core")
        p["found"]=False
        self.assert_check(s,"routing_core.release","BLOCKED")

if __name__=="__main__": unittest.main()
