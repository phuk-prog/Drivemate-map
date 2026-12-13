#!/usr/bin/env python3
"""Original DriveMate tiled map format engineering pilot, ODbL source.
Not a production nationwide compiler: bounded XML extract only.
"""
import argparse, gzip, hashlib, json, math, sqlite3, tempfile, xml.etree.ElementTree as ET
from pathlib import Path
from build_uk_roads import Builder
FORMAT="drivemate-tiles-v1"
SCALE=1000000
CELL=50000
def key(lat,lon):
    return f"{math.floor(round(lat*SCALE)/CELL)}_{math.floor(round(lon*SCALE)/CELL)}"
def packed(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()
def digest(data):return hashlib.sha256(data).hexdigest()
LANE_VALUES={"","none","left","slight_left","sharp_left","through","right","slight_right","sharp_right","reverse","merge_to_left","merge_to_right"}
LANE_KEYS=("turn:lanes","turn:lanes:forward","turn:lanes:backward")
def lane_problem(tags):
    """Why a way's turn:lanes cannot be trusted (unknown value, or lane count disagreeing with lanes=), or ""."""
    for k in LANE_KEYS:
        v=tags.get(k)
        if v is None:continue
        lanes=v.split("|")
        for lane in lanes:
            if any(part.strip() not in LANE_VALUES for part in lane.split(";")):return "unknown value"
        count=tags.get({"turn:lanes":"lanes","turn:lanes:forward":"lanes:forward","turn:lanes:backward":"lanes:backward"}[k])
        if count is not None and count.strip().isdigit() and int(count)!=len(lanes):return "lane count"
    return ""
def bearing(a,b):
    """Initial compass bearing in degrees from (lat,lon) a to b."""
    la1,lo1,la2,lo2=map(math.radians,(a[0],a[1],b[0],b[1]))
    y=math.sin(lo2-lo1)*math.cos(la2);x=math.cos(la1)*math.sin(la2)-math.sin(la1)*math.cos(la2)*math.cos(lo2-lo1)
    return (math.degrees(math.atan2(y,x))+360)%360
# Turn angle ranges (degrees, negative = left) for each turn:lanes value.
LANE_ANGLES={"through":(-35,35),"none":(-35,35),"":(-35,35),"slight_left":(-80,-10),"left":(-160,-35),"sharp_left":(-180,-120),
             "slight_right":(10,80),"right":(35,160),"sharp_right":(120,180),"merge_to_left":(-35,35),"merge_to_right":(-35,35)}
def turn_angle(a,b):
    """Signed turn from heading a to heading b, -180..180 (negative = left)."""
    return (b-a+540)%360-180
def lane_connections(turn_lanes,incoming,exits):
    """For each lane (| separated, ; for several arrows), the exit way ids it leads to.
    incoming: heading arriving at the junction; exits: [(way_id, heading leaving)]. A lane arrow goes to the exit
    whose turn is inside that arrow's range and closest to its middle; lanes with no match get no ids."""
    out=[]
    for lane in turn_lanes.split("|"):
        ids=[]
        for arrow in lane.split(";"):
            rng=LANE_ANGLES.get(arrow.strip())
            if not rng:continue
            mid=(rng[0]+rng[1])/2;best=None
            for wid,h in exits:
                t=turn_angle(incoming,h)
                if rng[0]<=t<=rng[1] and (best is None or abs(t-mid)<best[0]):best=(abs(t-mid),wid)
            if best and best[1] not in ids:ids.append(best[1])
        out.append(ids)
    return out
def camera_direction(tags,refs,at,coords):
    """Degrees a camera faces when mapped as direction=forward/backward on the road it sits on, or None.
    forward means along the way's drawing order; the phone cannot know that order, so it is resolved here."""
    d=(tags.get("direction") or "").strip().lower()
    if d not in ("forward","backward") or len(refs)<2:return None
    a,b=(at,at+1) if at+1<len(refs) else (at-1,at)
    deg=bearing(coords[refs[a]],coords[refs[b]])
    return round((deg+(180 if d=="backward" else 0))%360)
MAX_CELL_BYTES=24_000_000                       # the phone's limit for one unpacked tile
# Building details nothing on the phone reads from a shape; addresses are already kept as search places.
SPARE_PREFIXES=("addr:","source","ref:","fhrs:","contact:")
SPARE_KEYS={"wikidata","wikipedia","note","check_date","website","phone","opening_hours"}
def slim_oversized(tiles,limit=MAX_CELL_BYTES):
    """In a tile too big for the phone only, drop spare building details. Roads are never touched."""
    for t in tiles.values():
        if len(packed(t))<=limit:continue
        for f in t["features"]:
            if "building" in f[1] and "highway" not in f[1]:
                f[1]={k:v for k,v in f[1].items() if not (k.startswith(SPARE_PREFIXES) or k in SPARE_KEYS)}
def compile_tiles(source,out,expected_sha,max_source_bytes=30_000_000):
    if not 0<max_source_bytes<=160_000_000 or Path(source).stat().st_size>max_source_bytes:raise ValueError('Bounded source exceeds limit')
    raw=Path(source).read_bytes()
    if len(raw)>max_source_bytes or digest(raw)!=expected_sha:raise ValueError("Unverified or oversized pilot source")
    root=ET.fromstring(raw)
    tags=lambda e:{t.attrib["k"]:t.attrib["v"] for t in e.findall("tag")}
    nodes={int(n.attrib["id"]):(int(n.attrib["id"]),float(n.attrib["lat"]),float(n.attrib["lon"])) for n in root.findall("node")}
    ways={int(w.attrib["id"]):tags(w) for w in root.findall("way")}
    tiles={}
    # Identity and microdegree coordinates shared by routing and rendering.
    feature_segments={}
    def tile(k):return tiles.setdefault(k,{"nodes":[],"places":[],"features":[]})
    def address(tags,lat,lon):
        street=tags.get("addr:street") or tags.get("addr:place") or ""
        number=tags.get("addr:housenumber","")
        postcode=tags.get("addr:postcode","").strip()
        label=" ".join(x for x in (number,street) if x)
        if label and postcode:label+=", "+postcode
        elif not label:label=postcode
        if label:
            entry=[label,round(lat*SCALE),round(lon*SCALE),"address" if number and street else "postcode",postcode]
            tile(key(lat,lon))["places"].append(entry)
    with tempfile.TemporaryDirectory() as td:
        b=Builder(Path(td)/"roads.sqlite")
        for n in root.findall("node"):
            i=int(n.attrib["id"]);t=tags(n);b.node(*nodes[i],t);address(t,nodes[i][1],nodes[i][2])
            if t.get("highway") in ("traffic_signals","crossing","speed_camera") or t.get("traffic_calming"):
                lat,lon=nodes[i][1:]
                tile(key(lat,lon)).setdefault("roadside_nodes",[]).append([i,round(lat*SCALE),round(lon*SCALE),t])
        road_at={};road_ways=[]
        lane_checks={"checked":0,"dropped_unknown_value":0,"dropped_lane_count":0}
        for w in root.findall("way"):
            refs=[int(n.attrib["ref"]) for n in w.findall("nd")]
            if all(i in nodes for i in refs):
                i=int(w.attrib["id"])
                # Lane tags the app would misread are dropped here, once, instead of being judged on the phone.
                if any(k in ways[i] for k in LANE_KEYS):
                    lane_checks["checked"]+=1
                    why=lane_problem(ways[i])
                    if why:
                        ways[i]={k:v for k,v in ways[i].items() if k not in LANE_KEYS}
                        lane_checks["dropped_unknown_value" if why=="unknown value" else "dropped_lane_count"]+=1
                if ways[i].get("highway"):
                    for j,r in enumerate(refs):road_at.setdefault(r,[]).append((refs,j))
                    road_ways.append((i,refs))
                b.way(i,ways[i],[nodes[r] for r in refs])
                # Geometry section: duplicate only into cells touched by vertices.
                coords=[[round(nodes[r][1]*SCALE),round(nodes[r][2]*SCALE)] for r in refs]
                if coords:
                    feature=[i,ways[i],coords,refs]
                    feature_segments[i]={ (a,b) for a,b in zip(refs,refs[1:]) }
                    feature_segments[i].update((b,a) for a,b in zip(refs,refs[1:]))
                    for k in {key(nodes[r][1],nodes[r][2]) for r in refs}:tile(k)["features"].append(feature)
                    if any(k.startswith("addr:") for k in ways[i]):
                        # Anchor on an actual mapped vertex rather than an invented entrance.
                        mid=refs[len(refs)//2];address(ways[i],nodes[mid][1],nodes[mid][2])
                    if ways[i].get("name") and ways[i].get("highway"):
                        mid=refs[len(refs)//2];lat,lon=nodes[mid][1:]
                        tile(key(lat,lon))["places"].append([ways[i]["name"],round(lat*SCALE),round(lon*SCALE),"street"])
        # Lanes at the end of a road: which exit road each lane leads to (drivemate:lane_to, "id;id|id|..."),
        # so the app recommends exactly the lanes that reach the route's next road.
        coords_ll={i:(v[1],v[2]) for i,v in nodes.items()}
        at_node={}
        for wid,refs in road_ways:
            for j,r in enumerate(refs):at_node.setdefault(r,[]).append((wid,refs,j))
        lane_links=0
        def exits_at(node,wid):
            out=[]
            for other,orefs,j in at_node.get(node,[]):
                if other==wid:continue
                ow=ways[other];oneway=ow.get("oneway") in ("yes","true","1") or ow.get("junction")=="roundabout"
                if j+1<len(orefs):out.append((other,bearing(coords_ll[orefs[j]],coords_ll[orefs[j+1]])))
                if j>0 and not oneway:out.append((other,bearing(coords_ll[orefs[j]],coords_ll[orefs[j-1]])))
            return out
        def link(wid,tl,node,incoming,key_):
            exits=exits_at(node,wid)
            if not tl or not exits:return 0
            links=lane_connections(tl,incoming,exits)
            if not any(links):return 0
            ways[wid][key_]="|".join(";".join(str(x) for x in ids) for ids in links);return 1
        for wid,refs in road_ways:
            if len(refs)<2:continue
            w=ways[wid]
            # Forward: lanes at the road's last node, arriving along its drawing order.
            fwd=w.get("turn:lanes:forward") or (w.get("turn:lanes") if w.get("oneway") in ("yes","true","1") or not w.get("turn:lanes:backward") else None)
            lane_links+=link(wid,fwd,refs[-1],bearing(coords_ll[refs[-2]],coords_ll[refs[-1]]),"drivemate:lane_to")
            # Backward: lanes at the road's first node, arriving against its drawing order.
            lane_links+=link(wid,w.get("turn:lanes:backward"),refs[0],bearing(coords_ll[refs[1]],coords_ll[refs[0]]),"drivemate:lane_to:backward")
        lane_checks["lane_connections"]=lane_links
        # Cameras mapped forward/backward get a compass direction (drivemate:direction) from their road.
        coords={i:(v[1],v[2]) for i,v in nodes.items()}
        for t_ in tiles.values():
            for row in t_.get("roadside_nodes",[]):
                tg=row[3]
                if tg.get("highway")=="speed_camera" and row[0] in road_at:
                    associations=road_at[row[0]]
                    # At junctions, drawing order belongs to several ways. Never pick the first.
                    if len(associations)==1:
                        refs,at=associations[0];deg=camera_direction(tg,refs,at,coords)
                        if deg is not None:tg["drivemate:direction"]=str(deg)
        for r in root.findall("relation"):
            t=tags(r);members=[(m.attrib["role"],m.attrib["type"][0],int(m.attrib["ref"])) for m in r.findall("member")]
            b.turn(t,members)
            if t.get("type")=="enforcement" and len(members)<=1000:
                anchors={key(nodes[ref][1],nodes[ref][2]) for role,kind,ref in members if kind=="n" and ref in nodes}
                for k in anchors:tile(k).setdefault("enforcement",[]).append([int(r.attrib["id"]),t,members])
        stats=b.finish("wells-dmtiles-pilot",expected_sha,min_edges=500)
        with sqlite3.connect(Path(td)/"roads.sqlite") as db:
            blocked={r[0] for r in db.execute("SELECT id FROM blocked")}
            badways={r[0] for r in db.execute("SELECT id FROM blocked_ways")}
            records={}
            for i,lat,lon in db.execute("SELECT id,lat,lon FROM nodes"):
                if i in blocked:continue
                record=[i,round(lat*SCALE),round(lon*SCALE),[],[]]
                records[i]=record;tile(key(lat,lon))["nodes"].append(record)
            for eid,src,dst,way,metres,seconds,name,flags in db.execute("SELECT id,src,dst,way,metres,seconds,name,flags FROM edges"):
                if src not in records or dst not in records or way in badways:continue
                if (src,dst) not in feature_segments.get(way,set()):raise ValueError('Graph edge absent from original render way')
                n=records[dst]
                if records[src][1:3]!=[round(nodes[src][1]*SCALE),round(nodes[src][2]*SCALE)] or n[1:3]!=[round(nodes[dst][1]*SCALE),round(nodes[dst][2]*SCALE)]:raise ValueError('Graph/render coordinate mismatch')
                records[src][3].append([eid,dst,key(n[1]/SCALE,n[2]/SCALE),way,round(metres*1000),round(seconds*1000)])
            global_rules={}
            for via,frm,to,policy in db.execute("SELECT via,from_way,to_way,policy FROM restrictions"):
                if via==0:global_rules.setdefault(str(frm),[]).append([to,policy])
                elif via in records:records[via][4].append([frm,to,policy])
            for name,lat,lon,kind in db.execute("SELECT name,lat,lon,kind FROM places"):
                tile(key(lat,lon))["places"].append([name,round(lat*SCALE),round(lon*SCALE),kind])
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    catalog={}
    # Before anything is written: a building shared with a neighbouring tile must be identical in both.
    slim_oversized(tiles)
    for k,t in sorted(tiles.items()):
        blob=gzip.compress(packed(t),compresslevel=9,mtime=0)
        if len(blob)>8_000_000 or len(packed(t))>MAX_CELL_BYTES:raise ValueError("Cell exceeds Android reader bounds "+k)
        name=k+".dmt.gz";(out/name).write_bytes(blob)
        crossing={}
        for n in t["nodes"]:
            for e in n[3]:
                if e[2]!=k:crossing[e[2]]=min(crossing.get(e[2],e[5]),e[5])
        catalog[k]={"name":name,"bytes":len(blob),"sha256":digest(blob),"nodes":len(t["nodes"]),"edges":sum(len(n[3]) for n in t["nodes"]),"crossing_ms":crossing}
    manifest={"format":FORMAT,"scope":"pilot","geometry_contract":"way-node-segments-v1","source_sha256":expected_sha,"license":"ODbL-1.0","attribution":"© OpenStreetMap contributors","cell_microdegrees":CELL,"global_rules":global_rules,"tiles":catalog,"road_validated":False,"stats":stats}
    data=packed(manifest);(out/"manifest.json").write_bytes(data)
    print(json.dumps({"manifest_sha256":digest(data),"tiles":len(catalog),"compressed_tile_bytes":sum(x["bytes"] for x in catalog.values()),"source_bytes":len(raw),"stats":stats,"lane_checks":lane_checks}))
    return manifest
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--source",required=True);p.add_argument("--sha256",required=True);p.add_argument("--out",required=True);a=p.parse_args();compile_tiles(a.source,a.out,a.sha256)
