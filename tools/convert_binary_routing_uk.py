#!/usr/bin/env python3
"""Convert an existing verified routing-only national candidate into DMB1.
No graph changes, no map publication, exact round-trip verification of each cell."""
import argparse,gzip,json,time
from pathlib import Path
from binary_routing_tile import encode,decode
from compile_dmtiles import packed,digest
from verify_uk_graph import sha_file

def convert(manifest,archive,out):
    doc=json.loads(Path(manifest).read_text());source=Path(archive);out=Path(out)
    if doc.get("format")!="drivemate-tiles-v1" or doc.get("scope")!="uk-routing-only" or doc.get("tile_encoding","json")!="json":
        raise ValueError("Expected legacy national routing-only candidate")
    if doc["archive"]["bytes"]!=source.stat().st_size or doc["archive"]["sha256"]!=sha_file(source):
        raise ValueError("Input archive digest mismatch")
    out.mkdir(parents=True,exist_ok=True);target=out/"routing.dma";tmp=out/"routing.dma.tmp"
    if target.exists() or tmp.exists():raise ValueError("Output must be new")
    old_bytes=0;old_raw=0;new_raw=0;offset=0;encode_sec=0.;decode_sec=0.;started=time.monotonic()
    try:
        with source.open("rb") as src,tmp.open("wb") as dst:
            for k,entry in doc["tiles"].items():
                src.seek(entry["offset"]);raw=src.read(entry["bytes"])
                if len(raw)!=entry["bytes"] or digest(raw)!=entry["sha256"]:raise ValueError("Tile digest mismatch "+k)
                original=gzip.decompress(raw)
                tile=decode(original);cross={}
                for node in tile["nodes"]:
                    for edge in node[3]:
                        if edge[2]!=k:
                            if edge[2] not in doc["tiles"] or edge[5]<=0:raise ValueError("Invalid crossing "+k)
                            cross[edge[2]]=min(cross.get(edge[2],edge[5]),edge[5])
                if "crossing_ms" in entry and entry["crossing_ms"]!=cross:raise ValueError("Crossing mismatch "+k)
                t=time.monotonic();binary=encode(tile);encode_sec+=time.monotonic()-t
                t=time.monotonic();roundtrip=decode(binary,"dmb1");decode_sec+=time.monotonic()-t
                if roundtrip!=tile:raise ValueError("Round trip changed graph "+k)
                blob=gzip.compress(binary,compresslevel=6,mtime=0)
                if len(blob)>8_000_000:raise ValueError("Binary cell exceeds compressed budget "+k)
                old_bytes+=len(raw);old_raw+=len(original);new_raw+=len(binary)
                dst.write(blob);entry.update(offset=offset,bytes=len(blob),sha256=digest(blob),crossing_ms=cross)
                offset+=len(blob)
        tmp.rename(target)
    finally:
        tmp.unlink(missing_ok=True)
    doc["tile_encoding"]="dmb1";doc["road_validated"]=False
    doc["archive"]={"name":target.name,"bytes":offset,"sha256":sha_file(target)}
    (out/"manifest.json").write_bytes(packed(doc))
    report={"cells":len(doc["tiles"]),"source_sha256":doc["source_sha256"],"legacy_compressed_bytes":old_bytes,"binary_compressed_bytes":offset,"legacy_raw_bytes":old_raw,"binary_raw_bytes":new_raw,"binary_encode_seconds":encode_sec,"binary_decode_seconds":decode_sec,"total_seconds":time.monotonic()-started,"every_cell_roundtrip":True,"road_validated":False}
    (out/"conversion-report.json").write_text(json.dumps(report,indent=2)+"\n");print(json.dumps(report),flush=True)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--manifest",required=True);p.add_argument("--archive",required=True);p.add_argument("--out",required=True);a=p.parse_args();convert(a.manifest,a.archive,a.out)
