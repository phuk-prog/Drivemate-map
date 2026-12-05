#!/usr/bin/env python3
"""Build bounded Stockport data from an exact published UK OSM source, not live Overpass."""
import argparse,hashlib,json,os,re,subprocess,sys,tempfile,urllib.request
from pathlib import Path
from compile_dmtiles import compile_tiles
from verify_unified_geometry import verify
# Same UK source as the UK display tiles pinned by the app (tiles-20261125T0353Z, restored copy of
# tiles-20261125T2359Z: build-report source_release). Keep the two paired when either is rebuilt.
TAG="uk-map-20261125T034434Z-2c31f7d0c5c7"
MANIFEST_SHA="76e19fd9e582b1a0f1dd8231378d41754493f508211ca9953940dea2a1111be0"
URL="https://github.com/phuk-prog/Drivemate-map/releases/download/"+TAG+"/"
BBOX="-2.245,53.365,-2.135,53.425"
REGIONS={"five-ways-birmingham":"-1.945,52.455,-1.890,52.490","stockport":BBOX,"south-manchester":"-2.335,53.380,-2.235,53.445","south-manchester-stockport-corridor":"-2.295,53.380,-2.150,53.430"}
def open_asset(name):
    return urllib.request.urlopen(urllib.request.Request(URL+name,headers={"User-Agent":"DriveMate-unified-map-QA/1.0","Accept-Encoding":"identity"}),timeout=120)
FILTER=["w/highway","w/building","w/waterway","w/natural=water","w/landuse","w/leisure","w/route=ferry","n/amenity","n/tourism","n/highway=motorway_junction,traffic_signals,crossing,speed_camera","n/traffic_calming","n/addr:postcode","r/type=restriction,enforcement"]
MAX_XML=160_000_000
def filter_clip(clip,filtered):
    """The map layers a pack needs, from an extract cut with complete_ways."""
    subprocess.run(["osmium","tags-filter",str(clip),*FILTER,"-o",str(filtered),"--overwrite"],check=True)
def build_from_clip(clip,out,region_id,bbox,source_tag,source_sha,scope):
    """Compile one region pack from an already cut extract (shared by the pilots and the UK grid)."""
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dm-region-") as work:
        w=Path(work);filtered=w/"filtered.osm.pbf";xml=w/"region.osm"
        filter_clip(clip,filtered)
        subprocess.run(["osmium","cat",str(filtered),"-o",str(xml)],check=True)
        print(region_id,'XML bytes',xml.stat().st_size,flush=True)
        if xml.stat().st_size>MAX_XML:raise ValueError(region_id+" extract exceeds bounded XML size")
        digest=hashlib.sha256(xml.read_bytes()).hexdigest()
        compile_tiles(xml,out,digest,max_source_bytes=MAX_XML)
    meta=json.loads((out/"manifest.json").read_text())
    meta.update({"scope":scope,"region_id":region_id,"parent_source_tag":source_tag,"parent_source_sha256":source_sha,"bbox":bbox})
    (out/"manifest.json").write_text(json.dumps(meta,separators=(",",":"),sort_keys=True))
    report=verify(out);report["parent_source_tag"]=source_tag;report["parent_source_sha256"]=source_sha;report["bbox"]=bbox
    (out/"alignment-report.json").write_text(json.dumps(report,indent=2)+"\n")
    return report
def main():
    p=argparse.ArgumentParser();p.add_argument("--out",required=True);p.add_argument("--region",choices=sorted(REGIONS),default="stockport");p.add_argument("--signals-out",type=Path);p.add_argument("--roadside-out",type=Path);p.add_argument("--search-out",type=Path);a=p.parse_args()
    bbox=REGIONS[a.region];out=Path(a.out).resolve();out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dm-stockport-") as work:
        w=Path(work);pbf=w/"uk.osm.pbf"
        with open_asset("manifest.json") as r:raw=r.read(100_001)
        if hashlib.sha256(raw).hexdigest()!=MANIFEST_SHA:raise ValueError("Pinned source manifest mismatch")
        m=json.loads(raw)
        if m["tag"]!=TAG or m["licence"]!="ODbL-1.0" or not 1<=len(m["parts"])<=8:raise ValueError("Source metadata mismatch")
        full=hashlib.sha256();total=0
        with pbf.open("wb") as stream:
            for i,part in enumerate(m["parts"]):
                name=part["name"];expected=part["bytes"]
                if name!=f"uk.osm.pbf.part-{i:03}" or not 0<expected<=850_000_000:raise ValueError("Invalid part")
                h=hashlib.sha256();size=0
                with open_asset(name) as r:
                    while True:
                        chunk=r.read(4*1024*1024)
                        if not chunk:break
                        size+=len(chunk)
                        if size>expected:raise ValueError("Part too long")
                        h.update(chunk);full.update(chunk);stream.write(chunk)
                if size!=expected or h.hexdigest()!=part["sha256"]:raise ValueError("Part integrity failure")
                total+=size;print("Verified",name,size,flush=True)
        if total!=m["bytes"] or full.hexdigest()!=m["sha256"]:raise ValueError("UK source integrity")
        clip=w/"stockport.osm.pbf";filtered=w/"stockport-filtered.osm.pbf";xml=w/"stockport.osm"
        subprocess.run(["osmium","extract","-b",bbox,"-s","complete_ways","-o",str(clip),str(pbf)],check=True)
        if a.signals_out:
            from build_traffic_signals import extract
            extract(pbf,m["sha256"],a.signals_out)
        if a.roadside_out:
            from build_roadside_points import extract as extract_roadside
            extract_roadside(pbf,m["sha256"],a.roadside_out)
        if a.search_out:
            from build_uk_search import extract as extract_search
            extract_search(pbf,m["sha256"],a.search_out)
        pbf.unlink()
        report=build_from_clip(clip,out,a.region,bbox,TAG,m["sha256"],"stockport-unified-pilot" if a.region=="stockport" else "regional-unified-pilot")
        print("UNIFIED_STOCKPORT",json.dumps(report),flush=True)
if __name__=="__main__":main()
