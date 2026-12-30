#!/usr/bin/env python3
"""car_parks.py OUT.dmpark

The outlines of car parks and where cars go in: from OpenStreetMap, by way of Overture Maps' newest file (its rows for the UK, some 2 GB, in
about five minutes). Small private ones are left out: a drive with a car on it is no car park to a stranger.
Few entrances are mapped as such. The others are found: wherever a road crosses the outline of a car park that is not private, from outside, the
way the road may be driven. A passage between two halves of a car park is none.

File (little endian): "DMPARK01", int32 days since 1970, int32 cells, int32 size of a cell in millionths of a degree; keys of the cells (int64,
row << 32 | column, counted from 90 south and 180 west); the first byte of each (int32, cells + 1); then the car parks of a cell, by the middle of
their box, as varints: what it is (bits 0-1: open to all, for customers, private; 2-3: on the ground, multi-storey, underground or on a roof, beside
a street; 4-5: not known, free, to be paid; 6: not a car park but an entrance to one, with 7: cars go in there, 8: they come out, and from 9 on
how many metres of road in the car park it leads to, in tens), the length of the name and the name, how many corners, and
the corners in millionths of a degree, zigzag, each from the one before, the first of all from the cell's corner. An entrance that was found has
two: on the outline, and some metres further in on its road.
Buildings and car parks (c) OpenStreetMap contributors, by Overture Maps Foundation, ODbL 1.0.
"""
import datetime
import math
import struct
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from picture_heights import BUCKET, EAST, NORTH, REGION, SOUTH, WEST, newest

CELL = 10_000
SHUT = {"private", "no", "permit", "residents", "employees", "delivery", "forestry", "agricultural", "military"}
SMALL, SMALL_SHUT = 40.0, 250.0   # square metres
ROUGH = 6e-6                      # degrees: half a metre is as near as an outline needs to be


def what(tags):
    """The number for what it is."""
    access = tags.get("motorcar") or tags.get("motor_vehicle") or tags.get("vehicle") or tags.get("access") or ""
    parts = {p.strip() for p in access.split(";")}
    who = 2 if parts & SHUT and not parts & {"yes", "customers"} else 1 if parts & {"customers", "destination"} else 0
    kind = {"multi-storey": 1, "underground": 2, "rooftop": 2, "street_side": 3, "lane": 3, "layby": 3, "on_kerb": 3, "half_on_kerb": 3}.get(tags.get("parking"), 0)
    fee = tags.get("fee")
    return who | kind << 2 | (0 if not fee else 1 if fee == "no" else 2) << 4


def in_the_uk(lat, lon):
    """Roughly: not France, nor most of Ireland."""
    return not (lat < 51.05 and lon > 1.45) and not (lon < -5.5 and 50.7 < lat < 54.0) and not (lon < -8.2 and lat < 56) and lat > 49.85


def varint(v):
    out = bytearray()
    while v > 127:
        out.append(v & 127 | 128)
        v >>= 7
    out.append(v)
    return bytes(out)


def zigzag(v):
    return varint(v << 1 if v >= 0 else (-v << 1) - 1)


