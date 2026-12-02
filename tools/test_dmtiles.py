import gzip,hashlib,json,tempfile,unittest,xml.etree.ElementTree as ET
from pathlib import Path
from compile_dmtiles import compile_tiles,key
ROOT=Path(__file__).resolve().parents[1]
SHA="8cde16000a69096b62f7a75598fb892c2d8eea34b8f2237278a785ddf125ce26"
class Tiles(unittest.TestCase):
    def test_real_map_integrity_and_cross_tile_links(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);m=compile_tiles(ROOT/"osm/wells-places-2026-11-19.osm",root,SHA)
            self.assertGreater(len(m["tiles"]),1)
            nodes={};edges=0;cross=0
            for k,info in m["tiles"].items():
                blob=(root/info["name"]).read_bytes()
                self.assertEqual(hashlib.sha256(blob).hexdigest(),info["sha256"])
                self.assertEqual(len(blob),info["bytes"])
                tile=json.loads(gzip.decompress(blob))
                for n in tile["nodes"]:
                    self.assertEqual(key(n[1]/1e6,n[2]/1e6),k)
                    self.assertNotIn(n[0],nodes)
                    nodes[n[0]]=(k,n)
            for k,n in nodes.values():
                for e in n[3]:
                    edges+=1
                    self.assertEqual(nodes[e[1]][0],e[2])
                    if e[2]!=k:cross+=1
            self.assertGreater(edges,500);self.assertGreater(cross,0)
            self.assertFalse(m["road_validated"])
    def test_camera_direction_requires_one_source_way(self):
        # Public pinned fixture; inject a camera into a road interior, then share it with a crossing way.
        tree=ET.parse(ROOT/"osm/wells-places-2026-11-19.osm")
        osm=tree.getroot()
        refs_by_way=[[int(n.attrib["ref"]) for n in w.findall("nd")] for w in osm.findall("way")
                     if any(t.attrib=={"k":"highway","v":"residential"} for t in w.findall("tag"))]
        all_refs=[int(n.attrib["ref"]) for w in osm.findall("way") for n in w.findall("nd")]
        refs=next(refs for refs in refs_by_way if len(refs)>2 and all_refs.count(refs[1])==1)
        node=next(n for n in osm.findall("node") if int(n.attrib["id"])==refs[1])
        ET.SubElement(node,"tag",k="highway",v="speed_camera")
        ET.SubElement(node,"tag",k="direction",v="forward")
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            def compile_camera(name):
                src=root/(name+".osm");tree.write(src)
                out=root/name
                manifest=compile_tiles(src,out,hashlib.sha256(src.read_bytes()).hexdigest())
                rows=[row for info in manifest["tiles"].values()
                      for row in json.loads(gzip.decompress((out/info["name"]).read_bytes())).get("roadside_nodes",[])
                      if row[0]==refs[1]]
                self.assertEqual(1,len(rows))
                return rows[0][3]
            self.assertIn("drivemate:direction",compile_camera("unique"))
            way=ET.SubElement(osm,"way",id="999999999999")
            for ref in (refs[0],refs[1],refs[2]):ET.SubElement(way,"nd",ref=str(ref))
            ET.SubElement(way,"tag",k="highway",v="service")
            self.assertNotIn("drivemate:direction",compile_camera("shared"))

    def test_bad_source_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):compile_tiles(ROOT/"osm/wells-places-2026-11-19.osm",d,"0"*64)
if __name__=="__main__":unittest.main()
