#!/usr/bin/env python3
"""export.py ROADS.osm.pbf MAP_REPO OUT.sqlite [EXTRAS.osm.pbf]   (EXTRAS: places and enforcement relations only)

The road graph for the long-distance core, made by the map repository's own builder, so access, barriers, one-way
and turn rules are the same as in the road packs. Adds one table of per-road facts the search needs, and writes
OUT.sqlite.ways: the road names, lanes, limits, signals and crossings the app's guidance needs, the enforcement
relations (average-speed zones), where motorway carriageways end (for merge or lane gain), and a place index of towns,
villages and streets for search when no road pack is installed (see CoreWays.java, format DMWAYS02)."""
import datetime
import re
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

GUIDANCE_KEYS = ("highway", "junction", "name", "ref", "access:conditional")
GUIDANCE_PREFIXES = ("destination", "lanes", "turn:lanes", "maxspeed", "oneway")
NOT_EXITS = ("driveway", "parking_aisle", "emergency_access")  # nobody counts these as an exit of a roundabout
ROADSIDE_KEYS = ("highway", "crossing", "crossing:signals", "crossing_ref", "traffic_calming", "direction",
                 "traffic_signals:direction")


def guidance(tags):
    kept = {k: v for k, v in tags.items() if k in GUIDANCE_KEYS or k.startswith(GUIDANCE_PREFIXES)}
    if tags.get("service") in NOT_EXITS:
        kept["service"] = tags["service"]
    return kept


def weather_only(condition):
    """Whether every part of a conditional tag depends on the weather ("no @ snow")."""
    parts = [p.split("@") for p in condition.split(";") if p.strip()]
    return bool(parts) and all(len(p) == 2 and p[1].strip(" ()").lower() in ("snow", "ice", "flood", "flooding", "wet")
                               for p in parts)


MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}
DATE = re.compile(r"(20\d\d)(?:\s+(%s)[a-z]*(?:\s+(\d{1,2}))?)?(?!\d)" % "|".join(MONTHS))


def ended(condition, today):
    """Whether a dated condition ("2024 Mar 15 21:00-00:00; 2024 Mar 16 - 2024 Mar 17") is wholly in the past. False
    whenever that is not certain: a part with no year comes round again, "2024+" has no end, and a range whose end has
    no year may run into the next one."""
    text = condition.strip().strip("()")
    if "+" in text or not text:
        return False
    for part in filter(str.strip, text.split(";")):
        dates = list(DATE.finditer(part))
        if not dates:
            return False
        tail = part[dates[-1].end():]
        if re.search("|".join(MONTHS) + r"|week|easter", tail, re.I):
            last = (int(dates[-1][1]) + 1, 12, 31)
        else:
            last = max((int(d[1]), MONTHS.get(d[2], 12), int(d[3] or 31)) for d in dates)
        if last >= today:
            return False
    return True


def without_ended(value, today):
    """A conditional tag without its clauses that are over ("no @ (2024 Mar 15 - 2024 Mar 18)"), or None if none is
    left. Mappers seldom take a closure for roadworks off again, and it had kept part of the M25 shut for years."""
    clauses = [c for c in re.split(r";(?![^()]*\))", value) if c.strip()]
    kept = [c for c in clauses if "@" not in c or not ended(c.partition("@")[2], today)]
    return value if len(kept) == len(clauses) else ";".join(kept) or None


def duration_seconds(text):
    """An OpenStreetMap duration ("45", "1:30", "01:30:00") in seconds, or None."""
    try:
        parts = [int(p) for p in text.strip().split(":")]
    except ValueError:
        return None
    if len(parts) == 1:
        return parts[0] * 60
    return parts[0] * 3600 + parts[1] * 60 + (parts[2] if len(parts) == 3 else 0) if len(parts) <= 3 else None


def ferry_factor(tags, refs):
    """The crossing time over the time at the builder's 10 km/h: from the mapped duration when it gives a believable
    speed, otherwise a short river crossing at 10 km/h and anything longer at 30 km/h."""
    metres = sum(math.hypot((a[1] - b[1]) * 111200, (a[2] - b[2]) * 111320 * math.cos(math.radians(a[1])))
                 for a, b in zip(refs, refs[1:]))
    seconds = duration_seconds(tags.get("duration", ""))
    speed = metres * 3.6 / seconds if seconds else 0
    if not 3 <= speed <= 70:
        speed = 10 if metres < 2000 else 30
    return 10 / speed


