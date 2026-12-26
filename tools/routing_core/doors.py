#!/usr/bin/env python3
"""doors.py UK.osm.pbf OUT.tsv

Where to go in at places that are large: the main door, another door, or the way in for cars, where OpenStreetMap has them on or in the
grounds of a named place. The middle of a hospital is not where anybody goes in, and the road nearest to it can be the one behind it.

One line for each way in: lat and lon of the place's middle, its name, lat and lon of the way in, and what it is:
"m" main entrance, "d" a door open to the public, "c" the way in for cars (a car park's entrance). By place.
Map data (c) OpenStreetMap contributors, ODbL 1.0.
"""
import math
import re
import sys
from collections import Counter, defaultdict

KINDS = ("amenity", "shop", "tourism", "leisure", "healthcare", "office", "railway", "aeroway", "historic")
NOT_PLACES = {"parking_space", "bench", "bicycle_parking", "waste_disposal", "recycling", "shelter", "platform", "pitch", "garden", "swimming_pool", "track", "playground"}
CLOSED = {"private", "no", "delivery", "employees", "residents", "permit"}
MOST = 6          # ways in kept for each place
CELL = 0.005


def way_in(tags):
    """"m", "d", "c" or None."""
    if tags.get("access") in CLOSED:
        return None
    e = tags.get("entrance")
    if e == "main":
        return "m"
    if e in ("yes", "public", "entrance", "shop"):
        return "d"
    if tags.get("amenity") == "parking_entrance" and tags.get("motorcar") != "no":
        return "c"
    return None


def inside(p, ring):
    hit = False
    for (y1, x1), (y2, x2) in zip(ring, ring[1:]):
        if (y1 > p[0]) != (y2 > p[0]) and p[1] < (x2 - x1) * (p[0] - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def off_edge(p, ring):
    """Metres from the outline: a door is drawn on it."""
    k = math.cos(math.radians(p[0]))
    best = 1e9
    for (y1, x1), (y2, x2) in zip(ring, ring[1:]):
        ax, ay, bx, by = (x1 - p[1]) * k, y1 - p[0], (x2 - p[1]) * k, y2 - p[0]
        dx, dy = bx - ax, by - ay
        t = 0 if dx == dy == 0 else max(0, min(1, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(ax + t * dx, ay + t * dy))
    return best * 111320


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()[:100]


def main(source, out):
    import osmium
    doors = defaultdict(list)
    for o in osmium.FileProcessor(source, osmium.osm.NODE).with_filter(osmium.filter.KeyFilter("entrance", "amenity")):
        kind = way_in(o.tags)
        if kind:
            doors[(math.floor(o.location.lat / CELL), math.floor(o.location.lon / CELL))].append((o.location.lat, o.location.lon, kind))
    lines, seen = [], Counter(doors=sum(map(len, doors.values())))
    fp = osmium.FileProcessor(source).with_areas(osmium.filter.KeyFilter("name")).with_filter(osmium.filter.EntityFilter(osmium.osm.AREA)).with_filter(osmium.filter.KeyFilter(*KINDS))
    for a in fp:
        name = clean(a.tags.get("name"))
        if not name or any(a.tags.get(k) in NOT_PLACES for k in KINDS):
            continue
        found, whole = [], []
        for outer in a.outer_rings():
            ring = [(n.lat, n.lon) for n in outer if n.location.valid()]
            if len(ring) < 4:
                continue
            whole += ring
            ys, xs = [p[0] for p in ring], [p[1] for p in ring]
            if max(ys) - min(ys) > 0.03 or max(xs) - min(xs) > 0.05:
                continue  # a park or a moor, not a place with a door
            for cy in range(math.floor((min(ys) - 1e-4) / CELL), math.floor((max(ys) + 1e-4) / CELL) + 1):
                for cx in range(math.floor((min(xs) - 1e-4) / CELL), math.floor((max(xs) + 1e-4) / CELL) + 1):
                    found += [d for d in doors.get((cy, cx), ()) if off_edge(d, ring) < 3 or inside(d, ring)]
        if not found:
            continue
        # The middle as the search file has it: of the outline's box.
        lat = (min(p[0] for p in whole) + max(p[0] for p in whole)) / 2
        lon = (min(p[1] for p in whole) + max(p[1] for p in whole)) / 2
        found = sorted(set(found), key=lambda d: "mcd".index(d[2]))
        seen["places"] += 1
        seen["with a main door"] += found[0][2] == "m"
        seen["with a way in for cars"] += any(d[2] == "c" for d in found)
        lines += [f"{lat:.5f}\t{lon:.5f}\t{name}\t{d[0]:.5f}\t{d[1]:.5f}\t{d[2]}" for d in found[:MOST]]
    lines = sorted(set(lines))
    with open(out, "w") as w:
        w.write("# Ways in. Map data (c) OpenStreetMap contributors, ODbL 1.0.\n")
        w.writelines(t + "\n" for t in lines)
    print("doors:", ", ".join(f"{n} {k}" for k, n in seen.items()))


if __name__ == "__main__":
    main(*sys.argv[1:])
