"""Independent actual release bytes verifier, distinct from published metadata."""
import argparse
import gzip
import hashlib
import http.client
import json
import re
import struct
import tempfile
import urllib.request
import urllib.error
import zlib
from pathlib import Path

BLOCK = 1 << 20
ALLOWED = {"phuk-prog/Drivemate-map", "phuk-prog/drivemate-app"}
MAX_INFLATE = 2 << 30  # safety envelope per routing chunk, BLOCKED if exceeded
class IntegrityFailure(ValueError): pass
class EvidenceBlocked(RuntimeError): pass

def tasks(snapshot):
    found = {}
    pins = snapshot["app_data_pins"]
    for p in snapshot["release_probes"]:
        kind = p["kind"]
        pin = pins[kind]
        if p["repo"] not in ALLOWED or p["repo"] != pin["repo"] or p["tag"] != pin["release"] or not p["found"]:
            raise EvidenceBlocked(f"missing/unapproved observation {kind}")
        if not re.fullmatch(r"[A-Za-z0-9._-]+",p["tag"]):
            raise EvidenceBlocked("unapproved tag")
        for a in p["assets"]:
            name = a["name"]
            key = kind + "/" + name
            if not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name in (".","..") or key in found:
                raise IntegrityFailure(f"unsafe or duplicate asset identity: {key}")
            if type(a["size"]) is not int or a["size"] <= 0 or a["state"] != "uploaded" or not re.fullmatch(r"sha256:[a-f0-9]{64}",a.get("digest") or ""):
                raise EvidenceBlocked(f"no valid observed size/digest: {key}")
            found[key] = dict(a, kind=kind, tag=p["tag"], repo=p["repo"], key=key)
    if not found: raise EvidenceBlocked("no release assets")
    # Independent app pins must agree for the corresponding known artifacts.
    for key,digest,size in [
        ("routing_core/routing-core.json",pins["routing_core"]["manifest_sha256"],None),
        ("overview_map/"+pins["overview_map"]["file"],pins["overview_map"]["sha256"],None),
        ("search/uk.dmsearch.gz",pins["search"]["gz_sha256"],pins["search"]["gz_bytes"])]:
        if key not in found: raise EvidenceBlocked(f"missing pinned asset {key}")
        if found[key]["digest"] != "sha256:"+digest or (size is not None and found[key]["size"]!=size):
            raise IntegrityFailure(f"published metadata does not match app pin: {key}")
    return list(found.values())

def partition(items,n):
    if not 1<=n<=20: raise ValueError("shard count must be 1..20")
    groups=[[] for _ in range(n)]; loads=[0]*n
    for a in sorted(items,key=lambda a:(-a["size"],a["key"])):
        i=min(range(n),key=lambda i:(loads[i],i))
        groups[i].append(a); loads[i]+=a["size"]
    return groups

def stream_hash(reader, limit, writer=None):
    count=0; h=hashlib.sha256()
    while True:
        b=reader.read(BLOCK)
        if not b: break
        count+=len(b)
        if count>limit: raise IntegrityFailure(f"size exceeds limit {limit}; at least {count} bytes")
        h.update(b)
        if writer is not None: writer.write(b)
    return count,h.hexdigest()

def pmtiles_header(path,size):
    with path.open("rb") as f: h=f.read(127)
    if len(h)!=127 or h[:7]!=b"PMTiles" or h[7]!=3:
        raise IntegrityFailure("not a complete PMTiles v3 header")
    sections=struct.unpack_from("<8Q",h,8)
    ranges=[]
    for i,(offset,length) in enumerate(zip(sections[::2],sections[1::2])):
        if length and (offset<127 or offset+length>size):
            raise IntegrityFailure(f"PMTiles header section {i} exceeds file bounds")
        if length: ranges.append((offset,offset+length,i))
    ranges.sort()
    if any(a[1]>b[0] for a,b in zip(ranges,ranges[1:])):
        raise IntegrityFailure("PMTiles nonempty sections overlap")
    if sections[1]==0 or sections[1]>16257 or sections[0]+sections[1]>16384:
        raise IntegrityFailure("root directory absent or outside first 16 KiB")
    return {"version":3,"sections":list(sections),"scope":"header and section bounds only; directories/tiles unparsed"}

