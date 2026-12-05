#!/usr/bin/env python3
"""Engineering acceptance against actual UK tiled routing archive, offline only.
Records failures and resource bounds; no road safety claim or publication."""
import argparse,gzip,heapq,json,math,time,resource
from collections import OrderedDict
from pathlib import Path
from verify_uk_graph import sha_file,metres,OfflineRoads,SEARCH_WEIGHT
from compile_dmtiles import key,digest
from binary_routing_tile import decode
SAMPLES=[
 ("Sheffield to Leeds",(53.381,-1.470),(53.800,-1.549)),
 ("Sheffield to London",(53.381,-1.470),(51.507,-0.128)),
 ("Manchester to Edinburgh",(53.480,-2.242),(55.953,-3.189)),
 ("Bristol to Cardiff",(51.454,-2.588),(51.481,-3.179)),
 ("Belfast to Londonderry",(54.597,-5.930),(54.997,-7.309)),
]
# About 30 miles away from Sheffield; actual off-route distance measured.
DIVERSION=(53.96,-1.08)
START_CANDIDATES=64
END_CANDIDATES=32
HEURISTIC_KMH=160
SNAP_SECONDS_PER_METRE=1.0
class MissingCoverage(Exception):pass
class Archive:
    def __init__(self,manifest,archive):
        self.doc=json.loads(Path(manifest).read_text());self.tiles=self.doc["tiles"]
        self.file=Path(archive).open("rb");self.path=Path(archive)
        if self.doc["archive"]["bytes"]!=self.path.stat().st_size or self.doc["archive"]["sha256"]!=sha_file(self.path):raise ValueError("Archive integrity failure")
        self.cache=OrderedDict();self.allowed=None;self.touched=set();self.read_bytes=0;self.cache_nodes=0
    def load(self,k):
        if self.allowed is not None and k not in self.allowed:raise MissingCoverage(k)
        if k in self.cache:self.cache.move_to_end(k);return self.cache[k]
        m=self.tiles[k];self.file.seek(m["offset"]);raw=self.file.read(m["bytes"])
        if len(raw)!=m["bytes"] or digest(raw)!=m["sha256"]:raise ValueError("Corrupt tile "+k)
        self.touched.add(k);self.read_bytes+=len(raw)
        n={n[0]:n for n in decode(gzip.decompress(raw),self.doc.get("tile_encoding","json"))["nodes"]}
        self.cache[k]=n;self.cache_nodes+=len(n)
        while len(self.cache)>1 and (len(self.cache)>128 or self.cache_nodes>1200000):
            _,old=self.cache.popitem(last=False);self.cache_nodes-=len(old)
        return n
    def clear(self):
        self.cache.clear();self.cache_nodes=0
    def near(self,p,origin):
        candidates=self.near_candidates(p,origin,1)
        return candidates[0] if candidates else None
    def near_candidates(self,p,origin,limit):
        lat,lon=map(int,key(*p).split("_"));found=[]
        if key(*p) not in self.tiles or self.allowed is not None and key(*p) not in self.allowed:return []
        nearby={}
        for y in range(lat-1,lat+2):
            for x in range(lon-1,lon+2):
                k=f"{y}_{x}"
                if k not in self.tiles or self.allowed is not None and k not in self.allowed:continue
                nearby[k]=self.load(k)
        incoming=set()
        if not origin:
            for nodes in nearby.values():
                for n in nodes.values():
                    for e in n[3]:
                        if e[2] in nearby:incoming.add(e[1])
        for k,nodes in nearby.items():
            for n in nodes.values():
                if origin and not any(self.allowed is None or e[2] in self.allowed for e in n[3]):continue
                if not origin and n[0] not in incoming:continue
                d=metres(p,(n[1]/1e6,n[2]/1e6))
                if d<350:found.append((d,n[0],k,n))
        found.sort(key=lambda item:(item[0],item[1]))
        return [(k,n) for _,_,k,n in found[:limit]]
    def route(self,start,finish,max_expansions,max_seconds):
        began=time.monotonic();self.touched=set();self.read_bytes=0
        starts=self.near_candidates(start,True,START_CANDIDATES)
        ends=self.near_candidates(finish,False,END_CANDIDATES)
        if not starts or not ends:return {"ok":False,"reason":"No nearby eligible directed road node","expanded":0}
        goals={n[0]:(k,n,metres(finish,(n[1]/1e6,n[2]/1e6))) for k,n in ends}
        lower=directed_lower_bounds(self.tiles,{k for k,n in ends},self.allowed)
        q=[];best={};expanded=0;seq=0;state_bound=False
        # Queue states retain immutable parent links. Reopening an edge cannot mutate
        # an already discovered path or alter the reported legal travel cost.
        # A shared frontier bounds total search work, including disconnected starts.
        def priority(cost,cell,point):
            # The existing SQLite verifier uses weighted A*: bounded approximate
            # routing, not a proof of minimum travel time. Snap cost is search-only.
            h=max(max(0,metres(point,finish)-350)*3.6/HEURISTIC_KMH,
                  (lower or {}).get(cell,0)/1000)
            return cost+SEARCH_WEIGHT*h
        for i,(k,n) in enumerate(starts):
            if lower is not None and k not in lower:continue
            point=(n[1]/1e6,n[2]/1e6)
            snap=metres(start,point)*SNAP_SECONDS_PER_METRE
            eid=-(i+1)
            state=(eid,k,n[0],0,0,0.0,0.0,point,i,None)
            best[eid]=snap
            heapq.heappush(q,(priority(snap,k,point),snap,seq,eid,state));seq+=1
        global_rules=self.doc["global_rules"]
        while q and expanded<max_expansions and time.monotonic()-began<max_seconds:
            _,g,_,eid,state=heapq.heappop(q)
            if eid is None:
                # A terminal queue item includes the destination snap cost and
                # has no artificial edge in the returned road path.
                edge,k,nid,prev,way,dist,seconds,point,root,parent=state
                ak,an=starts[root];bk,bn,end_snap=goals[nid]
                path=[];cur=state
                while cur is not None:
                    path.append((cur[1],*cur[7]));cur=cur[9]
                path.reverse()
                return {"ok":True,"distance_km":round(dist/1000,3),"seconds":round(seconds,2),
                        "expanded":expanded,"elapsed_seconds":round(time.monotonic()-began,2),"path":path,
                        "cells_read":len(self.touched),"read_bytes":self.read_bytes,
                        "rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                        "origin_node":an[0],"origin_cell":ak,
                        "origin_snap_metres":round(metres(start,(an[1]/1e6,an[2]/1e6)),2),
                        "origin_outgoing_edges":len(an[3]),"target_node":bn[0],"target_cell":bk,
                        "target_snap_metres":round(end_snap,2),"start_candidates":len(starts),"end_candidates":len(ends)}
            if g>best.get(eid,math.inf)+1e-7:continue
            edge,k,nid,prev,way,dist,seconds,point,root,parent=state
            if edge>0 and nid in goals and nid!=starts[root][1][0]:
                finish_cost=g+goals[nid][2]*SNAP_SECONDS_PER_METRE
                # Use a numeric tie breaker before the terminal marker.
                heapq.heappush(q,(finish_cost,finish_cost,seq,None,state));seq+=1
            expanded+=1
            n=self.load(k)[nid]
            rules=global_rules.get(str(way),[])+[[r[1],r[2]] for r in n[4] if r[0]==way]
            for next_edge,to,dest,newway,mm,ms in n[3]:
                if self.allowed is not None and dest not in self.allowed:continue
                if lower is not None and dest not in lower:continue
                if edge>0 and not OfflineRoads.turn_allowed(prev,to,newway,rules):continue
                if next_edge<=0 or mm<=0 or ms<=0:raise ValueError("Invalid directed edge")
                cost=g+ms/1000
                if cost+1e-7>=best.get(next_edge,math.inf):continue
                t=self.load(dest).get(to)
                if t is None:raise ValueError("Broken edge")
                pos=(t[1]/1e6,t[2]/1e6)
                best[next_edge]=cost
                child=(next_edge,dest,to,nid,newway,dist+mm/1000,seconds+ms/1000,pos,root,state)
                heapq.heappush(q,(priority(cost,dest,pos),cost,seq,next_edge,child));seq+=1
            if len(best)>max_expansions*3 or len(q)>max_expansions*3:
                state_bound=True;break
        reason=("Search state bound" if state_bound else "Expansion bound" if expanded>=max_expansions
                else "Time bound" if time.monotonic()-began>=max_seconds else "Directed road search exhausted")
        return {"ok":False,"reason":reason,"expanded":expanded,"elapsed_seconds":round(time.monotonic()-began,2),
                "cells_read":len(self.touched),"read_bytes":self.read_bytes,
                "start_candidates":len(starts),"end_candidates":len(ends)}
