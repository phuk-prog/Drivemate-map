#!/usr/bin/env python3
"""Stream a verified UK OSM PBF into a DriveMate-owned, offline car road graph.

The routing graph is a separate deliverable from PMTiles display data.
Conservative exclusions for unknown access and conditional OSM tags. No traffic.
"""
import argparse
from collections import Counter
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import sys

FORMAT = "drivemate-uk-routing-v1"
ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright"
PART_BYTES = 850_000_000
DRIVABLE = set(("motorway trunk primary secondary tertiary unclassified residential "
                "living_street service motorway_link trunk_link primary_link "
                "secondary_link tertiary_link").split())
SPEED = {"motorway": 112, "trunk": 96, "primary": 80, "secondary": 64,
         "tertiary": 56, "unclassified": 48, "residential": 32,
         "living_street": 16, "service": 16, "motorway_link": 64,
         "trunk_link": 56, "primary_link": 48, "secondary_link": 40,
         "tertiary_link": 40}
DENY = set("no private agricultural forestry delivery customers permit emergency military discouraged".split())
ALLOW = set("yes permissive destination designated".split())
PASSABLE = set("cattle_grid toll_booth border_control entrance".split())
GATES = set("gate lift_gate swing_gate sliding_gate".split())
TURN_TYPES = set(("no_left_turn no_right_turn no_straight_on no_u_turn no_entry no_exit "
                  "only_left_turn only_right_turn only_straight_on only_u_turn").split())
PLACES = set("city town village hamlet suburb neighbourhood locality".split())


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def access(tags, side=""):
    """Whether a car may use the road: True, False, or None when the map does not say. `side` is ":forward" or
    ":backward" for one direction only: a street can be shut to cars one way and open the other (bus contraflows)."""
    answer = True
    for key in ("access", "vehicle", "motor_vehicle", "motorcar"):
        value = tags.get(key + side) or tags.get(key)
        if value is None:
            continue
        if value in DENY:
            answer = False
        elif value in ALLOW:
            answer = True
        else:
            return None
    return answer


# Only conditions that can restrict an ordinary car make a way unroutable. Lorry weight limits
# (maxweightrating:goods:conditional = none @ destination), HGV, cycle and pedestrian rules do not;
# dropping those roads cut whole estates off the graph (Menai Grove, Cheadle, was an isolated pocket).
CAR_CONDITIONAL_KEYS = ("access", "vehicle", "motor_vehicle", "motorcar", "oneway")


# A condition that only names big or heavy vehicles (seats > 8, weight > 7.5) says nothing about a car.
BIG_VEHICLE = re.compile(r"(seats|occupancy)\s*>=?\s*([7-9]|[1-9]\d+)"
                         r"|(max)?weight(rating)?\s*>=?\s*(3\.[5-9]|[4-9]|[1-9]\d+)(\.\d+)?\s*t?")


def lane_still_open(value):
    """A rule for one lane of several (a bus lane) leaves the road open."""
    lanes = value.strip().split("|")
    return len(lanes) > 1 and any(lane.strip() in ("", "yes", "permissive") for lane in lanes)


OPEN = ("yes", "permissive", "designated")


def concerns_cars(key, text):
    """False when every clause of a conditional tag leaves an ordinary car free to use the road."""
    for clause in re.split(r";(?![^()]*\))", text):
        if not clause.strip():
            continue
        value, at, condition = clause.partition("@")
        if not at:
            return True
        if BIG_VEHICLE.fullmatch(condition.strip().strip("()").strip().lower()):
            continue
        if ":lanes" in key and lane_still_open(value):
            continue
        # "yes @ ..." only ever adds permission; on a one-way street it is "no @ ..." that does.
        if value.strip() in (("no",) if key.startswith("oneway") else OPEN):
            continue
        return True
    return False


