#!/usr/bin/env python3
"""Is this week's map believable? Counts the roads, and compares them with last week's before anything is published.

summary.py make ROADS.osm.pbf BUILD.txt OUT.json    BUILD.txt: what build_core printed
summary.py compare OLD.json NEW.json                exit 1 and the reasons when too much changed at once

A week changes about 0.2% of roads. Losing a motorway, a county or a kind of rule in one week is a mapping accident, a
vandal or a fault of ours, and waits for a person: run the job by hand with "accept" ticked if it is real.
"""
import json
import math
import re
import sys
from collections import Counter, defaultdict

MAIN = ("motorway", "trunk", "primary")
KINDS = MAIN + ("secondary", "tertiary", "unclassified", "residential", "living_street")
CELL = 0.5     # degrees: about 55 by 33 km


def metres(a, b):
    k = math.cos(math.radians(a[0])) * 111320
    return math.hypot((a[0] - b[0]) * 111195, (a[1] - b[1]) * k)


def make(pbf, build):
    import osmium
    km, cells, limits, facts = Counter(), defaultdict(float), Counter(), Counter()
    ways = osmium.FileProcessor(pbf).with_locations().with_filter(osmium.filter.KeyFilter("highway", "type"))
    for o in ways:
        if o.is_relation():
            facts["turn rules"] += o.tags.get("type") == "restriction"
            continue
        if not o.is_way():
            continue
        t = o.tags
        kind = (t.get("highway") or "").removesuffix("_link")
        if kind not in KINDS:
            continue
        points = [(n.lat, n.lon) for n in o.nodes if n.location.valid()]
        length = sum(map(metres, points, points[1:])) / 1000
        km[kind] += length
        if kind in MAIN and points:
            cells["%d,%d" % (points[0][0] // CELL, points[0][1] // CELL)] += length
        if t.get("maxspeed"):
            limits[t["maxspeed"]] += 1
        facts["one-way roads"] += t.get("oneway") == "yes"
        facts["roundabouts"] += t.get("junction") == "roundabout"
        facts["roads with a name or number"] += bool(t.get("name") or t.get("ref"))
        facts["roads with lane arrows"] += any(k.k.startswith("turn:lanes") for k in t)
    joined = re.search(r"largest (\d+) of (\d+)", build)
    return {"km": {k: round(v, 1) for k, v in km.items()}, "main_road_km_by_square": {k: round(v, 1) for k, v in sorted(cells.items())},
            "limits": {k: v for k, v in limits.most_common(20)}, "facts": dict(facts),
            "joined_up": int(joined[1]) if joined else 0}


def compare(old, new):
    """Reasons not to publish, in words a driver would use."""
    why = []

    def fell(what, a, b, percent, least, unit=""):
        if a - b > max(least, a * percent / 100):
            why.append(f"{what}: {a:,.0f}{unit} last time, {b:,.0f}{unit} now")

    def moved(what, a, b, percent, least):
        if abs(a - b) > max(least, a * percent / 100):
            why.append(f"{what}: {a:,} last time, {b:,} now")

    for kind in KINDS:
        fell(f"{kind} roads", old["km"].get(kind, 0), new["km"].get(kind, 0), 1, 20, " km")
    for square, a in old["main_road_km_by_square"].items():
        south, west = (float(v) * CELL for v in square.split(","))
        fell(f"main roads around {south + CELL / 2:.2f}, {west + CELL / 2:.2f}", a, new["main_road_km_by_square"].get(square, 0), 10, 10, " km")
    for limit, a in old["limits"].items():
        if a >= 500:
            moved(f"roads marked {limit}", a, new["limits"].get(limit, 0), 5, 100)
    for fact, a in old["facts"].items():
        fell(fact, a, new["facts"].get(fact, 0), 2, 50)
    fell("roads that join up into one network", old["joined_up"], new["joined_up"], 0.5, 200)
    return why


def main(argv):
    if argv[0] == "make":
        json.dump(make(argv[1], open(argv[2]).read()), open(argv[3], "w"), indent=1, sort_keys=True)
        return 0
    why = compare(json.load(open(argv[1])), json.load(open(argv[2])))
    print("Nothing unusual changed since the last map." if not why else "Too much changed at once:\n" + "\n".join("- " + w for w in why))
    return 1 if why else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
