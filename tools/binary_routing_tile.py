"""DMB1 routing-only tiles: deterministic big-endian numeric graph, JSON named places.
No road-feature data is omitted silently. All bytes remain covered by existing tile digests."""
import io
import json
import struct

MAGIC=b"DMB1"
MAX_RAW=24_000_000

def encode(tile):
    if tile.get("features") or set(tile)-{"nodes","places","features"}:
        raise ValueError("DMB1 only supports routing and places")
    nodes=tile["nodes"]
    if len(nodes)>80000:raise ValueError("Node budget")
    out=io.BytesIO()
    out.write(MAGIC+struct.pack(">I",len(nodes)))
    for nid,lat,lon,edges,rules in nodes:
        out.write(struct.pack(">qiiII",nid,lat,lon,len(edges),len(rules)))
        for eid,dst,cell,way,mm,ms in edges:
            y,x=map(int,cell.split("_"))
            if mm<=0 or ms<=0:raise ValueError("Nonpositive edge")
            out.write(struct.pack(">qqiiqqq",eid,dst,y,x,way,mm,ms))
        for rule in rules:out.write(struct.pack(">qqq",*rule))
        if out.tell()>MAX_RAW:raise ValueError("Tile budget")
    tail=json.dumps(tile["places"],ensure_ascii=False,separators=(",",":")).encode("utf-8")
    out.write(struct.pack(">I",len(tail)));out.write(tail)
    data=out.getvalue()
    if len(data)>MAX_RAW:raise ValueError("Tile budget")
    return data

def decode(raw,encoding="json"):
    if encoding=="json":return json.loads(raw)
    if encoding!="dmb1" or len(raw)>MAX_RAW or raw[:4]!=MAGIC:raise ValueError("Invalid binary tile")
    at=4
    def take(fmt):
        nonlocal at
        size=struct.calcsize(fmt)
        if at+size>len(raw):raise ValueError("Truncated tile")
        value=struct.unpack_from(fmt,raw,at);at+=size
        return value
    n,=take(">I")
    if n>80000 or n*24>len(raw)-at:raise ValueError("Node budget")
    nodes=[]
    for _ in range(n):
        nid,lat,lon,ec,rc=take(">qiiII")
        if not -90000000<=lat<=90000000 or not -180000000<=lon<=180000000 or ec*48+rc*24>len(raw)-at:raise ValueError("Invalid node")
        edges=[]
        for _ in range(ec):
            eid,dst,y,x,way,mm,ms=take(">qqiiqqq")
            if not -1800<=y<=1800 or not -3600<=x<=3600 or mm<=0 or ms<=0:raise ValueError("Invalid edge")
            edges.append([eid,dst,f"{y}_{x}",way,mm,ms])
        rules=[list(take(">qqq")) for _ in range(rc)]
        nodes.append([nid,lat,lon,edges,rules])
    size,=take(">I")
    if size!=len(raw)-at:raise ValueError("Invalid places length")
    places=json.loads(raw[at:])
    if not isinstance(places,list):raise ValueError("Invalid places")
    return {"nodes":nodes,"places":places,"features":[]}