def seasonal_ferry(tags):
    """A crossing that runs only part of the year is used only when there is no other way."""
    return tags.get("route") == "ferry" and (tags.get("seasonal") not in (None, "no")
                                             or "winter only" in tags.get("name", "").lower()
                                             or "summer only" in tags.get("name", "").lower())


ACCESS_KEYS = ("access", "vehicle", "motor_vehicle", "motorcar")


SHUT_ONE_WAY = [["no"], ["agricultural"], ["forestry"], ["bus"], ["psv"], ["emergency"]]


def beside(position, places, metres=200):
    """True when a (lat, lon) is within `metres` of any of the places."""
    lat, lon = position
    across = 111200 * math.cos(math.radians(lat))
    return any(math.hypot((a - lat) * 111200, (b - lon) * across) <= metres for a, b in places)


def corrections(path=Path(__file__).with_name("corrections.tsv")):
    """{way: [(tag, what it says now, what it should say)]}"""
    found = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            way, tag, now, right = line.split("\t")[:4]
            found.setdefault(int(way), []).append((tag, now, right))
    return found


def corrected(tags, mends):
    """The tags of a road put right, but only where the map still says what was wrong."""
    for tag, now, right in mends:
        if tags.get(tag, "") == now:
            tags[tag] = right
    return tags


FAST = ("50 mph", "60 mph", "70 mph")
MAIN = ("motorway", "trunk", "primary")


def taken_out_of_use(tags):
    """One side of a main road that is closed for works. The map keeps its number and its old limit."""
    return bool(tags.get("ref")) and tags.get("maxspeed") in FAST and (
        tags.get("highway") == "construction" or (tags.get("highway") in MAIN and tags.get("access") == "no"))


def metres_off(p, a, b):
    """From a (lat, lon) to the line between two others."""
    across = math.cos(math.radians(p[0]))
    ax, ay, bx, by = (a[1] - p[1]) * across, a[0] - p[0], (b[1] - p[1]) * across, b[0] - p[0]
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    f = 0 if length == 0 else max(0, min(1, -(ax * dx + ay * dy) / length))
    return math.hypot(ax + f * dx, ay + f * dy) * 111320


class Roadworks:
    """Where a side of a main road is closed, the other takes both directions past it, at 40 or 50: but the map goes on giving the
    usual 70 (the A5 at Hints for three years). No limit is shown there: nobody knows it but the signs."""

    def __init__(self):
        self.shut, self.open = {}, {}

    @staticmethod
    def square(p):
        return round(p[0] * 500), round(p[1] * 300)

    def way(self, number, tags, points):
        """Every road, with its points as (lat, lon)."""
        if taken_out_of_use(tags):
            for a, b in zip(points, points[1:]):
                steps = max(1, int(metres_off(a, b, b) / 100))
                for k in range(steps + 1):
                    at = (a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps)
                    self.shut.setdefault(self.square(at), set()).add((tags["ref"], a, b))
        elif tags.get("ref") and tags.get("maxspeed") in FAST and tags.get("highway", "").removesuffix("_link") in MAIN:
            self.open[number] = (set(tags["ref"].split(";")), points)

    def past(self):
        """The open roads that run beside a closed side of the same road for at least half their length."""
        found = set()
        for number, (refs, points) in self.open.items():
            near = 0
            for a, b in zip(points, points[1:]):
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                x, y = self.square(mid)
                near += any(ref in refs and metres_off(mid, c, d) < 40
                            for i in (-1, 0, 1) for j in (-1, 0, 1) for ref, c, d in self.shut.get((x + i, y + j), ()))
            if near and near * 2 >= len(points) - 1:
                found.add(number)
        return found


def temporary(tags):
    """A road that is only there while another is being built, by the mapper's own note."""
    note = tags.get("note", "").lower()
    return "temporary" in note and "construction" in note


def snow_gate(tags):
    return tags.get("type") == "snow" or tags.get("note", "").strip().lower() == "snow gate"