def inspect(path,a,pins):
    result={}
    if a["name"].endswith(".pmtiles"):
        result["header"]=pmtiles_header(path,a["size"])
    elif a["name"].endswith(".gz"):
        raw_search=a["kind"]=="search" and a["name"]=="uk.dmsearch.gz"
        limit=pins["search"]["raw_bytes"] if raw_search else MAX_INFLATE
        try:
            with gzip.open(path,"rb") as f: size,digest=stream_hash(f,limit)
        except IntegrityFailure as e:
            if raw_search: raise
            raise EvidenceBlocked("inflated routing chunk reached bounded inspection envelope") from e
        except (gzip.BadGzipFile,EOFError, OSError, zlib.error) as e:
            raise IntegrityFailure(f"gzip validation failed: {e}") from e
        result["inflated_bytes"]=size
        result["inflated_sha256"]=digest
        if raw_search and (size!=pins["search"]["raw_bytes"] or digest!=pins["search"]["raw_sha256"]):
            raise IntegrityFailure("decompressed search size/digest differs from app pin")
    elif a["name"].endswith(".json"):
        if a["size"]>16*BLOCK:
            raise EvidenceBlocked("JSON exceeds bounded parser envelope")
        try: json.loads(path.read_bytes())
        except (UnicodeError,json.JSONDecodeError) as e: raise IntegrityFailure("invalid release JSON") from e
        result["json"]="parsed; schema not verified"
    return result

def verify(a,pins,opener=urllib.request.urlopen):
    url=f"https://github.com/{a['repo']}/releases/download/{a['tag']}/{a['name']}"
    row={"case_id":"DM-03.02-"+a["key"],"asset":a["key"],"url":url,
         "expected_bytes":a["size"],"expected_sha256":a["digest"][7:]}
    try:
        # Only newly downloaded scratch data is disposed after inspection.
        with tempfile.TemporaryDirectory(prefix="dm-byte-audit-") as d:
            p=Path(d)/"asset"
            request=urllib.request.Request(url,headers={"Accept-Encoding":"identity","User-Agent":"DriveMate-cleanroom-audit"})
            with opener(request,timeout=60) as r,p.open("wb") as f:
                size,digest=stream_hash(r,a["size"],f)
            row.update(actual_bytes=size,actual_sha256=digest)
            if size!=a["size"] or digest!=a["digest"][7:]:
                raise IntegrityFailure("download size or SHA-256 differs from frozen expected metadata")
            row.update(inspect(p,a,pins))
            row.update(status="PASS",detail="actual bytes match pinned metadata; applicable limited structure checks passed")
    except IntegrityFailure as e: row.update(status="FAIL",detail=str(e))
    except (EvidenceBlocked,urllib.error.URLError,TimeoutError,OSError,http.client.HTTPException) as e: row.update(status="BLOCKED",detail=str(e))
    return row

def main():
    p=argparse.ArgumentParser()
    p.add_argument("snapshot",type=Path)
    p.add_argument("--shards",type=int,default=6)
    p.add_argument("--shard",type=int)
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    snapshot=json.loads(a.snapshot.read_text())
    groups=partition(tasks(snapshot),a.shards)
    if a.shard is None:
        print(json.dumps([{"shard":i,"bytes":sum(x["size"] for x in g),"assets":[x["key"] for x in g]} for i,g in enumerate(groups)],indent=2)); return 0
    if not 0<=a.shard<a.shards or a.output is None: p.error("valid --shard and --output required")
    rows=[]
    for item in groups[a.shard]:
        row=verify(item,snapshot["app_data_pins"])
        rows.append(row)
        print(row["case_id"],row["status"],row["detail"],flush=True)
        # Write incrementally so failure/cancellation never looks like full completion.
        a.output.parent.mkdir(parents=True,exist_ok=True)
        a.output.write_text(json.dumps({"shard":a.shard,"shards":a.shards,"planned":len(groups[a.shard]),"complete":len(rows)==len(groups[a.shard]),"results":rows},indent=2)+"\n")
    if not rows: return 2
    return 1 if any(r["status"]!="PASS" for r in rows) else 0
if __name__=="__main__": raise SystemExit(main())
