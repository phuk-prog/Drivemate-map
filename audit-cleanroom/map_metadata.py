"""New, independent release-metadata check. Does NOT download or validate map bytes."""
import argparse
import json
import re
from pathlib import Path

def evaluate(snapshot):
    checks=[]
    def check(id,status,detail):
        checks.append(dict(id=id,status=status,detail=detail))
    pins=snapshot.get("app_data_pins",{})
    probes=snapshot.get("release_probes",[])
    if not isinstance(probes,list) or not isinstance(pins,dict):
        return [dict(id="MAP-INPUT",status="FAIL",detail="invalid snapshot structure")]
    for kind in ("routing_core","overview_map","search"):
        pin=pins.get(kind,{})
        digest_keys={"routing_core":["manifest_sha256"],"overview_map":["sha256"],"search":["gz_sha256","raw_sha256"]}[kind]
        size_keys={"routing_core":["download_bytes"],"overview_map":[],"search":["gz_bytes","raw_bytes"]}[kind]
        valid_pin=isinstance(pin,dict) and all(isinstance(pin.get(k),str) and pin[k] for k in ["repo","release"])
        valid_pin=valid_pin and all(isinstance(pin.get(k),str) and re.fullmatch(r"[a-f0-9]{64}",pin[k]) for k in digest_keys)
        valid_pin=valid_pin and all(type(pin.get(k)) is int and pin[k]>0 for k in size_keys)
        valid_pin=valid_pin and (kind!="overview_map" or isinstance(pin.get("file"),str) and bool(pin["file"]))
        if not valid_pin:
            check(kind+".pin","FAIL","missing or malformed pins; cannot silently skip required comparison")
            continue
        matches=[p for p in probes if isinstance(p,dict) and p.get("kind")==kind]
        if len(matches)!=1:
            check(kind+".probe","BLOCKED","missing or ambiguous metadata observation")
            continue
        p=matches[0]
        if p.get("tag")!=pin.get("release") or p.get("repo")!=pin.get("repo"):
            check(kind+".identity","FAIL","observed release does not match app pin")
            continue
        if p.get("found") is not True:
            check(kind+".release","BLOCKED","release fetch unsuccessful; no absence claim")
            continue
        check(kind+".identity","PASS","pinned repository and tag returned")
        items=p.get("assets")
        if not isinstance(items,list) or any(not isinstance(a,dict) or not isinstance(a.get("name"),str) for a in items):
            check(kind+".assets","FAIL","malformed asset metadata")
            continue
        assets={a["name"]:a for a in items}
        if len(assets)!=len(items):
            check(kind+".assets","FAIL","duplicate asset names")
            continue
        def asset(name,label,digest=None,size=None):
            a=assets.get(name)
            if not a:
                check(label,"FAIL",f"{name} missing from returned release metadata"); return
            if a.get("state")!="uploaded" or type(a.get("size")) is not int or a["size"]<=0:
                check(label,"FAIL",f"{name}: unexpected upload state or size");return
            if size is not None and a["size"]!=size:
                check(label,"FAIL",f"{name}: size mismatch");return
            if digest is not None:
                if not a.get("digest"):
                    check(label,"BLOCKED",f"{name}: digest metadata unavailable");return
                if a["digest"]!="sha256:"+digest:
                    check(label,"FAIL",f"{name}: digest metadata mismatch");return
            check(label,"PASS",f"{name}: returned asset metadata matches stated requirements")
        if kind=="routing_core":
            asset("routing-core.json","routing.manifest",pin.get("manifest_sha256"))
            for prefix in ("uk.dmcore","uk.dmcore.ways"):
                pattern=re.compile(re.escape(prefix)+r"\.(\d{3})\.gz$")
                chunks=sorted((int(m.group(1)),a) for n,a in assets.items() if (m:=pattern.fullmatch(n)))
                valid=bool(chunks) and [i for i,_ in chunks]==list(range(len(chunks)))
                valid=valid and all(a.get("state")=="uploaded" and type(a.get("size")) is int and a["size"]>0 and re.fullmatch(r"sha256:[a-f0-9]{64}",a.get("digest") or "") for _,a in chunks)
                check(prefix+".chunk_metadata","PASS" if valid else "FAIL",f"{len(chunks)} observed chunks; contiguous zero-based indices and valid asset metadata required")
            gzip_assets=[a for n,a in assets.items() if re.fullmatch(r"uk\.dmcore(?:\.ways)?\.\d{3}\.gz",n)]
            sizes=[a.get("size") for a in gzip_assets]
            size_ok=bool(sizes) and all(type(s) is int and s>0 for s in sizes)
            total=sum(sizes) if size_ok else None
            check("routing.compressed_total","PASS" if total is not None and total==pin.get("download_bytes") else "FAIL",f"observed compressed chunks total: {total}; app pin: {pin.get('download_bytes')}")
        elif kind=="overview_map":
            asset(pin.get("file"),"map.overview_digest",pin.get("sha256"))
            regions=snapshot.get("region_catalogue",{}).get("content",{}).get("regions",[])
            if not isinstance(regions,list) or not regions or any(not isinstance(r,dict) or not isinstance(r.get("id"),str) for r in regions):
                check("map.regions","BLOCKED","region definitions unavailable or malformed")
            else:
                ids=[r["id"] for r in regions]
                check("map.region_ids","PASS" if len(set(ids))==len(ids) and "uk-base" in ids else "FAIL",f"{len(ids)} catalogue region IDs")
                for region in regions:
                    id=region["id"]
                    bbox=region.get("bbox")
                    zoom=(region.get("minzoom"),region.get("maxzoom"))
                    valid=isinstance(bbox,list) and len(bbox)==4 and all(type(n) in (float,int) and -180<=n<=180 for n in bbox)
                    valid=valid and -90<=bbox[1]<bbox[3]<=90 and bbox[0]<bbox[2] and all(type(z) is int and 0<=z<=30 for z in zoom) and zoom[0]<=zoom[1]
                    check("map.region_bbox."+id,"PASS" if valid else "FAIL","declared geographic bounding box and zoom syntax only; not coverage")
                    asset(id+".pmtiles","map.region_asset."+id)
        else:
            asset("uk.dmsearch.gz","search.gzip",pin.get("gz_sha256"),pin.get("gz_bytes"))
            check("search.raw_sha256","BLOCKED","not decompressed; raw digest cannot be established from release metadata")
    check("data.bytes","BLOCKED","actual content and checksum verification not yet performed")
    check("map.road_truth","BLOCKED","metadata does not verify roads, restrictions, lanes, coverage, or tile content")
    return checks

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("snapshot",type=Path)
    args=p.parse_args()
    checks=evaluate(json.loads(args.snapshot.read_text(encoding="utf-8")))
    totals={s:sum(c["status"]==s for c in checks) for s in ("PASS","FAIL","BLOCKED")}
    print(json.dumps(dict(scope="GitHub release metadata only",totals=totals,checks=checks),indent=2))
    return 1 if totals["FAIL"] else 0

if __name__=="__main__":
    raise SystemExit(main())