def public_track(tags):
    """A surfaced "track" that the map marks as a public road (some county roads are drawn this way)."""
    return (tags.get("highway") == "track" and tags.get("tracktype") == "grade1"
            and (bool(tags.get("highway_authority_ref"))
                 or tags.get("designation", "").startswith("unclassified")))


def private_road(tags):
    """A road a car may use to reach a place on it, but never to pass through: private, customers, permit holders
    or "access only" (destination), which the law likewise forbids as a short cut.
    Driveways and car-park aisles are left out: the road outside them is close enough."""
    if tags.get("highway") is None or tags.get("service") in ("driveway", "parking_aisle", "drive-through"):
        return False
    value = None
    for key in ACCESS_KEYS:   # the most specific one decides
        value = tags.get(key, value)
    parts = {p.strip() for p in (value or "").split(";")}
    return bool(parts & {"private", "customers", "permit", "destination"}) and "no" not in parts


def height_metres(text):
    """A height limit in metres from "2.1", "2.1 m" or 6'6", or None when it is not a plain height."""
    text = (text or "").strip()
    feet = re.fullmatch(r"(\d+)\s*'\s*(?:(\d+)\s*\")?", text)
    if feet:
        return int(feet[1]) * 0.3048 + int(feet[2] or 0) * 0.0254
    metres = re.fullmatch(r"(\d+(?:\.\d+)?)\s*m?", text)
    return float(metres[1]) if metres else None


def car_passes(tags):
    """A barrier on a road that a car drives through: a height bar it fits under (2 m or more, or no height given),
    or a kerb that is dropped. One that also carries an access ban stays shut."""
    if any(tags.get(key) not in (None, "yes", "permissive", "destination") for key in ACCESS_KEYS):
        return False
    if tags.get("barrier") == "height_restrictor":
        height = height_metres(tags.get("maxheight"))
        return height is None or height >= 2.0
    return tags.get("barrier") == "kerb" and tags.get("kerb") in ("lowered", "flush", "no")


def owners_road(tags):
    """A private road proper (private, customers, permit), as against one signed "access only": the core leaves or
    reaches a place through one only when there is no access-only or public way."""
    value = None
    for key in ACCESS_KEYS:
        value = tags.get(key, value)
    return private_road(tags) and bool({p.strip() for p in (value or "").split(";")} & {"private", "customers", "permit"})


PLACE_CELL = 50000   # place index cell, in micro-degrees (0.05 degrees, about 5.5 km north-south)


