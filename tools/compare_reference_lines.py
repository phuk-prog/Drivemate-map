"""Measure matching independently identified line geometry in metres, not road legal validity.
Input GeoJSON FeatureCollections with unique string feature IDs, WGS84 LineStrings.
The caller must establish feature correspondence and source licensing independently.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

def load(path):
    raw = Path(path).read_bytes()
    obj = json.loads(raw)
    if obj.get("type") != "FeatureCollection":
        raise ValueError("Expected FeatureCollection")
    result = {}
    for f in obj["features"]:
        key = f.get("id")
        if not isinstance(key,str) or not key or key in result:
            raise ValueError("Missing or duplicate matched feature ID")
        g = f["geometry"]
        if g["type"] != "LineString" or len(g["coordinates"]) < 2:
            raise ValueError("Expected LineString")
        points = []
        for x,y in g["coordinates"]:
            if not (math.isfinite(x) and math.isfinite(y) and -9 <= x <= 3 and 49 <= y <= 61):
                raise ValueError("Expected UK WGS84 coordinates")
            points.append((x,y))
        result[key] = points
    if not result:
        raise ValueError("No reference features")
    return result,hashlib.sha256(raw).hexdigest()

def project(points, origin):
    lon,lat = origin
    scale = math.pi*6371008.8/180
    return [((x-lon)*scale*math.cos(math.radians(lat)),(y-lat)*scale) for x,y in points]

def samples(points, interval=2):
    yield points[0]
    for a,b in zip(points,points[1:]):
        d=math.dist(a,b)
        n=max(1,math.ceil(d/interval))
        if n>10000:
            raise ValueError("Segment too long for bounded local benchmark")
        for j in range(1,n+1):
            yield (a[0]+(b[0]-a[0])*j/n,a[1]+(b[1]-a[1])*j/n)

def distance(p,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    norm=dx*dx+dy*dy
    t=max(0,min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/norm)) if norm else 0
    return math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)

def directed(a,b):
    return [min(distance(p,u,v) for u,v in zip(b,b[1:])) for p in samples(a)]

def stats(values):
    v=sorted(values)
    return {"meanMetres":sum(v)/len(v),"p95Metres":v[math.ceil(.95*len(v))-1],"maxMetres":v[-1],"samples":len(v)}

def compare(reference,candidate):
    rows=[]
    for key in sorted(reference.keys() & candidate.keys()):
        a,b=reference[key],candidate[key]
        origin=a[0]
        if any(abs(x-origin[0])>.1 or abs(y-origin[1])>.1 for x,y in a+b):
            raise ValueError("Feature exceeds local projection scope")
        a,b=project(a,origin),project(b,origin)
        rows.append({"id":key,"referenceToCandidate":stats(directed(a,b)),
                     "candidateToReference":stats(directed(b,a))})
    return {"matched":len(rows),"missing":sorted(reference.keys()-candidate.keys()),
            "unmatchedCandidate":sorted(candidate.keys()-reference.keys()),"features":rows,
            "scope":"Approximate local planar distances, sampled every <=2m; matching IDs supplied by caller, not survey proof"}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--reference",required=True);p.add_argument("--candidate",required=True)
    p.add_argument("--reference-source",required=True);p.add_argument("--candidate-source",required=True)
    p.add_argument("--out",required=True);a=p.parse_args()
    if a.reference_source.strip()==a.candidate_source.strip():
        raise ValueError("Independent source identity required")
    r,rhash=load(a.reference);c,chash=load(a.candidate)
    if rhash==chash:
        raise ValueError("Identical inputs are not independent accuracy evidence")
    report=compare(r,c)
    report.update(referenceSource=a.reference_source,candidateSource=a.candidate_source,referenceSha256=rhash,candidateSha256=chash)
    Path(a.out).write_text(json.dumps(report,indent=2)+"\n")
    if not report["matched"]:
        raise SystemExit("No matched features; accuracy not measurable")
if __name__=="__main__":
    main()