def closed_directions(tags):
    """The directions ("F" along the way, "R" against it) that are shut to cars at some time."""
    closed = set()
    for key, value in tags.items():
        parts = key.split(":")
        if parts[-1] != "conditional" or parts[0] not in CAR_CONDITIONAL_KEYS or not concerns_cars(key, value):
            continue
        if parts[0] != "oneway" and "forward" in parts:
            closed.add("F")
        elif parts[0] != "oneway" and "backward" in parts:
            closed.add("R")
        else:
            closed |= {"F", "R"}
    return closed


def car_conditional(tags):
    return bool(closed_directions(tags))


def direction(tags):
    value = next((tags[key] for key in ("oneway:motorcar", "oneway:motor_vehicle", "oneway:vehicle", "oneway")
                  if key in tags), None)
    if value is None:
        return "F" if tags.get("highway") in ("motorway", "motorway_link") or \
            tags.get("junction") in ("roundabout", "circular") else "B"
    return ("F" if value in ("yes", "true", "1") else
            "R" if value in ("-1", "reverse") else
            "B" if value in ("no", "false", "0") else None)


def kph(tags):
    raw = tags.get("maxspeed", "").strip().lower()
    if raw:
        try:
            speed = float(raw[:-3].strip()) * 1.609344 if raw.endswith("mph") else (
                float(raw[:-4].strip()) if raw.endswith("km/h") else float(raw))
            if not 1 <= speed <= 160:
                return None
            return max(speed, 5.0)   # "3 mph" on a private estate: slow, but a road
        except ValueError:
            pass  # Unknown designation: estimated travel time, never a displayed legal speed.
    return SPEED.get(tags.get("highway"), 10)


def distance(a, b):
    a1, a2 = map(math.radians, a)
    b1, b2 = map(math.radians, b)
    h = math.sin((b1-a1)/2)**2 + math.cos(a1)*math.cos(b1)*math.sin((b2-a2)/2)**2
    return 12742017.6 * math.asin(min(1, math.sqrt(h)))


def road_name(text):
    clean = "".join(c if c.isprintable() and c != "|" else " " for c in (text or ""))
    return " ".join(clean.split())[:80].strip()