def directed_lower_bounds(tiles,target,allowed=None):
    """Reverse reachability and admissible costs; only prune with complete crossing metadata."""
    if not all("crossing_ms" in t for t in tiles.values()):
        return None
    active=set(tiles) if allowed is None else set(tiles).intersection(allowed)
    reverse={}
    for k in active:
        for dest,ms in tiles[k]["crossing_ms"].items():
            if dest not in tiles or ms<=0:raise ValueError("Invalid crossing metadata")
            if dest in active:reverse.setdefault(dest,[]).append((k,ms))
    targets={target} if isinstance(target,str) else set(target)
    targets=targets.intersection(active)
    lower={k:0 for k in targets};coarse=[(0,k) for k in sorted(targets)]
    heapq.heapify(coarse)
    while coarse:
        cost,k=heapq.heappop(coarse)
        if cost!=lower[k]:continue
        for src,ms in reverse.get(k,[]):
            v=cost+ms
            if v<lower.get(src,math.inf):lower[src]=v;heapq.heappush(coarse,(v,src))
    return lower

def coverage(tiles,path,radius,budget):
    must={p[0] for p in path};used=sum(tiles[k]["bytes"] for k in must)
    if used>budget:raise ValueError("Mandatory route exceeds cache budget")
    # sample path roughly every 1 km; add conservative tile and sample margin.
    anchors=[];last=None
    for _,lat,lon in path:
        if last is None or metres(last,(lat,lon))>=1000:
            last=(lat,lon);anchors.append(last)
    anchors.append(path[-1][1:]);rank=[]
    for k,m in tiles.items():
        if k in must:continue
        y,x=map(int,k.split("_"));p=((y+.5)*.05,(x+.5)*.05)
        d=min(metres(p,a) for a in anchors)
        if d<=radius+6000:rank.append((d,k))
    all_fit=True
    for _,k in sorted(rank):
        size=tiles[k]["bytes"]
        if used+size>budget:all_fit=False;continue
        must.add(k);used+=size
    return must,used,all_fit
