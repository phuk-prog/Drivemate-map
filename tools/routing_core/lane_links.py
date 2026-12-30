#!/usr/bin/env python3
"""lane_links.py UK.osm.pbf MAP_REPO LANES.tsv: adds to the lanes file what OpenStreetMap keeps in relations.

  J  from  to  lanes  1,2          which of the lanes of a one-way road lead into another road (type=connectivity), 1 the leftmost
  T  from  to  number  places      the road sign for a road, at the end of another (type=destination_sign); "-": none

Older apps skip both. Only between roads for cars. Where two records of the lanes disagree there is none; of several signs the fullest.
(c) OpenStreetMap contributors, ODbL 1.0. Needs pyosmium.
"""
import re
import sys
from pathlib import Path

import osmium


def lanes_of(text, count):
    """The lanes to leave from in "1:1|2:2,(3)": those named before a colon. None when it is not understood."""
    found = set()
    for part in (text or "").split("|"):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)\s*:\s*\(?\d+\)?(?:\s*,\s*\(?\d+\)?)*", part)
        if not m:
            return None
        found.add(int(m[1]))
    return sorted(found) if found and max(found) <= count else None


def one_way(tags):
    return tags.get("oneway") in ("yes", "1", "true") or tags.get("highway") in ("motorway", "motorway_link") or tags.get("junction") in ("roundabout", "circular")


def tidy(text):
    """What a sign says as one line: "Ring Road (W), West End"."""
    parts = [" ".join(p.split()) for p in re.split(r"[;,\n\t]", text or "")]
    out = []
    for p in parts:
        if p and p.lower() != "none" and p not in out:
            out.append(p)
    return ", ".join(out)[:120]


def main(src, repo, lanes):
    sys.path.insert(0, str(Path(repo) / "tools"))
    import build_uk_roads as roads

    rows = []
    for r in osmium.FileProcessor(src, osmium.osm.RELATION):
        if r.tags.get("type") in ("connectivity", "destination_sign"):
            members = [(m.role, m.ref) for m in r.members if m.type == "w"]
            rows.append((dict(r.tags), [i for role, i in members if role == "from"], [i for role, i in members if role == "to"]))
    ids = {i for _, a, b in rows for i in a + b}
    ways = {}
    for w in osmium.FileProcessor(src, osmium.osm.WAY).with_filter(osmium.filter.IdFilter(ids)):
        if w.tags.get("highway") in roads.DRIVABLE:
            ways[w.id] = dict(w.tags)
    links, signs = {}, {}
    for tags, froms, tos in rows:
        pairs = [(a, b) for a in froms for b in tos if a in ways and b in ways and a != b]
        if tags["type"] == "connectivity":
            for a, b in pairs:
                count = ways[a].get("lanes", "")
                if len(pairs) != 1 or not count.isdigit() or not one_way(ways[a]) or any(k in ways[a] for k in ("bus:lanes", "psv:lanes", "lanes:bus", "lanes:psv")):
                    continue
                leaving = lanes_of(tags.get("connectivity"), int(count))
                if leaving:
                    links.setdefault((a, b), set()).add((int(count), tuple(leaving)))
        else:
            ref, places = tidy(tags.get("destination:ref")), tidy(tags.get("destination") or tags.get("direction") or tags.get("destination:street"))
            if not ref and not places:
                continue
            for a, b in pairs:
                signs.setdefault((a, b), []).append((ref or "-", places or "-"))
    kept = {k: next(iter(v)) for k, v in links.items() if len(v) == 1}
    with open(lanes, "a", encoding="utf-8") as out:
        for (a, b), (count, leaving) in sorted(kept.items()):
            out.write(f"J\t{a}\t{b}\t{count}\t{','.join(map(str, leaving))}\n")
        shown = 0
        for (a, b), found in sorted(signs.items()):
            # Several boards for one way out (brown ones for sights beside the green one): the fullest with a number, else the fullest.
            best = max(found, key=lambda s: (s[0] != "-", len(s[1])))
            out.write(f"T\t{a}\t{b}\t{best[0]}\t{best[1]}\n")
            shown += 1
    print(len(kept), "pairs of roads with their lanes joined up,", shown, "road signs")


if __name__ == "__main__":
    main(*sys.argv[1:4])