class Builder:
    """OSM IDs preserve exact connections at nation/region boundaries."""
    def __init__(self, output):
        self.path = Path(output)
        self.db = sqlite3.connect(str(output))
        self.db.executescript("""
            PRAGMA journal_mode=DELETE;
            PRAGMA synchronous=OFF;
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE nodes(id INTEGER PRIMARY KEY, lat REAL NOT NULL, lon REAL NOT NULL);
            CREATE TABLE edges(id INTEGER PRIMARY KEY, src INTEGER NOT NULL, dst INTEGER NOT NULL,
                way INTEGER NOT NULL, metres REAL NOT NULL, seconds REAL NOT NULL,
                name TEXT NOT NULL, flags INTEGER NOT NULL);
            CREATE TABLE restrictions(via INTEGER NOT NULL, from_way INTEGER NOT NULL,
                to_way INTEGER NOT NULL, policy INTEGER NOT NULL);
            CREATE TABLE blocked(id INTEGER PRIMARY KEY);
            CREATE TABLE blocked_ways(id INTEGER PRIMARY KEY);
            CREATE TABLE places(name TEXT NOT NULL COLLATE NOCASE, lat REAL NOT NULL,
                lon REAL NOT NULL, kind TEXT NOT NULL);
        """)
        self.stats = Counter()
        self.pending_via_way_turns = []
        self.pending_u_turns = []
        self.pending_direction_turns = []
        self.node_buffer, self.edge_buffer = [], []
        self.next_edge = 0

    def node(self, node_id, lat, lon, tags):
        barrier = tags.get("barrier")
        if barrier and barrier not in PASSABLE:
            if barrier not in GATES or not any(k in tags for k in (
                    "access", "vehicle", "motor_vehicle", "motorcar")) or access(tags) is not True:
                self.db.execute("INSERT OR IGNORE INTO blocked VALUES (?)", (node_id,))
        if tags.get("place") in PLACES and tags.get("name"):
            self.db.execute("INSERT INTO places VALUES (?,?,?,?)",
                            (road_name(tags["name"]), lat, lon, tags["place"]))

    def way(self, way_id, tags, refs):
        highway = tags.get("highway")
        ferry = highway is None and tags.get("route") == "ferry"
        if highway not in DRIVABLE and not ferry:
            return
        if ferry and tags.get("motorcar") not in ALLOW and tags.get("motor_vehicle") not in ALLOW:
            self.stats["excluded_ferry_without_explicit_car_access"] += 1
            return
        # Signed shut in one direction. The road as a whole still has to be one for cars.
        shut = {d for d, side in (("F", ":forward"), ("R", ":backward")) if access(tags, side) is not True}
        if tags.get("area") == "yes" or access(tags) is not True or direction(tags) is None:
            self.stats["excluded_access_or_direction"] += 1
            return
        closed = closed_directions(tags)
        allowed = {"B": {"F", "R"}, "F": {"F"}, "R": {"R"}}[direction(tags)] - closed - shut
        if not allowed and not (ferry and not closed):
            self.stats["excluded_conditional_access_or_direction"] += 1
            return
        speed = 10 if ferry else kph(tags)
        if speed is None or len(refs) < 2:
            self.stats["excluded_speed_or_short_way"] += 1
            return
        if any(not (math.isfinite(lat) and math.isfinite(lon) and
                    49 <= lat <= 61 and -9 <= lon <= 3) for _, lat, lon in refs):
            self.stats["excluded_missing_locations"] += 1
            return
        segs = []
        for (a, alat, alon), (b, blat, blon) in zip(refs, refs[1:]):
            meters = distance((alat, alon), (blat, blon))
            if not math.isfinite(meters):
                self.stats["excluded_invalid_segment"] += 1
                return
            if a == b:
                continue   # the same point drawn twice
            # Two points on top of each other: still two points, as another road may join at either.
            segs.append((a, b, max(meters, 0.1)))
        if not segs:
            self.stats["excluded_invalid_segment"] += 1
            return
        if any(tags.get(k) not in (None, "yes", "no") for k in ("toll", "toll:motorcar")):
            self.stats["excluded_unknown_toll"] += 1
            return
        flags = (1 if highway in ("motorway", "motorway_link") else 0) | (
            2 if tags.get("toll:motorcar", tags.get("toll")) == "yes" else 0) | (
            4 if ferry else 0)
        name = road_name(tags.get("name") or tags.get("ref"))
        if ferry and not closed:
            allowed = {"F", "R"}
        d = "B" if len(allowed) == 2 else next(iter(allowed))
        self.node_buffer.extend(refs)
        for a, b, meters in segs:
            for src, dst, permitted in ((a,b,d in ("F","B")), (b,a,d in ("R","B"))):
                if not permitted:
                    continue
                self.next_edge += 1
                self.edge_buffer.append((self.next_edge, src, dst, way_id,
                                         meters, meters/(speed/3.6), name, flags))
        self.stats["ways"] += 1
        if len(self.edge_buffer) >= 12000:
            self.flush()

    def turn(self, tags, members):
        if tags.get("type") != "restriction":
            return
        if set(tags.get("except", "").split(";")) & {"motorcar", "motor_vehicle"}:
            return
        kind = tags.get("restriction:motorcar") or tags.get("restriction:motor_vehicle") \
            or tags.get("restriction")
        if kind is None:
            cond = [v.split(" @ ")[0] for k, v in tags.items()
                    if k.startswith("restriction:") and k.endswith(":conditional")]
            if not cond:
                return  # other-vehicle restriction, not applicable to a car
            kind = cond[0]
        frm = [int(v) for r, t, v in members if r == "from" and t == "w"]
        to = [int(v) for r, t, v in members if r == "to" and t == "w"]
        via_nodes = [int(v) for r, t, v in members if r == "via" and t == "n"]
        via_ways = [int(v) for r, t, v in members if r == "via" and t == "w"]
        if len(frm) == 1 and not to and not via_ways and len(via_nodes) == 1 \
                and kind in ("no_left_turn", "no_right_turn", "no_straight_on", "no_u_turn"):
            # A ban given by direction only (the "to" road was never mapped): decided from the bearings at the
            # junction once all roads are read (resolve_direction_turns), the road itself stays open.
            self.pending_direction_turns.append((kind, via_nodes[0], frm[0]))
            return
        if len(frm) != 1 or len(to) != 1 or kind not in TURN_TYPES:
            uncertain = frm or to
            if uncertain:
                self.db.execute("INSERT OR IGNORE INTO blocked_ways VALUES (?)", (uncertain[0],))
            self.stats["conservatively_blocked_incomplete_turn"] += 1
            return
        if len(via_nodes) == 1 and not via_ways:
            via = via_nodes[0]
        elif via_ways:
            # Needs the roads' junctions, which are only all known once every way is read: resolved in finish().
            self.pending_via_way_turns.append((kind, frm[0], via_ways, to[0]))
            return
        else:
            self.db.execute("INSERT OR IGNORE INTO blocked_ways VALUES (?)", (frm[0],))
            self.stats["conservatively_blocked_incomplete_turn"] += 1
            return
        # Conditional turns deliberately enforce the restrictive policy all week,
        # until a time-aware on-road matcher is independently validated.
        # A U-turn between two different roads (the halves of a dual carriageway, a road and its slip) is an
        # ordinary from->to move for the router: policies 3/4 only act when from and to are the same road.
        same_road = frm[0] == to[0]
        if kind in ("no_u_turn", "only_u_turn") and not same_road:
            # Mappers also tag the straight continuation from one way into the next as a "U-turn": whether this
            # really turns back is decided from the geometry once all roads are read (resolve_u_turns).
            self.pending_u_turns.append((kind, via, frm[0], to[0]))
            return
        policy = 4 if kind == "only_u_turn" else 3 if kind == "no_u_turn" \
            else 2 if kind.startswith("only_") else 1
        self.db.execute("INSERT INTO restrictions VALUES (?,?,?,?)",
                        (via, frm[0], to[0], policy))
        self.stats["turns"] += 1

    # Signed turn angle at a junction (positive = right) that a "no_<direction>" without a "to" road bans.
    DIRECTION_RANGES = {"no_left_turn": (-165, -25), "no_right_turn": (25, 165),
                        "no_straight_on": (-25, 25), "no_u_turn": (135, 180)}

    def resolve_direction_turns(self):
        """no_left_turn / no_right_turn / no_straight_on / no_u_turn that name only the road they start on: ban every
        move from that road at the junction whose turn angle lies in the named direction. If the road never reaches
        the junction (or the junction has no other exit) the road is blocked as before."""
        pending, self.pending_direction_turns = self.pending_direction_turns, []
        if not pending:
            return
        vias = {p[1] for p in pending}
        arriving, leaving = {}, {}
        for way, src, dst in self.db.execute("SELECT way,src,dst FROM edges"):
            if dst in vias:
                arriving.setdefault((way, dst), set()).add(src)
            if src in vias:
                leaving.setdefault(src, set()).add((way, dst))
        coords = {}

        def at(node):
            if node not in coords:
                coords[node] = self.db.execute("SELECT lat,lon FROM nodes WHERE id=?", (node,)).fetchone()
            return coords[node]

        def bearing(a, b):
            (la, lo), (lb, ob) = at(a), at(b)
            return math.degrees(math.atan2((ob - lo) * math.cos(math.radians(la)), lb - la))

        for kind, via, frm in pending:
            low, high = self.DIRECTION_RANGES[kind]
            rows, known = set(), at(via) is not None
            for prev in arriving.get((frm, via), ()):
                if not known or at(prev) is None:
                    continue
                for way, nxt in leaving.get(via, ()):
                    if at(nxt) is None:
                        continue
                    angle = (bearing(via, nxt) - bearing(prev, via) + 180) % 360 - 180
                    if kind == "no_u_turn":
                        banned = low <= abs(angle) <= high
                    else:
                        banned = low <= angle <= high
                    if banned:
                        rows.add((via, frm, way, 1))
            if not arriving.get((frm, via)):
                self.db.execute("INSERT OR IGNORE INTO blocked_ways VALUES (?)", (frm,))
                self.stats["conservatively_blocked_incomplete_turn"] += 1
                continue
            self.db.executemany("INSERT INTO restrictions VALUES (?,?,?,?)", sorted(rows))
            self.stats["direction_only_turns_modelled"] += 1

    U_TURN_DEGREES = 60
    U_TURN_METRES = 30

    def resolve_u_turns(self):
        """U-turn relations between two different roads: ban (or force) the move unless it goes much the same way.

        The rule names both roads, so the move from one to the other is banned however wide the turn is drawn. Only a
        "U-turn" straight on from one road into the next is a slip of the mapper's.

        Judged by the last points drawn and again over 30 m of each road: a road is often drawn curving into the gap in
        the middle of a dual carriageway, so its last few metres alone look like an ordinary turn."""
        pending, self.pending_u_turns = self.pending_u_turns, []
        if not pending:
            return
        vias, named = {p[1] for p in pending}, {w for p in pending for w in p[2:]}
        arriving, leaving = {}, {}
        for way, src, dst in self.db.execute("SELECT way,src,dst FROM edges"):
            if way in named:
                arriving.setdefault((way, dst), set()).add(src)
                leaving.setdefault((way, src), set()).add(dst)
        coords = {}

        def at(node):
            if node not in coords:
                coords[node] = self.db.execute("SELECT lat,lon FROM nodes WHERE id=?", (node,)).fetchone()
            return coords[node]

        def bearing(a, b):
            (la, lo), (lb, ob) = at(a), at(b)
            return math.degrees(math.atan2((ob - lo) * math.cos(math.radians(la)), lb - la))

        def onward(way, via, first, links):
            """The point about 30 m along the road from the junction, by way of `first`."""
            last, here, gone = via, first, 0.0
            while True:
                (la, lo), (lb, ob) = at(last), at(here)
                gone += math.hypot((lb - la) * 111195, (ob - lo) * 111195 * math.cos(math.radians(la)))
                more = [n for n in links.get((way, here), ()) if n != last and at(n) is not None]
                if gone >= self.U_TURN_METRES or len(more) != 1 or more[0] == via:
                    return here
                last, here = here, more[0]

        for kind, via, frm, to in pending:
            turned_back = False
            for prev in arriving.get((frm, via), ()):
                for nxt in leaving.get((to, via), ()):
                    if at(via) is None or at(prev) is None or at(nxt) is None:
                        continue
                    for a, b in ((prev, nxt), (onward(frm, via, prev, arriving), onward(to, via, nxt, leaving))):
                        turn = abs((bearing(via, b) - bearing(a, via) + 180) % 360 - 180)
                        turned_back = turned_back or turn >= self.U_TURN_DEGREES
            if not turned_back:
                self.stats["u_turn_tag_on_straight_continuation"] += 1
                continue
            self.db.execute("INSERT INTO restrictions VALUES (?,?,?,?)",
                            (via, frm, to, 2 if kind == "only_u_turn" else 1))
            self.stats["turns"] += 1

    SHORT_CONNECTOR_METRES = 50

    def resolve_via_way_turns(self):
        """Model restrictions that run through connecting roads (via ways) with per-junction rules.

        A router that decides one junction at a time cannot see the whole manoeuvre, so a rule is placed on one
        hop of it and the hop that harms fewer legal routes is chosen:
        no_*:   ban the move from the first road into the connector (harms legal routes that continue onto other
                roads after the connector), or ban the move from the connector onto the last road (harms legal
                routes that join the connector from other roads). The side with fewer such other roads wins; a tie
                goes to the first hop.
        only_*: at the junction where the first road meets the connector, the connector is the only move; for a
                short connector (<= 50 m) the move from it onto the last road is the only one too.
        A connector that is not in the car graph means no car can make the move: nothing is needed. When no junction
        can be found the first road stays blocked, as before."""
        pending, self.pending_via_way_turns = self.pending_via_way_turns, []
        if not pending:
            return
        wanted = set()
        for _, frm, vias, to in pending:
            wanted.add(frm)
            wanted.add(to)
            wanted.update(vias)
        nodes, metres = {}, Counter()
        for way, src, dst, m in self.db.execute("SELECT way,src,dst,metres FROM edges"):
            if way in wanted:
                nodes.setdefault(way, set()).update((src, dst))
                metres[way] += m
        # Roads meeting at every junction of a connector (second pass, only for those junctions).
        junctions = set()
        for _, frm, vias, to in pending:
            for via in vias:
                if via in nodes:
                    junctions |= nodes[via]
        meeting = {}
        for way, src, dst in self.db.execute("SELECT way,src,dst FROM edges"):
            if src in junctions:
                meeting.setdefault(src, set()).add(way)
            if dst in junctions:
                meeting.setdefault(dst, set()).add(way)
        for kind, frm, vias, to in pending:
            vias = [v for v in vias if v in nodes]
            if not vias:
                self.stats["via_way_turn_not_drivable"] += 1
                continue
            first = [(j, frm, v) for v in vias for j in sorted(nodes.get(frm, set()) & nodes[v])]
            last = [(j, v, to) for v in vias for j in sorted(nodes[v] & nodes.get(to, set()))
                    if not any(j == f[0] and v == f[2] for f in first)]
            if kind.startswith("only_"):
                rows = [(j, a, b, 2) for j, a, b in first]
                if rows and len(vias) == 1 and metres[vias[0]] <= self.SHORT_CONNECTOR_METRES:
                    rows += [(j, a, b, 2) for j, a, b in last]
            else:
                # An "only" rule that names this very move allows it (e.g. only_right_turn into the connector next
                # to a no_u_turn through it): that first hop must not be banned.
                allowed = {tuple(r) for r in self.db.execute(
                    "SELECT via,from_way,to_way FROM restrictions WHERE policy IN (2,4)")}
                had_first = bool(first)
                first = [h for h in first if h not in allowed]
                if had_first and not first and not last:
                    self.stats["via_way_turn_left_to_only_rule"] += 1
                    continue
                others = lambda hops: sum(len(meeting.get(j, set()) - {frm, to, a, b}) for j, a, b in hops)
                # banning the first hop harms routes leaving the connector elsewhere; banning the last hop harms
                # routes joining it elsewhere
                if first and (not last or others(last) <= others(first)):
                    rows = [(j, a, b, 1) for j, a, b in first]
                else:
                    rows = [(j, a, b, 1) for j, a, b in last]
            if not rows:
                self.db.execute("INSERT OR IGNORE INTO blocked_ways VALUES (?)", (frm,))
                self.stats["conservatively_blocked_via_way"] += 1
                continue
            self.db.executemany("INSERT INTO restrictions VALUES (?,?,?,?)", rows)
            self.stats["via_way_turns_modelled"] += 1

    def flush(self):
        if self.node_buffer:
            self.db.executemany("INSERT OR IGNORE INTO nodes VALUES (?,?,?)", self.node_buffer)
            self.node_buffer.clear()
        if self.edge_buffer:
            self.db.executemany("INSERT INTO edges VALUES (?,?,?,?,?,?,?,?)", self.edge_buffer)
            self.edge_buffer.clear()

    def finish(self, tag, source_sha, min_edges=1):
        self.flush()
        self.resolve_via_way_turns()
        self.resolve_u_turns()
        self.resolve_direction_turns()
        self.stats["edges"] = self.next_edge
        self.stats["nodes"] = self.db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        self.stats["places"] = self.db.execute("SELECT COUNT(*) FROM places").fetchone()[0]
        if self.next_edge < min_edges or self.stats["nodes"] < 2:
            raise ValueError("Routable graph empty/incomplete")
        self.db.executescript("""
            CREATE INDEX idx_edges_from ON edges(src);
            CREATE INDEX idx_turn_via_from ON restrictions(via,from_way);
            CREATE INDEX idx_nodes_lat ON nodes(lat,lon);
            CREATE INDEX idx_places_name ON places(name);
            CREATE INDEX idx_road_name ON edges(name COLLATE NOCASE) WHERE name <> '';
            PRAGMA user_version=1;
        """)
        self.db.executemany("INSERT INTO meta VALUES (?,?)", {
            "format": FORMAT, "source_tag": tag, "source_sha256": source_sha,
            "attribution": ATTRIBUTION, "vehicle": "motorcar",
            "guidance_status": "EXPERIMENTAL_NOT_ROAD_VALIDATED"}.items())
        self.db.commit()
        if self.db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("Routing SQLite integrity check failed")
        self.db.close()
        return dict(self.stats)


