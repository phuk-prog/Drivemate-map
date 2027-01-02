#!/usr/bin/env python3
"""timed_roads.py ROADS.osm.pbf MAP_REPO CORE.sqlite OUT.tsv

Roads that are shut to cars only at set times (school streets, bus gates, market streets), and turns that are banned
only at set times. The routing file leaves these roads out and keeps those turns banned all week, so an app that does
not know this file never uses them. An app that does may use one when it is certainly open as the car gets there.

CORE.sqlite is what export.py made from the same ROADS.osm.pbf: it says what the routing file has already.

Lines (tab separated):
  V  1  <days since 1970 of the build>
  P  way  dirs  flags  avoid  ms  cost  hours  nodes     a piece of road between two places where it can be joined or left
       dirs: 1 along the nodes, 2 back, 3 both. flags: d = when it is shut, a car whose trip starts or ends there may use it
       avoid: as in the routing file (2 toll, 8 unpaved). ms, cost: driving time, and the same for choosing the way
       nodes: "id,lat,lon" in millionths of a degree, then "id,lat,lon" as differences from the one before
  T  node  from  to  hours  lat  lon                     a turn from one road to another that is banned only at times
  B  node  from  to                                      a turn on to or off a timed road that is never allowed
  O  node  from  to                                      from this road, only that one may be taken here (0: none known)
       (node 0: wherever they meet)
hours: shut spans "/" open spans, each "days;from-to" joined by "+", in minutes of UK time. days: Mo=1 Tu=2 ... Su=64,
  128 = also on a bank holiday, 256 = not on a bank holiday. A third part, ";mmdd-mmdd", is the time of year.
  With open spans the road is shut outside them.
Anything that is not understood is left out here, and so stays shut.
Map data (c) OpenStreetMap contributors, ODbL 1.0.
"""
import datetime
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from pathlib import Path