def write(out, parks):
    """parks: (what, name, [(lat, lon), ...]), the corners once each."""
    cells = {}
    for w, name, corners in parks:
        at = [(round(lat * 1e6) + 90_000_000, round(lon * 1e6) + 180_000_000) for lat, lon in corners]
        at = [p for i, p in enumerate(at) if i == 0 or p != at[i - 1]]
        ys, xs = zip(*at)
        cells.setdefault(((min(ys) + max(ys)) // 2 // CELL, (min(xs) + max(xs)) // 2 // CELL), []).append((at, w, name.encode()[:120]))
    keys, starts, blob = sorted(cells), [0], bytearray()
    for y, x in keys:
        py, px = y * CELL, x * CELL
        for at, w, name in sorted(cells[y, x]):
            blob += varint(w) + varint(len(name)) + name + varint(len(at))
            for a, b in at:
                blob += zigzag(a - py) + zigzag(b - px)
                py, px = a, b
        starts.append(len(blob))
    with open(out, "wb") as f:
        f.write(b"DMPARK01" + struct.pack("<3i", (datetime.date.today() - datetime.date(1970, 1, 1)).days, len(keys), CELL))
        f.write(struct.pack(f"<{len(keys)}q", *(y << 32 | x for y, x in keys)))
        f.write(struct.pack(f"<{len(starts)}i", *starts))
        f.write(blob)
    return len(keys)


DRIVEN = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street", "service", "unknown"}
ENTERED = 350.0   # square metres: of smaller ones the way in is plain to see
WITHIN = 7.0      # metres past the outline a car is in it


def directions(rules):
    """Whether cars may go along a road as it is drawn, and against it, by Overture's access_restrictions."""
    along = back = True
    for rule in rules or ():
        when = rule.get("when") or {}
        if rule.get("between") or when.get("during") or when.get("vehicle"):
            continue   # for a part of it, at some hours, or for some
        if when.get("mode") and not {"motor_vehicle", "car", "vehicle"} & set(when["mode"]):
            continue
        yes = rule.get("access_type") != "denied"
        if when.get("heading") in (None, "forward"):
            along = yes
        if when.get("heading") in (None, "backward"):
            back = yes
    return along, back


def holds(ring, x, y):
    inside, (x1, y1) = False, ring[-1]
    for x2, y2 in ring:
        if (y1 > y) != (y2 > y) and x < (x1 - x2) * (y - y2) / (y1 - y2) + x2:
            inside = not inside
        x1, y1 = x2, y2
    return inside


def walk(line, m):
    """The place m metres along, or its nearer end."""
    if m <= 0:
        return line[0]
    for (x1, y1), (x2, y2) in zip(line, line[1:]):
        l = math.hypot(x2 - x1, y2 - y1)
        if m <= l and l > 0:
            return x1 + (x2 - x1) * m / l, y1 + (y2 - y1) * m / l
        m -= l
    return line[-1]


def ways_in(ring, roads, other):
    """ring: the corners in metres. roads: (line in metres, may be driven along, and back). other(x, y): in another car park like it.
    The ways in and out: (on the outline, within, in, out, metres of road they lead to)."""
    found, up, length = [], {}, Counter()

    def root(v):
        while up.setdefault(v, v) != v:
            v = up[v]
        return v

    spot = lambda p: (round(p[0], 1), round(p[1], 1))
    for line, along, back in roads:
        whole = sum(math.dist(p, q) for p, q in zip(line, line[1:]))
        if whole <= 0:
            continue
        cuts, done = [], 0.0
        for (ax, ay), (bx, by) in zip(line, line[1:]):
            dx, dy = bx - ax, by - ay
            l = math.hypot(dx, dy)
            px, py = ring[-1]
            for qx, qy in ring:
                ex, ey = qx - px, qy - py
                c = dx * ey - dy * ex
                if abs(c) > 1e-9:
                    t, u = ((px - ax) * ey - (py - ay) * ex) / c, ((px - ax) * dy - (py - ay) * dx) / c
                    if 0 <= t <= 1 and 0 <= u <= 1:
                        cuts.append(done + l * t)
                px, py = qx, qy
            done += l
        cuts = sorted(cuts)
        # Each stretch between two cuts is in it or not: what is in is joined up at the ends of roads.
        edges = [0.0, *cuts, whole]
        first, last = spot(line[0]), spot(line[-1])
        for i, (a, b) in enumerate(zip(edges, edges[1:])):
            if b - a < 0.5 or not holds(ring, *walk(line, (a + b) / 2)):
                continue
            ends = [first if i == 0 else (id(line), i), last if i == len(edges) - 2 else (id(line), i + 1, "end")]
            x, y = root(ends[0]), root(ends[1])
            up[y] = x
            length[x] += b - a + (length.pop(y, 0) if x != y else 0)
            for at, inwards, end in ((a, True, i > 0), (b, False, i < len(edges) - 2)):
                if not end:
                    continue
                before, after = holds(ring, *walk(line, at - 1)), holds(ring, *walk(line, at + 1))
                if before == after or other(*walk(line, at - 4 if inwards else at + 4)):
                    continue
                far = min(WITHIN, b - a)
                goes, comes = (along, back) if inwards else (back, along)
                if goes or comes:
                    found.append([walk(line, at), walk(line, at + far if inwards else at - far), goes, comes, ends[0]])
    kept = []
    for at, within, goes, comes, end in sorted(found, key=lambda g: not g[2]):   # ways in first
        near = next((k for k in kept if math.dist(k[0], at) < 9), None)
        if near:
            near[2], near[3] = near[2] or goes, near[3] or comes
        else:
            kept.append([at, within, goes, comes, end])
    return [(*k[:4], length[root(k[4])]) for k in kept]


def main(out):
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.fs as fs
    import pyarrow.parquet as pq
    import shapely
    s3 = fs.S3FileSystem(anonymous=True, region=REGION)
    release = newest()
    files = [f.path for f in s3.get_file_info(fs.FileSelector(f"{BUCKET}/release/{release}/theme=base/type=infrastructure")) if f.path.endswith(".parquet")]

    def wanted(path):
        about = pq.ParquetFile(s3.open_input_file(path)).metadata
        for g in range(about.num_row_groups):
            group = about.row_group(g)
            box = {c.path_in_schema[5:]: c.statistics for c in map(group.column, range(group.num_columns)) if c.path_in_schema.startswith("bbox.")}
            if box["xmin"].min <= EAST and box["xmax"].max >= WEST and box["ymin"].min <= NORTH and box["ymax"].max >= SOUTH:
                yield path, g

    def read(where):
        t = pq.ParquetFile(s3.open_input_file(where[0])).read_row_group(where[1], columns=["class", "geometry", "names", "source_tags"], use_threads=False)
        t = t.filter(pc.is_in(t["class"], pa.array(["parking", "parking_entrance"])))
        found = []
        if not len(t):
            return found
        names, tags, kinds = t["names"].to_pylist(), t["source_tags"].to_pylist(), t["class"].to_pylist()
        for shape, name, tag, kind in zip(shapely.from_wkb(t["geometry"].combine_chunks().to_numpy(zero_copy_only=False)), names, tags, kinds):
            tag, name = dict(tag or ()), (name or {}).get("primary") or ""
            for part in shapely.get_parts(shape):
                middle = shapely.point_on_surface(part)
                lat, lon = shapely.get_y(middle), shapely.get_x(middle)
                if not in_the_uk(lat, lon):
                    continue
                w = what(tag)
                if kind == "parking_entrance" or part.geom_type == "Point":
                    if w & 3 != 2:
                        found.append((w | (64 if kind == "parking_entrance" else 0), name, [(lat, lon)]))
                elif part.geom_type == "Polygon":
                    ground = shapely.area(part) * 111195.0 ** 2 * math.cos(math.radians(lat))
                    if ground < (SMALL_SHUT if w & 3 == 2 else SMALL):
                        continue
                    ring = shapely.get_coordinates(shapely.get_exterior_ring(shapely.simplify(part, ROUGH)))[:-1]
                    if len(ring) >= 3:
                        found.append((w, name, [(y, x) for x, y in ring.tolist()]))
        return found

    def again(work, where):
        for k in range(5):
            try:
                return work(where)
            except OSError:
                if k == 4:
                    raise
                time.sleep(5 * (k + 1))

    with ThreadPoolExecutor(4) as many:
        groups = [g for some in many.map(lambda p: again(lambda q: list(wanted(q)), p), files) for g in some]
        parks = [p for some in many.map(lambda g: again(read, g), groups) for p in some]

    # The roads that touch the outline of a car park where strangers may park, and the ways in that they make.
    asked = [i for i, (w, name, ring) in enumerate(parks) if w < 64 and w & 3 != 2 and w >> 2 & 3 != 3 and len(ring) >= 3]
    shapes = shapely.polygons([shapely.linearrings([(x, y) for y, x in parks[i][2]]) for i in asked])
    middle = shapely.get_y(shapely.centroid(shapes))
    large = shapely.area(shapes) * 111195.0 ** 2 * np.cos(np.radians(middle)) >= ENTERED
    asked, shapes = [i for i, l in zip(asked, large) if l], shapes[large]
    tree = shapely.STRtree(shapes)
    files = [f.path for f in s3.get_file_info(fs.FileSelector(f"{BUCKET}/release/{release}/theme=transportation/type=segment")) if f.path.endswith(".parquet")]

    def touching(where):
        t = pq.ParquetFile(s3.open_input_file(where[0])).read_row_group(where[1], columns=["class", "geometry", "access_restrictions"], use_threads=False)
        t = t.filter(pc.is_in(t["class"], pa.array(sorted(DRIVEN))))
        if not len(t):
            return []
        lines = shapely.from_wkb(t["geometry"].combine_chunks().to_numpy(zero_copy_only=False))
        road, park = tree.query(lines, predicate="intersects")
        if not len(road):
            return []
        some = np.unique(road)
        rules = dict(zip(some.tolist(), t["access_restrictions"].combine_chunks().take(some).to_pylist()))
        xy = {i: (shapely.get_coordinates(lines[i]), *directions(rules[i])) for i in some.tolist()}
        return [(p, xy[i]) for i, p in zip(road.tolist(), park.tolist())]

    roads = {}
    with ThreadPoolExecutor(4) as many:
        groups = [g for some in many.map(lambda p: again(lambda q: list(wanted(q)), p), files) for g in some]
        for some in many.map(lambda g: again(touching, g), groups):
            for p, road in some:
                roads.setdefault(p, []).append(road)
    gates = []
    for p, some in roads.items():
        w, name, ring = parks[asked[p]]
        (y0, x0) = ring[0]
        kx, ky = 111195.0 * math.cos(math.radians(y0)), 111195.0
        others = [q for q in tree.query(shapes[p].buffer(0.0002)).tolist() if q != p and parks[asked[q]][0] & 3 == w & 3]
        rings = [[((x - x0) * kx, (y - y0) * ky) for y, x in parks[asked[q]][2]] for q in others]
        for at, within, goes, comes, leads in ways_in([((x - x0) * kx, (y - y0) * ky) for y, x in ring],
                                                      [([((x - x0) * kx, (y - y0) * ky) for x, y in line.tolist()], a, b) for line, a, b in some],
                                                      lambda x, y: any(holds(r, x, y) for r in rings)):
            gates.append((64 | goes << 7 | comes << 8 | min(4000, round(leads / 10)) << 9, "", [(y0 + y / ky, x0 + x / kx) for x, y in (at, within)]))
    print("large enough to ask", len(asked), "with a road that crosses", len(roads), "ways in or out", len(gates))
    cells = write(out, parks + gates)
    print("Overture", release, "car parks", len(parks), "cells", cells, dict(Counter(["open", "customers", "private"][p[0] & 3] for p in parks)),
          "mapped entrances", sum(p[0] >= 64 for p in parks))


if __name__ == "__main__":
    main(sys.argv[1])