def lanes_number(value):
    """A lane count read as the app reads it (org.json optInt): "3" and "3.0" are 3, anything else 0."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return int(number) if math.isfinite(number) and abs(number) < 2 ** 31 else 0


def place_cell(lat_e6, lon_e6):
    return ((lat_e6 + 90_000_000) // PLACE_CELL) << 32 | ((lon_e6 + 180_000_000) // PLACE_CELL)


def write_ways(path, source_sha, ways, nodes, relations=(), motorway_ends=None, places=()):
    """ways and nodes: {id: tags}; relations: [id, tags, [[role, type, ref], ...]] enforcement rows; motorway_ends:
    {node id: (lanes, way id & 0x7fffffff)} with (0, -1) where two carriageways end; places: [name, lat_e6, lon_e6,
    kind] rows. The layout is described in CoreWays.java."""
    motorway_ends = motorway_ends or {}
    sets, texts = {}, []

    def set_of(tags):
        text = json.dumps(tags, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        if text not in sets:
            sets[text] = len(texts)
            texts.append(text)
        return sets[text]

    tables = [(sorted(table), [set_of(table[i]) for i in sorted(table)]) for table in (ways, nodes)]
    starts = [0]
    for text in texts:
        starts.append(starts[-1] + len(text))
    def blob(rows):
        texts = [json.dumps(r, separators=(",", ":"), ensure_ascii=False).encode() for r in rows]
        offsets = [0]
        for t in texts:
            offsets.append(offsets[-1] + len(t))
        return struct.pack("<%di" % len(offsets), *offsets) + b"".join(texts)

    relations = sorted(relations, key=lambda r: r[0])
    pairs = sorted({(ref, i) for i, r in enumerate(relations) for role, kind, ref in r[2] if kind == "n"})
    ends = sorted(motorway_ends.items())
    places = sorted(places, key=lambda p: (place_cell(p[1], p[2]), p[0], p[1], p[2]))
    cells = []
    for i, p in enumerate(places):
        c = place_cell(p[1], p[2])
        if not cells or cells[-1][0] != c:
            cells.append((c, i))
    with open(path, "wb") as out:
        out.write(b"DMWAYS02" + source_sha.encode())
        out.write(struct.pack("<8i", len(ways), len(nodes), len(texts), len(relations), len(pairs), len(ends),
                              len(places), len(cells)))
        for ids, numbers in tables:
            out.write(struct.pack("<%dq" % len(ids), *ids))
            out.write(struct.pack("<%di" % len(ids), *numbers))
        out.write(struct.pack("<%di" % len(starts), *starts))
        for text in texts:
            out.write(text)
        out.write(blob(relations))
        out.write(struct.pack("<%dq" % len(pairs), *[p[0] for p in pairs]))
        out.write(struct.pack("<%di" % len(pairs), *[p[1] for p in pairs]))
        out.write(struct.pack("<%dq" % len(ends), *[e[0] for e in ends]))
        out.write(struct.pack("<%di" % len(ends), *[e[1][0] for e in ends]))
        out.write(struct.pack("<%di" % len(ends), *[e[1][1] for e in ends]))
        out.write(struct.pack("<%dq" % len(cells), *[c[0] for c in cells]))
        out.write(struct.pack("<%di" % (len(cells) + 1), *([c[1] for c in cells] + [len(places)])))
        out.write(blob(places))


def main(pbf, map_repo, out, extras=None):
    sys.path.insert(0, str(Path(map_repo) / "tools"))
    import osmium
    import build_uk_roads as roads

    # RoutePreferences.unpaved and RoadUsePenalty, as the app reads the same tags.
    unpaved = set("unpaved gravel fine_gravel compacted dirt earth ground grass grass_paver sand mud pebblestone "
                  "woodchips rock rocks clay".split())
    closed = set("no private agricultural forestry delivery customers destination_only".split())
    info = []
    way_tags, roadside = {}, {}
    enforcement = []       # [id, tags, members] of every enforcement relation (average-speed zones and cameras)
    motorway_ends = {}     # node -> (lanes, way & 0x7fffffff) of motorway carriageways ending there; (0, -1) if two
    places, streets = [], {}   # towns and villages; one street row per name in each 0.005 degree square

    def bus_street(tags):
        if "designated" not in (tags.get("bus"), tags.get("psv")):
            return False
        for key in ("motorcar", "motor_vehicle", "vehicle", "access"):
            if tags.get(key):
                return tags[key] in closed
        return False

    # Police checkpoints at the ferry ports and the road openings in flood walls stay open to traffic.
    roads.PASSABLE.update({"checkpoint", "coupure"})
    # Car ferries that carry no "cars allowed" tag in the map (checked by name, not guessed from the data).
    car_ferries = {481313220: "Larne - Cairnryan", 33875625: "Sconser - Raasay", 165022552: "Oban - Coll - Tiree",
                   439911852: "Oban - Castlebay",
                   # Shetland Islands Council timetables, checked 14 Dec 2026 (https://www.shetland.gov.uk/ferries).
                   23485800: "Toft - Ulsta", 23487296: "Gutcher - Belmont", 23498126: "Fetlar - Hamars Ness",
                   173387870: "Laxo - Symbister"}
    # An untagged gate is opened by whoever drives it (as on Raasay). The core uses a road behind one only when there
    # is no other way, so these gates are kept apart from the other barriers.
    gates = {}      # node -> (lat, lon)
    piers = []      # the ends of the car ferries
    ferry_times = []   # (way, how many times longer the real crossing takes than the builder's 10 km/h)

    mends, works = corrections(), Roadworks()

    today = datetime.date.today().timetuple()[:3]

    class Relations(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.found, self.wanted = {}, set()

        def relation(self, r):
            if r.tags.get("type") != "restriction":
                return
            members = [(m.role, m.type, m.ref) for m in r.members]
            self.wanted.update(ref for role, kind, ref in members if kind == "w" and role in ("from", "to"))

    relations = Relations()
    relations.apply_file(pbf)
    ends = {}   # nodes of the roads named by turn rules

    Path(out).unlink(missing_ok=True)
    builder = roads.Builder(out)
    # Turn rules through connecting roads are kept whole: the core follows the full path, so the builder's one-junction
    # approximations are not wanted. For "only" rules its first-junction rule is exact and stays.
    builder.SHORT_CONNECTOR_METRES = -1

    class Reader(osmium.SimpleHandler):
        def node(self, n):
            if n.tags.get("place") in roads.PLACES and n.tags.get("name"):
                places.append([roads.road_name(n.tags["name"]), round(n.location.lat * 1e6),
                               round(n.location.lon * 1e6), n.tags["place"]])
            if n.tags.get("highway") in ("traffic_signals", "crossing", "speed_camera", "mini_roundabout") or "traffic_calming" in n.tags:
                roadside[n.id] = {k: n.tags.get(k) for k in ROADSIDE_KEYS if k in n.tags}
            barrier = n.tags.get("barrier")
            if barrier and snow_gate(n.tags):
                return   # shut only when the road is snowed up, like the weather closures on roads
            if barrier and car_passes(n.tags):
                return
            if barrier in ("gate", "lift_gate", "swing_gate", "sliding_gate", "yes") and not any(
                    k in n.tags for k in ("access", "vehicle", "motor_vehicle", "motorcar", "locked")):
                gates[n.id] = (n.location.lat, n.location.lon)
            elif barrier:
                builder.node(n.id, n.location.lat, n.location.lon, dict(n.tags))

        def way(self, w):
            if w.tags.get("highway") == "construction" and taken_out_of_use(w.tags):
                works.way(w.id, dict(w.tags), [(n.location.lat, n.location.lon) for n in w.nodes if n.location.valid()])
            if w.tags.get("highway") not in roads.DRIVABLE and w.tags.get("route") != "ferry" \
                    and not public_track(w.tags):
                return
            try:
                refs = [(n.ref, n.location.lat, n.location.lon) for n in w.nodes]
            except (ValueError, RuntimeError):
                return
            tags = corrected(dict(w.tags), mends.get(w.id, ()))
            works.way(w.id, tags, [(lat, lon) for _, lat, lon in refs])
            # As the road packs (DmTileEngine.junctionDetails): the last point of each motorway carriageway and its
            # lane count, which tells a merge from a lane gain where a slip road joins.
            if tags.get("highway") == "motorway" and len(refs) > 1:
                end, entry = refs[-1][0], (lanes_number(tags.get("lanes")), w.id & 0x7fffffff)
                motorway_ends[end] = (0, -1) if end in motorway_ends else entry
            if tags.get("name") and tags.get("highway"):
                mid = refs[len(refs) // 2]
                lat, lon = round(mid[1] * 1e6), round(mid[2] * 1e6)
                streets.setdefault((tags["name"], lat // 5000, lon // 5000), [tags["name"], lat, lon, "street"])
            if tags.get("service") == "emergency_access":
                return
            if public_track(tags):
                tags["highway"], tags["maxspeed"] = "unclassified", "15 mph"
            if tags.get("oneway") == "alternating":
                tags["oneway"] = "no"   # single-file traffic under lights: two-way (Highland trunk roads)
            if w.id in car_ferries:
                tags["motorcar"] = "yes"
            if w.id in relations.wanted:
                ends[w.id] = {ref for ref, _, _ in refs}
            before = builder.stats["ways"]
            if tags.get("junction") in ("roundabout", "circular", "teardrop"):
                rings[w.id] = 1
            elif tags.get("highway", "").endswith("_link"):
                rings[w.id] = 2
            if tags.get("ref"):
                road_numbers[w.id] = tags["ref"]
            way_tags[w.id] = guidance(tags)
            if temporary(tags):
                way_tags[w.id].pop("maxspeed", None)
            if public_track(w.tags):   # 15 mph is our guess at its pace, never a limit to show
                way_tags[w.id].pop("maxspeed")
                if w.tags.get("maxspeed"):
                    way_tags[w.id]["maxspeed"] = w.tags["maxspeed"]
            for key in [k for k in tags if k.endswith(":conditional")]:
                left = without_ended(tags[key], today)
                if left is None:
                    del tags[key]
                else:
                    tags[key] = left
            # A road closed only in bad weather is open on an ordinary day.
            for key in [k for k in tags if k.endswith(":conditional") and weather_only(tags[k])]:
                del tags[key]
            private = private_road(tags)
            owners = owners_road(tags)
            if private:
                # Opened to reach a place on it, but not in a direction that is signed shut.
                for side in (":forward", ":backward"):
                    if [tags[key + side] for key in ACCESS_KEYS if key + side in tags][-1:] in SHUT_ONE_WAY:
                        tags["motorcar" + side] = "no"
                for key in ACCESS_KEYS:
                    tags.pop(key, None)
                tags["motorcar"] = "yes"
            builder.way(w.id, tags, refs)
            if builder.stats["ways"] == before:
                return
            if tags.get("route") != "ferry" and roads.direction(tags) == "R":
                reverse_ways.append(w.id)   # one-way against the drawing order (oneway=-1): build_core needs to know
            highway = tags.get("highway")
            if highway is None:
                ferry_times.append((w.id, ferry_factor(tags, refs)))
                piers.extend((refs[end][1], refs[end][2]) for end in (0, -1))
            avoid = (1 if highway in ("motorway", "motorway_link") else 0) | (2 if tags.get("toll") == "yes" else 0) \
                | (4 if tags.get("route") == "ferry" else 0) \
                | (8 if any(s.strip() in unpaved for s in tags.get("surface", "").lower().split(";"))
                   or tags.get("tracktype") in ("grade2", "grade3", "grade4", "grade5") else 0) | (32 if private else 0) | (64 if owners else 0)
            slow = 15.0 if highway == "service" else 10.0 if highway == "living_street" else 0.0
            # Bus streets, and roads signed "access only", are for getting to a place on them, not for cutting through.
            through = not bus_street(tags) and not seasonal_ferry(tags) and "destination" not in (
                tags.get(k) for k in ("access", "vehicle", "motor_vehicle", "motorcar"))
            info.append((w.id, avoid, slow, 1.0 if through else 10.0))

        def relation(self, r):
            if r.tags.get("type") == "enforcement" and len(r.members) <= 1000:
                enforcement.append([r.id, dict(r.tags), [[m.role, m.type, m.ref] for m in r.members]])
            if r.tags.get("type") != "restriction":
                return
            for tags, members in repaired(dict(r.tags), [(m.role, m.type, m.ref) for m in r.members]):
                builder.turn(tags, members)

    # "Only straight on" with no road named to go on to: the same as banning the other directions.
    others = {"only_straight_on": ("no_left_turn", "no_right_turn"), "only_left_turn": ("no_right_turn", "no_straight_on"),
              "only_right_turn": ("no_left_turn", "no_straight_on")}

    def repaired(tags, members):
        """Badly drawn turn rules, which would otherwise close the whole road they start on (part of the A6 was lost
        this way): several "from" or "to" roads mean each pair; a missing "via" is where the two roads meet; a rule that
        names no road to start from, or neither where it applies nor where it leads, cannot be applied to any turn."""
        froms = [m for m in members if m[0] == "from" and m[1] == "w"]
        tos = [m for m in members if m[0] == "to" and m[1] == "w"]
        vias = [m for m in members if m[0] == "via"]
        if not froms or not (tos or vias):
            return
        # Read as the builder reads it.
        kind = tags.get("restriction:motorcar") or tags.get("restriction:motor_vehicle") or tags.get("restriction")
        if not tos and kind not in others and kind not in ("no_left_turn", "no_right_turn", "no_straight_on", "no_u_turn"):
            return   # it does not say where to, and its name does not either
        if not tos and tags.get("restriction") in others and [m[1] for m in vias] == ["n"]:
            for kind in others[tags["restriction"]]:
                for f in froms:
                    yield dict(tags, restriction=kind), [f] + vias
            return
        for f in froms:
            for t in tos or [None]:
                via = vias
                if not vias and f and t:
                    if f[2] == t[2]:
                        continue   # "no U-turn" on one road, which the core refuses everywhere anyway
                    shared = ends.get(f[2], set()) & ends.get(t[2], set())
                    if not shared:
                        continue   # the roads do not meet: there is no turn to ban
                    # Where they meet more than once it does not say at which: it holds at each.
                    for node in sorted(shared):
                        yield tags, [f, t, ("via", "n", node)]
                    continue
                yield tags, [m for m in (f, t) if m] + via

    rings, road_numbers = {}, {}   # roundabouts (1), slip roads (2) and road numbers, for the rules about turning round
    reverse_ways = []              # ways drawn against their one-way direction (oneway=-1)
    Reader().apply_file(pbf, locations=True, idx="flex_mem")
    if extras:
        # Places and enforcement relations from their own extract, so the routing input stays the original roads.
        class Extras(osmium.SimpleHandler):
            def node(self, n):
                if n.tags.get("place") in roads.PLACES and n.tags.get("name"):
                    places.append([roads.road_name(n.tags["name"]), round(n.location.lat * 1e6),
                                   round(n.location.lon * 1e6), n.tags["place"]])

            def relation(self, r):
                if r.tags.get("type") == "enforcement" and len(r.members) <= 1000:
                    enforcement.append([r.id, dict(r.tags), [[m.role, m.type, m.ref] for m in r.members]])
        seen_places = {(p[0], p[1], p[2]) for p in places}
        seen_relations = {e[0] for e in enforcement}
        before_places, before_relations = len(places), len(enforcement)
        Extras().apply_file(extras, locations=True, idx="flex_mem")
        places[before_places:] = [p for p in places[before_places:] if (p[0], p[1], p[2]) not in seen_places]
        enforcement[before_relations:] = [e for e in enforcement[before_relations:] if e[0] not in seen_relations]
    builder.flush()
    # build_core reads this to keep each road's mapped order (format 4); without the table the order is not known.
    builder.db.execute("CREATE TABLE reverse_ways(way INTEGER PRIMARY KEY)")
    builder.db.executemany("INSERT OR IGNORE INTO reverse_ways VALUES (?)", [(w,) for w in reverse_ways])
    builder.db.execute("CREATE TABLE ferry(way INTEGER PRIMARY KEY, factor REAL)")
    builder.db.executemany("INSERT OR IGNORE INTO ferry VALUES (?,?)", ferry_times)
    builder.db.execute("UPDATE edges SET seconds = seconds * (SELECT factor FROM ferry WHERE ferry.way = edges.way) "
                       "WHERE way IN (SELECT way FROM ferry)")
    builder.db.execute("CREATE TABLE gated(id INTEGER PRIMARY KEY)")
    builder.db.executemany("INSERT INTO gated VALUES (?)", [(n,) for n, at in gates.items()
                                                           # A gate at a car ferry is the boarding gate: it opens.
                                                           if not beside(at, piers)])
    builder.db.execute("CREATE TABLE viaway(only_to INTEGER, from_way INTEGER, vias TEXT, to_way INTEGER)")
    builder.db.executemany("INSERT INTO viaway VALUES (?,?,?,?)",
                           [(int(kind.startswith("only_")), frm, ",".join(map(str, vias)), to)
                            for kind, frm, vias, to in builder.pending_via_way_turns])
    builder.pending_via_way_turns = [t for t in builder.pending_via_way_turns if t[0].startswith("only_")]
    builder.db.execute("CREATE TABLE wayinfo(way INTEGER PRIMARY KEY, avoid INTEGER, slow_kmh REAL, factor REAL)")
    builder.db.executemany("INSERT OR IGNORE INTO wayinfo VALUES (?,?,?,?)", info)
    builder.db.execute("CREATE TABLE rings(way INTEGER PRIMARY KEY, kind INTEGER)")
    builder.db.executemany("INSERT INTO rings VALUES (?,?)", rings.items())
    builder.db.execute("CREATE TABLE refs(way INTEGER PRIMARY KEY, ref TEXT)")
    builder.db.executemany("INSERT INTO refs VALUES (?,?)", road_numbers.items())
    past = works.past()
    for number in past:
        way_tags.get(number, {}).pop("maxspeed", None)
    print("no speed limit shown past roadworks:", len(past), "roads")
    print(builder.finish("uk-core", "0" * 64))
    digest = hashlib.sha256()
    with open(pbf, "rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            digest.update(block)
    write_ways(out + ".ways", digest.hexdigest(), way_tags, roadside, enforcement, motorway_ends,
               places + list(streets.values()))

if __name__ == "__main__":
    main(*sys.argv[1:5])