DAYS = ["mo", "tu", "we", "th", "fr", "sa", "su"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
HOLIDAY, NOT_HOLIDAY = 128, 256
KEYS = ("access", "vehicle", "motor_vehicle", "motorcar")
NOT_FOR_US = {"no", "private", "permit", "permit_holder", "permit_holders", "residents", "customers", "agricultural", "forestry", "emergency",
              "bus", "psv", "taxi", "delivery", "loading", "military", "disabled", "destination", "use_sidepath", "discouraged"}
DAY = r"(?:mo|tu|we|th|fr|sa|su)"
LONG_DAYS = {"monday": "mo", "mon": "mo", "tuesday": "tu", "tue": "tu", "tues": "tu", "wednesday": "we", "wed": "we", "thursday": "th",
             "thu": "th", "thur": "th", "thurs": "th", "friday": "fr", "fri": "fr", "saturday": "sa", "sat": "sa", "sunday": "su", "sun": "su"}


def clock(text):
    m = re.fullmatch(r"(\d{1,2}):(\d\d)", text)
    if not m or int(m[1]) > 24 or int(m[2]) > 59 or int(m[1]) * 60 + int(m[2]) > 1440:
        return None
    return int(m[1]) * 60 + int(m[2])


def days_of(text):
    """"mo-fr,ph" as a mask, or None. School holidays say nothing here: the phone does not know them."""
    mask = 0
    for part in text.split(","):
        part = part.strip()
        if part == "ph":
            mask |= HOLIDAY
        elif part == "sh":
            return None   # only in school holidays: whether it is one is not known
        elif re.fullmatch(DAY, part):
            mask |= 1 << DAYS.index(part)
        elif m := re.fullmatch(rf"({DAY})\s*-\s*({DAY})", part):
            a, b = DAYS.index(m[1]), DAYS.index(m[2])
            for k in range(a, b + 1 if b >= a else b + 8):
                mask |= 1 << (k % 7)
        else:
            return None
    return mask


def season(text):
    """"mar 20-oct 31" or "apr-sep" as "0320-1031", or None."""
    m = re.fullmatch(r"([a-z]{3})\s*(\d{1,2})?\s*-\s*(?:([a-z]{3})\s*)?(\d{1,2})?", text)
    if not m or m[1] not in MONTHS or (m[3] and m[3] not in MONTHS) or bool(m[2]) != bool(m[4]) or not (m[3] or m[4]):
        return None
    a, b = MONTHS.index(m[1]) + 1, MONTHS.index(m[3] or m[1]) + 1
    first, last = int(m[2] or 1), int(m[4] or 31)
    if not (1 <= first <= 31 and 1 <= last <= 31):
        return None
    return f"{a:02d}{first:02d}-{b:02d}{last:02d}"


def spans(condition):
    """An opening-hours text as a list of "days;from-to[;mmdd-mmdd]", or None when any of it is not understood."""
    text = condition.strip().lower().replace("–", "-").strip()
    while text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    text = re.sub(r"[a-z]+", lambda m: LONG_DAYS.get(m[0], m[0]), text)
    text = re.sub(r"\s*-\s*", "-", text)
    text = re.sub(r"\s*,\s*", ",", text)
    if not re.search("|".join(MONTHS) + r"|\d{4}", text):  # "mo-sa 6-18" (with a month it would be a day of it)
        text = re.sub(r"(?<=[a-z] )(\d{1,2})-(\d{1,2})(?![\d:])", r"\1:00-\2:00", text)
    out, not_ph = [], False
    for rule in text.split(";"):
        rule = rule.strip()
        if not rule:
            continue
        if re.fullmatch(r"(sh|ph)(,(sh|ph))* off", rule):
            not_ph |= "ph" in rule
            continue   # in the school holidays it stays shut for us: the phone does not know when they are
        when = None
        if m := re.match(r"([a-z]{3}\s*\d{0,2}-(?:[a-z]{3})?\s*\d{0,2})(?:\s+|:\s*|$)", rule):
            if m[1][:3] in MONTHS:
                when = season(m[1].strip())
                if when is None:
                    return None
                rule = rule[m.end():].strip()
        # Comma-separated: more times for the days before, or more days with times of their own.
        mask, had = None, False
        while rule:
            m = re.match(rf"((?:{DAY}(?:-{DAY})?|ph|sh)(?:,(?:{DAY}(?:-{DAY})?|ph|sh))*)(?:\s+|$|(?=\d))", rule)
            if m:
                mask = days_of(m[1])
                if mask is None:
                    return None
                rule, had = rule[m.end():], False
                if not rule or not re.match(r"\d", rule):
                    if rule and not rule.startswith(","):
                        return None
                    out.append((mask, 0, 1440, when))
                    had, rule = True, rule.lstrip(",")
                    continue
            m = re.match(r"(\d{1,2}:\d\d)-(\d{1,2}:\d\d)(?:,\s*|\s+(?=[a-z])|$)", rule)
            if not m:
                return None
            a, b = clock(m[1]), clock(m[2])
            if a is None or b is None or a == b:
                return None
            out.append((127 if mask is None else mask, a, b, when))
            rule, had = rule[m.end():], True
        if when and not had:
            out.append((127, 0, 1440, when))
    if not out:
        return None
    return [f"{mask | (NOT_HOLIDAY if not_ph and not mask & HOLIDAY else 0)};{a}-{b}" + (f";{w}" if w else "") for mask, a, b, w in out]


def clauses(value):
    """("no", "mo-fr 08:00-09:00") for each clause; None when it is not written as clauses."""
    out = []
    for c in re.split(r";(?![^()]*\))", value):
        if not c.strip():
            continue
        word, at, condition = c.partition("@")
        if not at:
            # "no @ mo-fr 08:00-09:00; 15:00-16:00" without brackets: more of the clause before.
            if not out:
                return None
            out[-1] = (out[-1][0], out[-1][1] + ";" + c.strip())
            continue
        out.append((word.strip().strip("(").lower(), condition.strip()))
    return out


def hours_of(tags, concerns, base_open):
    """What the conditional tags in `tags` ({key: value}, all about one direction) make of the road: (shut, open, ends)
    or None when it is not understood."""
    shut, opened, ends = [], [], True
    for key, value in tags.items():
        if not concerns(key, value) and base_open:
            continue
        parts = clauses(value)
        if parts is None or ":lanes" in key:
            return None
        for word, condition in parts:
            pieces = [p.strip(" ()") for p in re.split(r"\s+and\s+", condition.strip("() "), flags=re.I)]
            timed = [s for s in map(spans, pieces) if s]
            if word in ("yes", "permissive", "designated"):
                # Only a permission for everybody counts, and only on a road that is otherwise shut.
                if not base_open and len(pieces) == 1 and timed:
                    opened += timed[0]
                continue
            if word not in NOT_FOR_US:
                return None
            if not timed:
                # Said to concern only some kinds of vehicle or driver, or not understood.
                if not concerns(key, f"{word} @ ({condition.strip('() ')})"):
                    continue
                return None
            # "at these times AND ...": shut for all of that time, which is the safe side.
            shut += timed[0]
            ends &= word == "destination"
    if not base_open and not opened:
        return None
    return (sorted(set(shut)), sorted(set(opened)), ends and bool(shut) and base_open) if shut or opened else None


def text_of(hours):
    return "+".join(hours[0]) + ("/" + "+".join(hours[1]) if hours[1] else "")


def main(pbf, map_repo, core_path, out):
    sys.path[:0] = [str(Path(map_repo) / "tools"), str(Path(map_repo) / "tools/routing_core")]
    import osmium
    import build_uk_roads as roads
    import export

    today = datetime.date.today().timetuple()[:3]
    stats = Counter()
    ways = {}       # id -> (tags without the conditional ones, refs, {direction: hours})
    turns = []

    def conditional(tags):
        """{direction: {key: value}} of the conditional tags about cars."""
        found = {"F": {}, "R": {}}
        for key, value in tags.items():
            parts = key.split(":")
            if parts[-1] != "conditional" or parts[0] not in KEYS:
                continue
            for d, side in (("F", "forward"), ("R", "backward")):
                if side in parts or not {"forward", "backward"} & set(parts):
                    found[d][key] = value
        return found

    class Read(osmium.SimpleHandler):
        def way(self, w):
            if w.tags.get("highway") not in roads.DRIVABLE or not any(t.k.endswith(":conditional") for t in w.tags):
                return
            tags = dict(w.tags)
            for key in [k for k in tags if k.endswith(":conditional")]:
                left = export.without_ended(tags[key], today)
                if left is None or export.weather_only(left):
                    del tags[key]
                else:
                    tags[key] = left
            about = conditional(tags)
            oneway = tags.get("oneway:conditional")
            if not about["F"] and not about["R"] and not oneway:
                return
            plain = {k: v for k, v in tags.items() if not k.endswith(":conditional")}
            if tags.get("service") == "emergency_access" or tags.get("area") == "yes" or export.private_road(plain):
                stats["private, or not a road"] += 1
                return
            base = roads.access(plain) is True
            if base:
                run = {"B": {"F", "R"}, "F": {"F"}, "R": {"R"}, None: set()}[roads.direction(plain)]
                run -= {d for d, side in (("F", ":forward"), ("R", ":backward")) if roads.access(plain, side) is not True}
                shut_now = run & roads.closed_directions(tags)
            else:
                run = shut_now = {"B": {"F", "R"}, "F": {"F"}, "R": {"R"}, None: set()}[roads.direction(plain)]
            hours = {}
            for d in shut_now:
                h = hours_of(about[d], roads.concerns_cars, base)
                # "One way at these times": shut the other way then. The way that stays open is only left out with it.
                if oneway:
                    c = clauses(oneway)
                    way_on = {"yes": "F", "-1": "R", "reverse": "R"}
                    if not c or len(c) != 1 or c[0][0] not in way_on or not base or (h is None and about[d]):
                        continue
                    t = spans(c[0][1])
                    if t is None:
                        continue
                    was = h or ([], [], False)
                    h = (was[0], was[1], was[2]) if way_on[c[0][0]] == d else (sorted(set(was[0] + t)), was[1], False)
                if h is None:
                    if not base:
                        continue
                    # Times that are not understood ("no @ 2026 Oct 2-2027 Jan 25"): shut at all times, as it is in the core. But it is
                    # there to be seen: a driver who counts the ways out of a roundabout counts it too.
                    h = (["127;0-1440"], [], False)
                    stats["times not understood: always shut"] += 1
                hours[d] = h
            if not shut_now:
                return
            if not hours:
                stats["times not understood"] += 1
                return
            try:
                refs = [(n.ref, n.location.lat, n.location.lon) for n in w.nodes]
            except (ValueError, RuntimeError):
                return
            if not base:
                plain = {k: v for k, v in plain.items() if k.split(":")[0] not in KEYS}
            ways[w.id] = (plain, refs, hours)
            stats["roads"] += 1
            stats["open only at times" if not base else "shut at times"] += 1

        def relation(self, r):
            if r.tags.get("type") == "restriction":
                turns.append((dict(r.tags), [(m.role, m.type, m.ref) for m in r.members]))

    Read().apply_file(pbf, locations=True, idx="flex_mem")
    core = sqlite3.connect(f"file:{core_path}?mode=ro", uri=True)
    named = {n for _, refs, _ in ways.values() for n, _, _ in refs}
    lists = list(named)

    def among(sql, ids):
        found = set()
        for i in range(0, len(ids), 900):
            part = ids[i:i + 900]
            found.update(x for x, in core.execute(sql.format(",".join("?" * len(part))), part))
        return found

    in_core = among("SELECT id FROM nodes WHERE id IN ({})", lists)
    barred = among("SELECT id FROM blocked WHERE id IN ({})", lists) | among("SELECT id FROM gated WHERE id IN ({})", lists)

    # Turns with a time of their own, where both roads are in the routing file. One ban only, and nothing else between the two.
    def kind_of(tags):
        return tags.get("restriction:motorcar") or tags.get("restriction:motor_vehicle") or tags.get("restriction")

    def member(members, role, kind):
        return [ref for r, t, ref in members if r == role and t == kind]

    timed_turns, lines = {}, []
    always = set()
    for tags, members in turns:
        if set(tags.get("except", "").split(";")) & {"motorcar", "motor_vehicle"}:
            continue
        frm, to, via, through = (member(members, *m) for m in (("from", "w"), ("to", "w"), ("via", "n"), ("via", "w")))
        when = [(k, v) for k, v in tags.items() if k in ("restriction:conditional", "restriction:motorcar:conditional", "restriction:motor_vehicle:conditional")]
        kind = kind_of(tags)
        if kind is None and len(when) == 1 and len(frm) == len(to) == len(via) == 1 and not through and frm != to:
            c = clauses(when[0][1])
            t = spans(c[0][1]) if c and len(c) == 1 and re.fullmatch("no_(left|right)_turn|no_straight_on", c[0][0]) else None
            if t:
                timed_turns[via[0], frm[0], to[0]] = t
                continue
            stats["timed turns not understood"] += 1
        if kind is None and not when:
            continue   # a rule for other vehicles
        # Everything else holds all week, on the safe side.
        kind = kind or "no_"
        for f in frm:
            for v in through[:1] if through else via or [0]:
                node, first = (0, v) if through else (v, None)
                if kind.startswith("only_"):
                    for t in ([first] if first else to) or [0]:
                        lines.append(("O", node, f, t))
                else:
                    for t in ([first] if first else to) or [0]:
                        lines.append(("B", node, f, t))
                        always.add((node, f, t))
    for (via, f, t), hours in list(timed_turns.items()):
        others = [l for l in lines if l[1] in (0, via) and l[2] == f]
        if others or f in ways or t in ways:
            del timed_turns[via, f, t]
            lines.append(("B", via, f, t))
            stats["timed turns with another rule there"] += 1
    known = {w for w, in core.execute("SELECT way FROM wayinfo")}
    timed_turns = {k: v for k, v in timed_turns.items() if k[1] in known and k[2] in known}
    stats["timed turns"] = len(timed_turns)

    places = {}

    class Places(osmium.SimpleHandler):
        def node(self, n):
            if n.id in wanted:
                places[n.id] = (round(n.location.lat * 1e6), round(n.location.lon * 1e6))

    wanted = {k[0] for k in timed_turns}
    if wanted:
        Places().apply_file(pbf)

    # Only the rules that touch a timed road, or a place where one is joined.
    lines = sorted({l for l in lines if l[2] in ways or l[3] in ways or l[1] in named})

    # The same builder as the routing file, for the same speeds and times.
    with tempfile.TemporaryDirectory() as folder:
        made = roads.Builder(Path(folder) / "t.sqlite")
        for way, (tags, refs, hours) in ways.items():
            made.way(way, tags, refs)
        made.flush()
        seconds = {(w, a, b): (m, s) for w, a, b, m, s in made.db.execute("SELECT way,src,dst,metres,seconds FROM edges")}
        made.db.close()

    count = Counter(n for _, refs, _ in ways.values() for n in {r[0] for r in refs})
    pieces = 0
    unpaved = {"unpaved", "gravel", "fine_gravel", "compacted", "dirt", "earth", "ground", "grass", "sand", "mud", "pebblestone"}
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"V\t1\t{(datetime.date.today() - datetime.date(1970, 1, 1)).days}\n")
        for way in sorted(ways):
            tags, refs, hours = ways[way]
            avoid = (2 if tags.get("toll") == "yes" else 0) | (8 if tags.get("surface", "") in unpaved else 0)
            slow = 15.0 if tags["highway"] == "service" else 10.0 if tags["highway"] == "living_street" else 0.0
            bus_street = "designated" in (tags.get("bus"), tags.get("psv"))
            part, run = [refs[0]], []
            for r in refs[1:]:
                if r[0] == part[-1][0]:
                    continue
                part.append(r)
                if r[0] in in_core or r[0] in barred or count[r[0]] > 1 or r[0] == refs[-1][0] or any(r[0] == p[0] for p in part[:-1]):
                    run.append(part)
                    part = [r]
            groups = {}
            for d, h in hours.items():
                groups.setdefault((text_of(h), h[2]), set()).add(d)
            for part in run:
                for (text, ends), sides in sorted(groups.items()):
                    dirs = metres = real = 0
                    for d, bit in (("F", 1), ("R", 2)):
                        steps = [(a[0], b[0]) if d == "F" else (b[0], a[0]) for a, b in zip(part, part[1:])]
                        if d in sides and all((way, *s) in seconds for s in steps):
                            dirs |= bit
                            metres, real = map(sum, zip(*(seconds[way, *s] for s in steps)))
                    if not dirs:
                        continue
                    cost = max(real, metres * 3.6 / slow if slow else 0) * (10 if bus_street else 1)
                    nodes, last = [], (0, 0)
                    for n, lat, lon in part:
                        at = (round(lat * 1e6), round(lon * 1e6))
                        nodes.append(f"{n if n not in barred else -n},{at[0] - last[0]},{at[1] - last[1]}")
                        last = at
                    f.write(f"P\t{way}\t{dirs}\t{'d' if ends else ''}\t{avoid}\t{round(real * 1000)}\t{round(cost * 1000)}\t{text}\t{' '.join(nodes)}\n")
                    pieces += 1
        for (via, a, b), hours in sorted(timed_turns.items()):
            f.write(f"T\t{via}\t{a}\t{b}\t{'+'.join(hours)}\t{places[via][0]}\t{places[via][1]}\n")
        for l in lines:
            f.write("\t".join(map(str, l)) + "\n")
    stats["pieces"] = pieces
    print(dict(stats))


if __name__ == "__main__":
    main(*sys.argv[1:5])
