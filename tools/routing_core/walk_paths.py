#!/usr/bin/env python3
"""walk_paths.py UK.osm.pbf ROADS.osm.pbf MAP_REPO OUT.dmwalk

The ways to go on foot that the routing file has not got: footpaths, steps, pedestrian streets, crossings, and roads shut
to cars that are open on foot. With the roads of the routing file itself they are the app's walking map, from a car park to
the door and back to the car. UK.osm.pbf may be the part of the map with these ways only (see routing.sh).

A way with no right to walk on it (foot=no, private, only at times) is left out. So are roads that nobody should walk along:
the file lists those of the routing file where walking is forbidden, and main roads with fast traffic and no pavement.

File (little endian): "DMWALK01", then int32: days since 1970, cells, roads not to walk on, size of a cell (in 1e-5 degrees),
points. Then cell keys (int64, y << 32 | x, both from -90 and -180 degrees), first byte of each cell (int32, cells + 1),
road ids (int64), and for each cell its pieces: varint (points - 2) << 2 | kind, then for each point zigzag varints of
latitude and longitude in 1e-5 degrees as differences from the point before. The first point of a piece counts from the
first point of the piece before it, that of the first piece from the corner of the cell. kind: 0 path beside or away from a
road, 1 steps, 2 rough path or track, 3 pedestrian street. Pieces that end at the same place are joined, and so are roads.
Map data (c) OpenStreetMap contributors, ODbL 1.0.
"""
import datetime
import struct
import sys
from array import array
from pathlib import Path

CELL = 1000
ON_FOOT = {"footway": 0, "path": 2, "pedestrian": 3, "steps": 1, "cycleway": 0, "bridleway": 2, "track": 2, "living_street": 3}
YES = {"yes", "designated", "permissive", "destination", "official"}
NO = {"no", "private", "customers", "permit", "agricultural", "forestry", "military", "delivery", "emergency", "use_sidepath", "residents", "discouraged"}
FAST = {"trunk", "trunk_link", "primary", "primary_link"}


def may_walk(tags):
    """Whether anybody may walk along this way at any time."""
    if any(k in tags for k in ("foot:conditional", "access:conditional")) or tags.get("indoor") == "yes" or tags.get("area") == "yes":
        return False
    foot = tags.get("foot")
    if foot is not None:
        return foot in YES
    if tags.get("access") in NO or tags.get("vehicle") is None and tags.get("access") not in YES | {None}:
        return False
    highway = tags.get("highway")
    # A farm track is somebody's land unless the map says that people may walk there.
    if highway == "track":
        return tags.get("designation", "").startswith(("public_", "byway", "restricted_byway", "core_path")) or tags.get("access") in YES
    if highway == "bridleway" or highway in ("path", "footway", "pedestrian", "steps", "living_street"):
        return True
    return highway == "cycleway"


def not_on_foot(tags):
    """A road of the routing file that is not one to walk along."""
    highway = tags.get("highway", "")
    if highway.startswith("motorway") or tags.get("motorroad") == "yes" or tags.get("foot") in NO:
        return True
    pavement = any(tags.get(k) in ("yes", "both", "left", "right", "separate") for k in ("sidewalk", "sidewalk:both", "sidewalk:left", "sidewalk:right"))
    if tags.get("tunnel") == "yes" and highway in FAST and not pavement and tags.get("foot") not in YES:
        return True
    if highway not in FAST or pavement or tags.get("foot") in YES:
        return False
    try:
        limit = float(tags.get("maxspeed", "60 mph").split()[0])
    except ValueError:
        limit = 60
    return limit >= 50


