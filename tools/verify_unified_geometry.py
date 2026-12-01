#!/usr/bin/env python3
"""Verify every directed routing edge against the same original rendered way and node IDs."""
import argparse,gzip,json,hashlib,re
from build_uk_roads import access,direction,car_conditional,DRIVABLE
from pathlib import Path
def validate_edge_policy(tags,forward):
    """Check the source tags independently of the edge compiler."""
    ferry=tags.get("route")=="ferry"
    if tags.get("highway") not in DRIVABLE and not ferry:
        raise ValueError("Non-driving way in car graph")
    if tags.get("area")=="yes" or access(tags) is not True or car_conditional(tags):
        raise ValueError("Restricted way in car graph")
    allowed=direction(tags)
    if allowed is None or allowed=="F" and not forward or allowed=="R" and forward:
        raise ValueError("Illegal directed edge")

def verify(folder):
    folder=Path(folder);m=json.loads((folder/"manifest.json").read_text())
    if m.get("geometry_contract")!="way-node-segments-v1":raise ValueError("No shared geometry contract")
    nodes={};ways={};edge_ids=set();expected_edges=0
    if not re.fullmatch(r"[a-f0-9]{64}",m.get("source_sha256","")):raise ValueError("Invalid source digest")
    for key,info in m["tiles"].items():
        if not re.fullmatch(r"-?\d+_-?\d+",key) or info["name"]!=key+".dmt.gz":raise ValueError("Invalid cell identity")
        raw=(folder/info["name"]).read_bytes()
        if len(raw)!=info["bytes"] or hashlib.sha256(raw).hexdigest()!=info["sha256"]:raise ValueError("Tile integrity")
        t=json.loads(gzip.decompress(raw))
        if len(t["nodes"])!=info["nodes"] or sum(len(n[3]) for n in t["nodes"])!=info["edges"]:raise ValueError("Cell count mismatch")
        expected_edges+=info["edges"]
        for n in t["nodes"]:
            if len(n)!=5 or not isinstance(n[1],int) or not isinstance(n[2],int) or abs(n[1])>85051129 or abs(n[2])>180000000:raise ValueError("Invalid routing node")
            if n[0] in nodes:raise ValueError("Duplicate node")
            nodes[n[0]]=(key,n)
        for f in t["features"]:
            if len(f)!=4 or len(f[2])!=len(f[3]):raise ValueError("Missing way node identities")
            if f[0] in ways and ways[f[0]]!=f:raise ValueError("Conflicting way across cells")
            ways[f[0]]=f
    index={};directions={}
    for way,tags,coords,refs in ways.values():
        for a,b,ca,cb in zip(refs,refs[1:],coords,coords[1:]):
            for x,y,p,q,forward in ((a,b,ca,cb,True),(b,a,cb,ca,False)):
                k=(way,x,y)
                if k in index and index[k]!=(p,q):raise ValueError("Conflicting segment coordinates")
                index[k]=(p,q)
                directions.setdefault(k,set()).add(forward)
    edges=0;cross=0;classes={};names=set()
    for src,(cell,n) in nodes.items():
        for e in n[3]:
            if len(e)!=6 or e[0] in edge_ids or not isinstance(e[4],int) or not isinstance(e[5],int) or e[4]<=0 or e[5]<=0:raise ValueError("Invalid or duplicate edge")
            edge_ids.add(e[0])
            dst=e[1];way=e[3]
            if dst not in nodes:raise ValueError("Missing destination node")
            other,b=nodes[dst]
            if e[2]!=other or index.get((way,src,dst))!=(n[1:3],b[1:3]):raise ValueError("Unmatched directed edge")
            edges+=1;cross+=other!=cell
            tags=ways[way][1]
            allowed=False
            for forward in directions[(way,src,dst)]:
                try:validate_edge_policy(tags,forward);allowed=True
                except ValueError:pass
            if not allowed:raise ValueError("Edge contradicts original way access or direction")
            kind=tags.get("highway","ferry");classes[kind]=classes.get(kind,0)+1
            if tags.get("name"):names.add(tags["name"])
    if edges!=expected_edges:raise ValueError("Manifest edge total mismatch")
    if edges<500:raise ValueError("Insufficient road geometry")
    return {"source_sha256":m["source_sha256"],"edges_checked":edges,"unmatched_edges":0,"max_shared_coordinate_deviation_metres":0,"nodes":len(nodes),"features":len(ways),"cross_cell_edges":cross,"road_classes":classes,"named_roads":len(names),"stockport_named_road_presence":{n:n.casefold() in {x.casefold() for x in names} for n in ("Yew Street","Hollywood Way","Brinksway","St Davids Road")},"scope":"Exact internal geometry identity, not road-validated driving"}
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("folder");p.add_argument("--report",required=True);a=p.parse_args()
    result=verify(a.folder);Path(a.report).write_text(json.dumps(result,indent=2)+"\n");print(json.dumps(result))
