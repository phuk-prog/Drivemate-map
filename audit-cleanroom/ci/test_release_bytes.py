"""New synthetic fault detection only; no historical map data or fixtures."""
import gzip, hashlib, io, json, struct, tempfile, unittest
from pathlib import Path
from verify_release_bytes import IntegrityFailure, inspect, partition, pmtiles_header, verify

class ReleaseBytesTests(unittest.TestCase):
    def metadata(self, data, name="foo.json",kind="routing_core"):
        return {"name":name,"kind":kind,"key":kind+"/"+name,"repo":"phuk-prog/Drivemate-map","tag":"synthetic",
                "size":len(data),"digest":"sha256:"+hashlib.sha256(data).hexdigest()}
    def fake(self,data): return lambda *args,**kwargs: io.BytesIO(data)
    def test_json_actual_bytes(self):
        d=b'{"valid":true}'
        a=self.metadata(d)
        self.assertEqual(verify(a,{},self.fake(d))["status"],"PASS")
        self.assertEqual(verify(a,{},self.fake(d[:-1]))["status"],"FAIL")
        self.assertEqual(verify(a,{},self.fake(b'X'+d[1:]))["status"],"FAIL")
        self.assertEqual(verify(a,{},self.fake(d+b"x"))["status"],"FAIL")
    def test_invalid_json(self):
        d=b"junk"
        self.assertEqual(verify(self.metadata(d),{},self.fake(d))["status"],"FAIL")
    def test_blocked_network(self):
        def blocked(*a,**kw): raise TimeoutError("test")
        self.assertEqual(verify(self.metadata(b"{}"),{},blocked)["status"],"BLOCKED")
    def test_search_decompression_and_pin(self):
        raw=b"fresh made-up search material"
        d=gzip.compress(raw)
        a=self.metadata(d,"uk.dmsearch.gz","search")
        pins={"search":{"raw_bytes":len(raw),"raw_sha256":hashlib.sha256(raw).hexdigest()}}
        self.assertEqual(verify(a,pins,self.fake(d))["status"],"PASS")
        pins["search"]["raw_sha256"]="0"*64
        self.assertEqual(verify(a,pins,self.fake(d))["status"],"FAIL")
        corrupt=bytearray(d); corrupt[-8]^=1
        self.assertEqual(verify(self.metadata(corrupt,a["name"],a["kind"]),pins,self.fake(corrupt))["status"],"FAIL")
    def test_pmtiles_header(self):
        h=bytearray(127);h[:7]=b"PMTiles";h[7]=3
        struct.pack_into("<8Q",h,8,127,4,131,3,0,0,134,10)
        d=bytes(h)+b"x"*17
        self.assertEqual(verify(self.metadata(d,"mock.pmtiles"),{},self.fake(d))["status"],"PASS")
        struct.pack_into("<8Q",h,8,127,4,129,3,0,0,134,10)
        bad=bytes(h)+b"x"*17
        self.assertEqual(verify(self.metadata(bad,"mock.pmtiles"),{},self.fake(bad))["status"],"FAIL")
        struct.pack_into("<8Q",h,8,127,4,131,3,0,0,134,100)
        bad=bytes(h)+b"x"*17
        self.assertEqual(verify(self.metadata(bad,"mock.pmtiles"),{},self.fake(bad))["status"],"FAIL")
    def test_shards_exactly_once(self):
        items=[{"key":str(i),"size":i+1} for i in range(40)]
        shards=partition(items,6)
        self.assertEqual(sorted(x["key"] for g in shards for x in g), sorted(x["key"] for x in items))
        self.assertEqual(partition(items[::-1],6),shards)
if __name__=="__main__": unittest.main()
