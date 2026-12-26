#!/usr/bin/env python3
"""chargers.py UK.osm.pbf OUT.tsv

Public chargers for cars, with their plugs and how strong each is, where OpenStreetMap says so. Nothing is guessed: a plug without a
power is there with -1, and the charging plan (drivemate-app, engine/src/charging.cpp) does not count on it.

One line each, by place: lat, lon, name, network, CCS kW, CHAdeMO kW, Type 2 kW (0: has none, -1: has one, power not known), how many
cars at once (0: not known), the day somebody last looked at it (or the day the entry was last changed), opening hours.
Map data (c) OpenStreetMap contributors, ODbL 1.0.
"""
import datetime
import re
import sys
from collections import Counter

PLUGS = (("type2_combo",), ("chademo",), ("type2", "type2_cable"))
NOT_FOR_US = {"private", "no", "customers", "employees", "permit", "residents", "members", "delivery"}
NOT_THERE = {"yes", "", None}


def kilowatts(text):
    """"50", "50 kW", "22kW;7 kW" (the strongest) or "7400 W"; None when it is no power, or one no charger has."""
    best = None
    for part in re.split(r"[;,/]", (text or "").lower()):
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(kw|kva|w)?\s*", part)
        if not m:
            continue
        kw = float(m[1]) / (1000 if m[2] == "w" else 1)
        if 1.5 <= kw <= 1000 and (best is None or kw > best):
            best = kw
    return best


def count(text):
    return int(text) if re.fullmatch(r"\d{1,3}", text or "") else 0


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()[:80]


def line(lat, lon, tags, changed):
    """The line for one charger, or None when it is not one that anybody may drive a car to."""
    if tags.get("access") in NOT_FOR_US or tags.get("motorcar") == "no" or tags.get("operational_status") in ("closed", "broken") or tags.get("disused") == "yes":
        return None
    if tags.get("motorcar") != "yes" and (tags.get("bicycle") in ("yes", "designated") or tags.get("scooter") in ("yes", "designated")) and not any(f"socket:{n}" in tags for p in PLUGS for n in p):
        return None  # for bicycles
    power, cars = [], 0
    for names in PLUGS:
        here, kw = 0, None
        for n in names:
            v = tags.get(f"socket:{n}")
            if v in (None, "no", "0"):
                continue
            here += count(v) or 1
            out = kilowatts(tags.get(f"socket:{n}:output"))
            kw = max(kw or 0, out) if out else kw
        # One power for the whole place is this plug's too only when it is the one plug there.
        power.append(0 if not here else kw or -1)
        cars += here
    if sum(p != 0 for p in power) == 1:
        whole = kilowatts(tags.get("charging_station:output") or tags.get("maxpower"))
        power = [whole if p == -1 and whole else p for p in power]
    looked = next((tags[k] for k in ("check_date", "survey:date", "check_date:charging_station") if re.fullmatch(r"20\d\d-\d\d-\d\d", tags.get(k, ""))), changed)
    network = next((clean(tags[k]) for k in ("network", "brand", "operator") if tags.get(k)), "")
    return "\t".join([f"{lat:.5f}", f"{lon:.5f}", clean(tags.get("name")), network, *(f"{p:g}" for p in power),
                      str(count(tags.get("capacity")) or cars), looked, clean(tags.get("opening_hours"))])


def main(source, out):
    import osmium
    lines, seen = [], Counter()
    fp = osmium.FileProcessor(source).with_filter(osmium.filter.KeyFilter("amenity")).with_locations()
    for o in fp:
        if o.tags.get("amenity") != "charging_station":
            continue
        if o.is_node():
            lat, lon = o.location.lat, o.location.lon
        elif o.is_way():
            at = [n.location for n in o.nodes if n.location.valid()]
            if not at:
                continue
            lat, lon = sum(p.lat for p in at) / len(at), sum(p.lon for p in at) / len(at)
        else:
            continue
        seen["mapped"] += 1
        text = line(lat, lon, dict((t.k, t.v) for t in o.tags), o.timestamp.strftime("%Y-%m-%d") if o.timestamp else "")
        if text:
            lines.append(text)
    lines.sort()
    for t in lines:
        f = t.split("\t")
        seen["for cars"] += 1
        seen["plug known"] += any(f[k] != "0" for k in (4, 5, 6))
        seen["power known"] += any(float(f[k]) > 0 for k in (4, 5, 6))
        seen["rapid (CCS 40 kW or more)"] += float(f[4]) >= 40
    with open(out, "w") as w:
        w.write(f"# Chargers for cars, {datetime.date.today()}. Map data (c) OpenStreetMap contributors, ODbL 1.0.\n")
        w.writelines(t + "\n" for t in lines)
    print("chargers:", ", ".join(f"{n} {k}" for k, n in seen.items()))


if __name__ == "__main__":
    main(*sys.argv[1:])