def main():
    p=argparse.ArgumentParser();p.add_argument("--manifest",required=True);p.add_argument("--archive",required=True);p.add_argument("--report",required=True);p.add_argument("--expansions",type=int,default=350000);p.add_argument("--seconds",type=int,default=90);a=p.parse_args()
    ar=Archive(a.manifest,a.archive);results=[];diversion=None
    for name,start,end in SAMPLES:
        ar.allowed=None;ar.clear();r=ar.route(start,end,a.expansions,a.seconds)
        path=r.pop("path",None)
        if name=="Sheffield to London" and path:
            selected,used,complete=coverage(ar.tiles,path,48300,500_000_000)
            # actual minimum distance from deviation to original sampled vertices.
            offset=min(metres(DIVERSION,(lat,lon)) for _,lat,lon in path)
            ar.allowed=selected;ar.clear()
            diversion=ar.route(DIVERSION,end,a.expansions,a.seconds);diversion.pop("path",None)
            diversion.update({"distance_from_original_vertex_km":round(offset/1000,2),"cached_cells":len(selected),"cache_bytes":used,"requested_radius_fits_catalog_budget":complete,"no_network":True})
        r["name"]=name;results.append(r);print(json.dumps(r),flush=True)
    ar.file.close();passed=all(r["ok"] for r in results) and bool(diversion and diversion["ok"] and diversion["distance_from_original_vertex_km"]>=48.3)
    report={"road_validated":False,"platform":"Python engineering search, not Android","heuristic_kmh":HEURISTIC_KMH,"search_weight":SEARCH_WEIGHT,"start_candidates":START_CANDIDATES,"end_candidates":END_CANDIDATES,"source_sha256":ar.doc["source_sha256"],"samples":results,"diversion":diversion,"passed":passed}
    Path(a.report).write_text(json.dumps(report,indent=2)+"\n");print(json.dumps({"passed":passed,"diversion":diversion}));return 0 if passed else 2
if __name__=="__main__":raise SystemExit(main())
