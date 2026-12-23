#!/usr/bin/env python3
"""Likely mistakes in the map, for a person to check. Nothing here is changed by itself: a guess could be worse.

find_errors.py ROADS.osm.pbf OUT.tsv SUMMARY.md

Looks for: a speed limit that jumps for a few yards; a limit in km/h (no "mph") or that no UK road has; arrows for a
different number of lanes than the road is said to have; a road that stops a few feet short of another; and one-way
roads that nobody can leave.
"""
import math
import re
import sys
from collections import Counter, defaultdict

KINDS = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "living_street",
         "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link"}
ORDER = ["one-way with no way out", "nearly joined", "speed limit blip", "impossible speed limit", "lanes do not match arrows"]
MPH = re.compile(r"^(\d+) mph$")
GAP_M, BLIP_M = 3.0, 120.0


def mph(tags):
    m = MPH.match(tags.get("maxspeed", ""))
    return int(m[1]) if m else 0


def flat(p, lat0=54.0):
    return p[1] * 111320 * math.cos(math.radians(p[0])), p[0] * 111195


def find(pbf):
    import osmium
    ways, at, used = {}, {}, Counter()
    for w in osmium.FileProcessor(pbf).with_locations().with_filter(osmium.filter.EntityFilter(osmium.osm.WAY)):
        kind = w.tags.get("highway")
        if kind is None or len(w.nodes) < 2:
            continue
        nodes = [n.ref for n in w.nodes if n.location.valid()]
        if len(nodes) < 2:
            continue
        # Paths and tracks still count as somewhere a road may end.
        for n in w.nodes:
            if n.location.valid():
                used[n.ref] += 1
                if kind in KINDS:
                    at[n.ref] = (n.lat, n.lon)
        if kind in KINDS:
            ways[w.id] = (kind, {t.k: t.v for t in w.tags if t.k in ("name", "ref", "maxspeed", "oneway", "lanes", "turn:lanes", "junction", "access", "motor_vehicle", "noexit", "layer", "bridge", "tunnel")}, nodes)
    out = []

    def report(what, way, node, detail):
        lat, lon = at[node]
        t = ways[way][1]
        out.append((what, way, round(lat, 5), round(lon, 5), t.get("name") or t.get("ref") or "", detail))

    ends = defaultdict(list)
    for i, (_, _, nodes) in ways.items():
        ends[nodes[0]].append(i)
        ends[nodes[-1]].append(i)

    for i, (kind, t, nodes) in ways.items():
        limit = t.get("maxspeed", "")
        number = re.match(r"^\d+$", limit)
        if number or (mph(t) and (mph(t) > 70 or mph(t) % 5)):
            report("impossible speed limit", i, nodes[0], f"{limit!r}" + (" means km/h: is it mph?" if number else ""))
        arrows, lanes = t.get("turn:lanes"), t.get("lanes", "")
        if arrows and lanes.isdigit() and t.get("oneway") == "yes" and arrows.count("|") + 1 != int(lanes):
            report("lanes do not match arrows", i, nodes[-1], f"{lanes} lanes, arrows for {arrows.count('|') + 1}: {arrows}")
        # A short piece of a road whose neighbours on both sides agree with each other but not with it.
        if mph(t) and (t.get("name") or t.get("ref")) and nodes[0] != nodes[-1]:
            length = sum(math.dist(flat(at[a]), flat(at[b])) for a, b in zip(nodes, nodes[1:]))
            if length <= BLIP_M:
                def beside(node):
                    same = [ways[j][1] for j in ends[node] if j != i and (ways[j][1].get("ref"), ways[j][1].get("name")) == (t.get("ref"), t.get("name"))]
                    return mph(same[0]) if len(same) == 1 else 0
                a, b = beside(nodes[0]), beside(nodes[-1])
                if a and a == b and abs(a - mph(t)) >= 20:
                    report("speed limit blip", i, nodes[0], f"{mph(t)} mph for {length:.0f} m between two {a} mph pieces")

    # Dead ends within a few feet of a road they do not touch.
    squares = defaultdict(list)
    for i, (_, t, nodes) in ways.items():
        level = (t.get("layer"), t.get("bridge"), t.get("tunnel"))
        for a, b in zip(nodes, nodes[1:]):
            p, q = flat(at[a]), flat(at[b])
            steps = int(math.dist(p, q) // 40) + 1
            for k in range(steps + 1):
                squares[(int((p[0] + (q[0] - p[0]) * k / steps) // 50), int((p[1] + (q[1] - p[1]) * k / steps) // 50))].append((i, a, b, level))
    for node, owners in ends.items():
        if len(owners) != 1 or used[node] != 1:
            continue
        i = owners[0]
        _, t, nodes = ways[i]
        if t.get("noexit") == "yes" or nodes[0] == nodes[-1]:
            continue
        level, p = (t.get("layer"), t.get("bridge"), t.get("tunnel")), flat(at[node])
        before = flat(at[nodes[1] if node == nodes[0] else nodes[-2]])
        best = None
        sx, sy = int(p[0] // 50), int(p[1] // 50)
        for x in (sx - 1, sx, sx + 1):
            for y in (sy - 1, sy, sy + 1):
                for j, a, b, other in squares.get((x, y), ()):
                    if j == i or other != level:
                        continue
                    q, r = flat(at[a]), flat(at[b])
                    d = (r[0] - q[0], r[1] - q[1])
                    size = d[0] ** 2 + d[1] ** 2
                    f = 0 if size == 0 else max(0, min(1, ((p[0] - q[0]) * d[0] + (p[1] - q[1]) * d[1]) / size))
                    gap = math.dist(p, (q[0] + d[0] * f, q[1] + d[1] * f))
                    if gap <= GAP_M and (best is None or gap < best[0]):
                        best = (gap, j)
        if best and math.dist(p, before) > best[0]:
            to = ways[best[1]][1]
            report("nearly joined", i, node, f"stops {best[0]:.1f} m short of {to.get('name') or to.get('ref') or 'another road'} (way {best[1]})")

    # One-way roads into a place with no way out: every road at the end only arrives.
    leaves, arrives = Counter(), defaultdict(list)
    for i, (kind, t, nodes) in ways.items():
        one = t.get("oneway") in ("yes", "1", "true") or t.get("junction") == "roundabout" or kind == "motorway"
        back = t.get("oneway") == "-1"
        for k, n in enumerate(nodes):
            if k < len(nodes) - 1 and not back:
                leaves[n] += 1
            if k > 0 and (back or not one):
                leaves[n] += 1
        arrives[nodes[0] if back else nodes[-1]].append(i) if one or back else None
    for node, owners in arrives.items():
        if not leaves[node] and used[node] == len(owners) and all(ways[i][1].get("access") not in ("no", "private") and ways[i][1].get("motor_vehicle") not in ("no", "private") for i in owners):
            report("one-way with no way out", owners[0], node, "traffic can arrive here and cannot leave")
    out.sort(key=lambda r: (ORDER.index(r[0]), r[1]))
    return out


def main(pbf, tsv, md):
    found = find(pbf)
    with open(tsv, "w") as f:
        f.write("# Likely mistakes, not checked. (c) OpenStreetMap contributors, ODbL 1.0.\nkind\tway\tlat\tlon\troad\tdetail\n")
        for r in found:
            f.write("\t".join(str(v).replace("\t", " ").replace("\n", " ") for v in r) + "\n")
    counts = Counter(r[0] for r in found)
    with open(md, "w") as f:
        f.write("Likely mistakes in this week's map, found by rules. **Each needs a person to look before it is changed.** "
                "The whole list is `map-errors.tsv` in the newest `routing-` release.\n\n| Kind | How many |\n|---|---|\n")
        f.writelines(f"| {k} | {counts[k]} |\n" for k in ORDER)
        for k in ORDER:
            rows = [r for r in found if r[0] == k][:10]
            if rows:
                f.write(f"\n**{k}** (first {len(rows)})\n\n")
                f.writelines(f"- [{r[4].replace('[', '(').replace(']', ')') or 'unnamed road'}](https://www.openstreetmap.org/way/{r[1]}) at {r[2]}, {r[3]}: {r[5]}\n".replace("@", "") for r in rows)
    print(dict(counts))


if __name__ == "__main__":
    main(*sys.argv[1:4])