def publish(db, folder, tag, source_sha, stats, part_bytes=PART_BYTES):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    gz = folder / "uk-routing.sqlite.gz"
    with gz.open("wb") as out:
        with gzip.GzipFile(fileobj=out, mode="wb", filename="", mtime=0, compresslevel=6) as target:
            with Path(db).open("rb") as source:
                for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
                    target.write(chunk)
    parts = []
    compressed = hashlib.sha256()
    with gz.open("rb") as source:
        for i in range(100):
            data = source.read(part_bytes)
            if not data:
                break
            name = "uk-routing.sqlite.gz.part-%03d" % i
            (folder / name).write_bytes(data)
            compressed.update(data)
            parts.append({"name": name, "bytes": len(data),
                          "sha256": hashlib.sha256(data).hexdigest()})
    if not parts or sum(p["bytes"] for p in parts) != gz.stat().st_size:
        raise ValueError("Routing pack exceeds maximum number of release parts")
    result = {"format": FORMAT, "source_tag": tag, "source_sha256": source_sha,
              "attribution": ATTRIBUTION, "licence": "ODbL-1.0",
              "database_bytes": Path(db).stat().st_size, "database_sha256": digest(db),
              "gzip_bytes": gz.stat().st_size, "gzip_sha256": compressed.hexdigest(),
              "builder_sha256": digest(Path(__file__)),
              "parts": parts, "counts": stats, "road_validated": False}
    (folder / "uk-routing-manifest.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    gz.unlink()
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--source-sha256", required=True)
    p.add_argument("--source-tag", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--min-edges", type=int, default=1_000_000)
    a = p.parse_args(argv)
    if not re.fullmatch("[a-f0-9]{64}", a.source_sha256) or digest(a.source) != a.source_sha256:
        p.error("Published UK source SHA256 mismatch")
    if not re.fullmatch("uk-map-[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}", a.source_tag):
        p.error("Published source release required")
    try:
        import osmium
    except ImportError:
        p.error("pyosmium must be installed before parsing the UK PBF")
    a.out.mkdir(parents=True, exist_ok=True)
    database = a.out / "uk-routing.sqlite"
    database.unlink(missing_ok=True)
    b = Builder(database)

    class OSM(osmium.SimpleHandler):
        def node(self, n):
            if n.tags.get("barrier") or n.tags.get("place"):
                b.node(n.id, n.location.lat, n.location.lon, dict(n.tags))
        def way(self, w):
            if w.tags.get("highway") not in DRIVABLE and w.tags.get("route") != "ferry":
                return
            try:
                refs = [(n.ref, n.location.lat, n.location.lon) for n in w.nodes]
            except (ValueError, RuntimeError):
                b.stats["excluded_missing_location"] += 1
                return
            b.way(w.id, dict(w.tags), refs)
        def relation(self, r):
            if r.tags.get("type") == "restriction":
                b.turn(dict(r.tags), [(m.role,m.type,m.ref) for m in r.members])

    try:
        OSM().apply_file(str(a.source), locations=True, idx="flex_mem")
        stats = b.finish(a.source_tag, a.source_sha256, a.min_edges)
        manifest = publish(database, a.out, a.source_tag, a.source_sha256, stats)
        database.unlink()
    except Exception:
        try: b.db.close()
        except Exception: pass
        database.unlink(missing_ok=True)
        raise
    print("UK graph:", stats["nodes"], "nodes,", stats["edges"], "directed edges;",
          len(manifest["parts"]), "verified gzip parts. NOT ROAD VALIDATED.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