def simplified(points, tolerance=2.0):
    """The points without those that are within `tolerance` units of 1e-5 degrees (2 m or so) of a line between others."""
    if len(points) < 3:
        return points
    keep, todo = {0, len(points) - 1}, [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        (ay, ax), (by, bx) = points[a], points[b]
        dy, dx = by - ay, (bx - ax) * 0.6
        whole = dy * dy + dx * dx
        far, at = tolerance * tolerance, -1
        for i in range(a + 1, b):
            y, x = points[i][0] - ay, (points[i][1] - ax) * 0.6
            t = min(1, max(0, (y * dy + x * dx) / whole)) if whole else 0
            d = (y - t * dy) ** 2 + (x - t * dx) ** 2
            if d > far:
                far, at = d, i
        if at >= 0:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [points[i] for i in sorted(keep)]


def varint(out, v):
    while v > 127:
        out.append(v & 127 | 128)
        v >>= 7
    out.append(v)


def zigzag(out, v):
    varint(out, v * 2 if v >= 0 else -v * 2 - 1)


def place(degrees):
    """In 1e-5 degrees, by way of 1e-6 as build_core.cpp has it (llround), so that a place is the same number in both files."""
    v = int(abs(degrees * 1e6) + 0.5)
    return ((v if degrees >= 0 else -v) + 5) // 10


def main(uk, road_file, map_repo, out):
    sys.path.insert(0, str(Path(map_repo) / "tools"))
    import numpy
    import osmium
    import build_uk_roads as roads

    shut_nodes, not_foot, road_nodes = set(), [], array("q")

    # Ways of the walking map, and where they meet.
    first, refs, kinds = array("q", [0]), array("q"), bytearray()
    lats, lons = array("i"), array("i")
    count = {}

    class Walk(osmium.SimpleHandler):
        def node(self, n):
            if n.tags.get("barrier") and (n.tags.get("foot") in NO or (n.tags.get("foot") is None and n.tags.get("access") in NO)):
                shut_nodes.add(n.id)

        def way(self, w):
            tags = dict(w.tags)
            highway = tags.get("highway")
            kind = ON_FOOT.get(highway)
            if kind is None or highway == "living_street":
                return   # (roads come from the other file)
            if not may_walk(tags):
                return
            add(w, kind)

    def add(w, kind):
        try:
            points = [(n.ref, n.lat, n.lon) for n in w.nodes]
        except osmium.InvalidLocationError:
            return
        if len(points) < 2:
            return
        for ref, lat, lon in points:
            refs.append(ref)
            lats.append(place(lat))
            lons.append(place(lon))
        first.append(len(refs))
        kinds.append(kind)
        count[highway_of(w)] = count.get(highway_of(w), 0) + 1

    def highway_of(w):
        return w.tags.get("highway")

    class Roads(osmium.SimpleHandler):
        def way(self, w):
            if w.tags.get("highway") not in roads.DRIVABLE:
                return
            tags = dict(w.tags)
            if not_on_foot(tags):
                not_foot.append(w.id)
                return
            # Shut to cars, perhaps only at times, but not on foot.
            if (roads.access(tags) is not True or roads.car_conditional(tags)) and (tags.get("foot") in YES or tags.get("access") not in NO) and may_walk(tags):
                add(w, 3)
            road_nodes.extend(n.ref for n in w.nodes)

    Walk().apply_file(uk, locations=True, idx="flex_mem")
    Roads().apply_file(road_file, locations=True, idx="flex_mem")
    print("ways", dict(sorted(count.items())), "roads not to walk on", len(not_foot))

    # Joints: where two ways meet, or a way and a road.
    ids = numpy.frombuffer(refs, dtype="i8")
    known, times = numpy.unique(ids, return_counts=True)
    meet = known[times > 1]
    on_road = numpy.unique(numpy.frombuffer(road_nodes, dtype="i8")) if road_nodes else numpy.zeros(0, "i8")
    joint = numpy.isin(ids, meet) | numpy.isin(ids, on_road)
    del known, times, on_road

    cells, total = {}, 0
    for w in range(len(kinds)):
        a, b = first[w], first[w + 1]
        piece = []
        for i in range(a, b):
            if refs[i] in shut_nodes:
                piece = []
                continue
            here = (lats[i], lons[i])
            piece.append(here)
            size = max(abs(here[0] - piece[0][0]), abs(here[1] - piece[0][1]))
            if len(piece) > 1 and (joint[i] or i == b - 1 or size > CELL * 0.8):
                line = simplified(piece)
                if len(line) > 1 and (len(line) > 2 or line[0] != line[1]):
                    y, x = (line[0][0] + 9_000_000) // CELL, (line[0][1] + 18_000_000) // CELL
                    cells.setdefault(y << 32 | x, []).append((line, kinds[w]))
                    total += len(line)
                piece = [here]
    blob, starts, keys = bytearray(), [], sorted(cells)
    for key in keys:
        starts.append(len(blob))
        at = ((key >> 32) * CELL - 9_000_000, (key & 0xFFFFFFFF) * CELL - 18_000_000)
        for line, kind in sorted(cells[key]):
            varint(blob, (len(line) - 2) << 2 | kind)
            last = at
            for y, x in line:
                zigzag(blob, y - last[0])
                zigzag(blob, x - last[1])
                last = (y, x)
            at = line[0]
    starts.append(len(blob))
    not_foot.sort()
    with open(out, "wb") as f:
        f.write(b"DMWALK01" + struct.pack("<5i", (datetime.date.today() - datetime.date(1970, 1, 1)).days, len(keys), len(not_foot), CELL, total))
        f.write(struct.pack(f"<{len(keys)}q", *keys))
        f.write(struct.pack(f"<{len(starts)}i", *starts))
        f.write(struct.pack(f"<{len(not_foot)}q", *not_foot))
        f.write(blob)
    print("cells", len(keys), "pieces", sum(map(len, cells.values())), "points", total, "bytes", Path(out).stat().st_size)


if __name__ == "__main__":
    main(*sys.argv[1:5])
