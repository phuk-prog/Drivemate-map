#!/usr/bin/env python3
"""The checks behind rehearse.sh.

rehearse.py parts UPDATES_DIR      publish.py, summary.py and alarm.py on made-up lists
rehearse.py weeks WELLS.osm OUT    old.osm.pbf, and new.osm.pbf with a week's worth of changes and one planted mistake
rehearse.py backup OUT             made-up download sites in OUT/sites, for the day Geofabrik is down
rehearse.py timed OUT              the street with school hours is in uk-timed.tsv, and in uk.dmcore no more
rehearse.py after OUT              the planted mistake was found, and the lists for phones can be made
"""
import datetime
import json
import os
import sys
from pathlib import Path


def parts(folder):
    road_rules(Path(folder).resolve().parent)
    road_times()
    on_foot()
    how_high()
    car_parks_ways_in()
    sys.path.insert(0, folder)
    import alarm
    import publish
    import summary

    # Ten weeks of steps are kept, joined up; older phones download the whole file.
    steps = [{"id": "a", "from": str(i), "to": str(i + 1)} for i in range(45)]
    assert [s["from"] for s in publish.chain(steps, "id", "a", "45")] == [str(i) for i in range(15, 45)]
    assert publish.chain(steps, "id", "b", "45") == []
    publish.current = lambda kind: {"date": "2026-12-17", "version": "20261217"}
    # Built on Friday the 18th with Thursday's map: next on Monday, or on Tuesday when that failed.
    due = [publish.due(kind, datetime.date(2026, 12, d)) for kind in ("routing", "packs") for d in range(18, 23)]
    assert due == [False, False, False, True, True] * 2
    # Three a week, whether the map is one day old or two when it is built.
    for old in (1, 2):
        built = [datetime.date(2026, 12, 1)]
        for d in range(4, 25):
            night = datetime.date(2026, 12, d)
            publish.current = lambda kind: {"date": built[-1].isoformat()}
            if publish.due("routing", night):
                built.append(night - datetime.timedelta(days=old))
        assert len(built) == 10, built
    publish.current = lambda kind: {"date": "2026-12-17", "version": "20261217"}
    # A mended map is worth a second edition on the same day, with a name phones have not seen.
    assert publish.edition("2026-12-17") == "2026-12-17-2" and publish.edition("2026-12-18") == "2026-12-18"
    publish.current = lambda kind: {"date": "2026-12-17-2"}
    assert publish.edition("2026-12-17") == "2026-12-17-3" and publish.due("routing", datetime.date(2026, 12, 23))
    publish.current = lambda kind: None
    assert publish.due("routing") and publish.edition("2026-12-17") == "2026-12-17"

    # "No U-turn" at the gap in a dual carriageway drawn with a curve (Terminal Road North, Manchester Airport, as mapped
    # in December 2026) is kept; the same words on a road that simply goes on are not a ban.
    sys.path.insert(0, str(Path(folder).resolve().parent))
    import build_uk_roads
    import tempfile as _t
    with _t.TemporaryDirectory() as d:
        b = build_uk_roads.Builder(str(Path(d) / "u.sqlite"))
        road = {"highway": "unclassified", "maxspeed": "30 mph", "oneway": "yes"}
        b.way(1, road, [(10, 53.364538, -2.271327), (11, 53.364621, -2.271675), (12, 53.364629, -2.271832), (13, 53.364599, -2.272188), (14, 53.364617, -2.272230)])
        b.way(2, road, [(14, 53.364617, -2.272230), (15, 53.364637, -2.272190), (16, 53.364690, -2.271300)])
        b.way(3, road, [(14, 53.364617, -2.272230), (17, 53.364700, -2.273000)])
        for to in (2, 3):
            b.turn({"type": "restriction", "restriction": "no_u_turn"}, [("from", "w", 1), ("via", "n", 14), ("to", "w", to)])
        b.flush()
        b.resolve_u_turns()
        assert b.db.execute("SELECT from_way,to_way FROM restrictions").fetchall() == [(1, 2)], "U-turn bans"
        b.db.close()

    # A retry clears the leftovers of a broken upload, and never touches a finished release.
    import tempfile
    calls = []
    def gh(*args):
        calls.append(args[:3])
        if args[1] == "list":
            return json.dumps([{"tagName": "routing-20261222", "isDraft": draft}])
        if args[1] == "create":
            raise InterruptedError
        return ""
    publish.gh = gh
    with tempfile.TemporaryDirectory() as empty:
        for draft in (True, False):
            calls.clear()
            try:
                publish.upload("routing", "routing-20261222", empty)
            except (InterruptedError, SystemExit):
                pass
            assert (("release", "delete", "routing-20261222") in calls) == draft

    # A normal week passes. A lost motorway, an emptied county, limits rewritten or a network cut in two do not.
    old = {"km": {"motorway": 3700, "primary": 30000}, "main_road_km_by_square": {"107,-4": 800, "108,-4": 5},
           "limits": {"30 mph": 400000, "20 mph": 90000}, "facts": {"turn rules": 40000}, "joined_up": 9000000}
    def changed(**change):
        new = json.loads(json.dumps(old))
        for key, value in change.items():
            new[key] = {**new[key], **value} if isinstance(value, dict) else value
        return summary.compare(old, new)
    assert changed(km={"motorway": 3690}, limits={"20 mph": 91000}, joined_up=8999000, main_road_km_by_square={"108,-4": 0}) == []
    assert "motorway" in changed(km={"motorway": 3600})[0]
    assert "main roads around 53.75, -1.75" in changed(main_road_km_by_square={"107,-4": 600})[0]
    assert "30 mph" in changed(limits={"30 mph": 300000})[0]
    assert "turn rules" in changed(facts={"turn rules": 30000})[0]
    assert "one network" in changed(joined_up=8000000)[0]

    # One issue per problem, and it closes itself.
    os.environ["GITHUB_REPOSITORY"] = "someone/maps"
    done, issues = [], [{"number": 7, "title": "Broken"}]
    def run(*args):
        done.append(args[:3])
        return json.dumps(issues) if args[1] == "list" else ""
    alarm.main("raise", "Broken", "b", run)
    assert done[-1] == ("issue", "comment", "7")
    alarm.main("clear", "Broken", "b", run)
    assert done[-1] == ("issue", "close", "7")
    alarm.main("raise", "New", "b", run)
    assert done[-1][:2] == ("issue", "create")
    before = len(done)
    alarm.main("clear", "Never raised", "b", run)
    assert len(done) == before + 1   # it only looked


def road_rules(tools):
    """Mistakes the check of every UK road found on 25 Dec 2026, so that they stay mended."""
    import sqlite3
    import tempfile
    sys.path[:0] = [str(tools), str(tools / "routing_core")]
    import build_uk_roads
    import export

    a, b, c = (1, 51.5, -0.1), (2, 51.501, -0.1), (3, 51.502, -0.1)

    def ways_open(tags, refs=(a, b), turns=()):
        """The directions a car may drive a road, "F" along it and "R" back; "" when it is left out."""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.sqlite"
            builder = build_uk_roads.Builder(str(path))
            builder.way(7, dict({"highway": "primary"}, **tags), list(refs))
            for turn, members in turns:
                builder.turn(dict(turn, type="restriction"), members)
            builder.finish("t", "0" * 64, 0) if builder.stats["ways"] else builder.flush()
            db = sqlite3.connect(path)
            assert not db.execute("SELECT * FROM blocked_ways").fetchall()
            pairs = {(s, e) for s, e in db.execute("SELECT src,dst FROM edges")}
            first, last = refs[0][0], refs[-1][0]
            return ("F" if any(s == first for s, _ in pairs) else "") + ("R" if any(s == last for s, _ in pairs) else "")

    assert ways_open({}) == "FR"
    # New Oxford Street: buses only against the flow.
    assert ways_open({"vehicle:backward": "no", "bus:backward": "designated"}) == "F"
    assert ways_open({"access:forward": "no"}) == "R"
    assert ways_open({"access": "no", "motor_vehicle": "yes", "vehicle:backward": "no"}) == "FR"   # the more exact one wins
    assert ways_open({"oneway:vehicle": "yes"}) == "F"
    assert ways_open({"motor_vehicle:conditional": "no @ (Mo-Fr 08:00-09:00)"}) == ""
    # Learners (A55), and a bus lane at rush hour (A660), leave the road open.
    assert ways_open({"motor_vehicle:conditional": "no @ (learner)"}) == "FR"
    assert ways_open({"access:lanes:forward:conditional": "(no|yes) @ (Mo-Fr 07:30-09:30)"}) == "FR"
    assert ways_open({"vehicle:lanes:forward:conditional": "no @ (Mo-Sa 07:00-10:00)"}) == "R"   # perhaps its only lane
    # Two points in one place (part of the A350), and a very low limit.
    assert ways_open({}, (a, (4, 51.5, -0.1000001), b)) == "FR"
    assert ways_open({"maxspeed": "3 mph"}) == "FR"
    # A rule that does not say enough shuts nothing.
    assert ways_open({}, (a, b, c), [({"restriction": "no_right_turn"}, [("from", "w", 7), ("to", "w", 8)])]) == "FR"

    today = (2026, 12, 25)
    m25 = "(2024 Mar 15 21:00-00:00; 2024 Mar 16 - 2024 Mar 17; 2024 Mar 18 00:00-06:00)"
    assert export.without_ended("no @ " + m25, today) is None
    for still in ("(Mo-Fr 08:00-09:00)", "(2019 Sep 16+)", "(2026 Dec 20-Jan 5)", "(2026 Dec 1-2027 Feb 3)", "(2019 Apr 15-2019 Jun 24; Mo-Fr 07:00-09:00)"):
        assert export.without_ended("no @ " + still, today), still


def road_times():
    """How the times on signs are read. What is not understood must stay shut: None."""
    import build_uk_roads
    import timed_roads as t
    assert t.spans("(Mo-Fr 08:15-09:15,14:45-15:45)") == ["31;495-555", "31;885-945"]
    assert t.spans("Mo-Fr 08:00-09:30; SH off") == ["31;480-570"]          # nobody can say when the holidays are
    assert t.spans("Mo-Fr 07:00-19:00; PH off") == ["287;420-1140"]
    assert t.spans("Mo-Fr,PH 08:15-09:00, 14:30-15:30") == ["159;495-540", "159;870-930"]
    assert t.spans("Mo-Fr 08:00-09:00, Sa 10:00-12:00") == ["31;480-540", "32;600-720"]
    assert t.spans("10:00-18:00") == ["127;600-1080"] and t.spans("Su") == ["64;0-1440"] and t.spans("Mon-Sat 08:00-18:00") == ["63;480-1080"]
    assert t.spans("Sa-Mo 20:00-04:00") == ["97;1200-240"]
    assert t.spans("Mar 20-Oct 31 10:00-18:00") == ["127;600-1080;0320-1031"] and t.spans("Apr-Sep") == ["127;0-1440;0401-0931"]
    for odd in ("sunset-sunrise", "2:40-3:50 pm", "delivery", "2026 Sep 07-Dec 24", "Mo-Fr 08:00-25:00", "Mo[1] 08:00-09:00", "easter -1 day-Oct 31 Sa,Su,PH",
                "Mo-Fr 08:00-09:00 week 1-10", "SH Mo-Fr 08:00-09:00", "Mo-Fr 09:00-09:00", "", "school hours", "Mo-Fr 08:00+"):
        assert t.spans(odd) is None, odd

    def of(value, base=True, key="motor_vehicle:conditional"):
        return t.hours_of({key: value}, build_uk_roads.concerns_cars, base)

    assert of("no @ (Mo-Fr 08:15-09:15)") == (["31;495-555"], [], False)
    assert of("destination@(Mo-Fr 08:15-09:15)") == (["31;495-555"], [], True)
    assert of("no @ (Mo-Fr 07:00-10:00;15:00-19:00); yes @ permit") == (["127;900-1140", "31;420-600"], [], False)   # a new part is every day again
    assert of("no @ (Mo-Th 10:00-16:00 AND disabled)") == (["15;600-960"], [], False)   # shut for all, the safe side
    assert of("yes @ (18:00-10:00)", base=False) == ([], ["127;1080-600"], False)
    for shut in ("yes @ (delivery AND 17:00-10:00)", "delivery @ (18:00-11:00)", "yes @ permit"):
        assert of(shut, base=False) is None, shut
    for odd in ("no @ (sunset-sunrise)", "Mon-Fri 9am to 4pm", "no @ (Mo-Fr 08:15-09:15); no @ (school days)", "maybe @ (Mo-Fr 08:15-09:15)"):
        assert of(odd) is None, odd
    assert of("(no|yes) @ (Mo-Fr 07:30-09:30)", key="access:lanes:conditional") is None


def on_foot():
    """Where one may walk. In doubt, not."""
    import walk_paths as w
    for yes in ({"highway": "footway"}, {"highway": "steps"}, {"highway": "path"}, {"highway": "footway", "access": "private", "foot": "yes"},
                {"highway": "track", "designation": "public_footpath"}, {"highway": "cycleway", "bicycle": "designated"}, {"highway": "bridleway", "foot": "designated"}):
        assert w.may_walk(yes), yes
    for no in ({"highway": "footway", "access": "private"}, {"highway": "path", "foot": "no"}, {"highway": "track"}, {"highway": "footway", "access": "customers"},
               {"highway": "cycleway", "foot": "no"}, {"highway": "footway", "foot:conditional": "yes @ (06:00-20:00)"}, {"highway": "footway", "foot": "private"}):
        assert not w.may_walk(no), no
    for no in ({"highway": "motorway"}, {"highway": "motorway_link"}, {"highway": "trunk", "motorroad": "yes"}, {"highway": "primary", "foot": "no"},
               {"highway": "trunk", "maxspeed": "70 mph"}, {"highway": "primary", "tunnel": "yes", "maxspeed": "30 mph"}, {"highway": "trunk"}):
        assert w.not_on_foot(no), no
    for yes in ({"highway": "residential"}, {"highway": "primary", "maxspeed": "30 mph"}, {"highway": "trunk", "maxspeed": "50 mph", "sidewalk": "left"}, {"highway": "unclassified"}):
        assert not w.not_on_foot(yes), yes
    line = [(0, 0), (1, 10), (0, 20), (30, 20)]
    assert w.simplified(line) == [(0, 0), (0, 20), (30, 20)]
    assert w.place(51.5000044) == 5150000 and w.place(51.5000051) == 5150001 and w.place(-1.0000025) == -100000 and w.place(-1.0000065) == -100001


def how_high():
    import building_heights as b
    assert b.height_of({"height": "12.5 m"}) == (12.5, "height") and b.height_of({"building:levels": "3", "roof:levels": "1"}) == (10.5, "storeys")
    assert round(b.height_of({"height": "39'4\""})[0], 1) == 12.0
    # Nothing said, or something impossible: nothing is made up.
    for odd in ({}, {"height": "tall"}, {"height": "900"}, {"building:levels": "0"}, {"building:levels": "2-3"}, {"height": "1"}):
        assert b.height_of(odd) is None, odd
    assert [b.code(h) for h in (9, 100, 104, 310)] == [18, 200, 201, 252]
    ring = [(0.2, 0.2), (1.8, 0.2), (1.8, 0.8), (0.2, 0.8)]
    for x in (0, 1):
        p = b.inside([ring], x, 0, x + 1, 1)
        assert x < p[0] < x + 1 and 0.2 < p[1] < 0.8, "a building across two squares has a point in both"
    assert b.inside([ring], 2, 0, 3, 1) is None
    # From pictures: only what the app would not have guessed, and a point in each square.
    import numpy as np
    import shapely
    import picture_heights as p
    assert p.usual(np.array([5, 30, 100, 500, 5000])).tolist() == [0, 2.6, 7.0, 8.5, 9.5], "as usualHeightM in the app"
    house = lambda lon, lat, size: shapely.box(lon, lat, lon + size / 69000, lat + size / 111195)
    found = p.points(np.array([house(-2.15, 53.4, 10), house(-2.15, 53.41, 10), house(-2.15, 53.42, 30)]), np.array([5.4, 3.0, 22.0]))
    assert [round(h, 1) for x, y, h in found] == [4.6, 22.6], found
    edge = 8094 / b.SIDE * 360 - 180   # where two squares meet
    found = p.points(np.array([house(edge - 20 / 69000, 53.42, 40)]), np.array([22.0]))
    assert sorted(int(x) for x, y, h in found) == [8093, 8094], found


def car_parks_ways_in():
    import car_parks as c
    square = [(0, 0), (100, 0), (100, 100), (0, 100)]
    nowhere = lambda x, y: False
    found = c.ways_in(square, [([(-20, 50), (50, 50)], True, True), ([(50, 50), (50, 120)], True, False), ([(10, -10), (10, 20)], False, True)], nowhere)
    assert [(at, goes, comes, leads) for at, within, goes, comes, leads in found] == [((0, 50), True, True, 100), ((50, 100), False, True, 100), ((10, 0), False, True, 20)], found
    assert not c.ways_in(square, [([(-20, 50), (-5, 60)], True, True)], nowhere), "a road beside it does not go in"
    assert not c.ways_in(square, [([(-20, 50), (50, 50)], True, True)], lambda x, y: x < 0), "from the other half of it is no way in"
    assert c.directions([{"access_type": "denied", "when": {"heading": "backward"}}]) == (True, False) and c.directions(None) == (True, True)
    assert c.directions([{"access_type": "denied", "when": {}}, {"access_type": "allowed", "when": {"using": ["as_customer"]}}]) == (True, True)
    assert [c.what(t) & 3 for t in ({}, {"access": "customers"}, {"access": "private"}, {"access": "private", "motorcar": "yes"})] == [0, 1, 2, 0]
    assert c.varint(300) == b"\xac\x02" and c.zigzag(-1) == b"\x01"


def timed(out):
    out = Path(out)
    way = (out / "school.txt").read_text()
    before, now = ((out / week / "uk-timed.tsv").read_text().splitlines() for week in ("old", "new"))
    assert not any(l.startswith(f"P\t{way}\t") for l in before), "it had no times last week"
    found = [l.split("\t") for l in now if l.startswith(f"P\t{way}\t")]
    assert found and all(f[7] == "31;495-555+31;885-945" for f in found), found
    ways = lambda week: {int.from_bytes(raw[i:i + 8], "little") for raw, i in core_ways(out / week / "uk.dmcore")}
    assert int(way) in ways("old") and int(way) not in ways("new"), "an older app must not see a road that is shut at times"


def core_ways(path):
    raw = path.read_bytes()
    segments, points, count = (int.from_bytes(raw[8 + 4 * k:12 + 4 * k], "little") for k in range(3))
    at = 56 + (segments + 1) * 20 + points * 12
    return [(raw, at + 8 * k) for k in range(count)]


def weeks(source, out):
    import osmium
    out = Path(out)
    ways, nodes = {}, {}
    for o in osmium.FileProcessor(source):
        if o.is_node():
            nodes[o.id] = (o.lat, o.lon)
        elif o.is_way() and o.tags.get("highway") == "residential" and o.tags.get("name"):
            ways[o.id] = [n.ref for n in o.nodes]
    slowed, spoiled, renamed = sorted(ways)[:3]
    school = max(ways, key=lambda w: len(ways[w]))   # gets a sign: no cars in school hours
    # The extract has roads only: a footpath from street to street.
    path = osmium.osm.mutable.Way(id=9_000_000_001, version=1, nodes=[ways[slowed][0], ways[school][len(ways[school]) // 2]], tags={"highway": "footway"})
    house = osmium.osm.mutable.Way(id=9_000_000_002, version=1, nodes=[ways[slowed][0], ways[school][0], ways[renamed][0], ways[slowed][0]],
                                   tags={"building": "yes", "building:levels": "3"})
    camera = ways[slowed][1]   # Wells has none mapped, and the camera step rightly refuses an empty map
    for name in ("old", "new"):
        target = out / f"{name}.osm.pbf"
        target.unlink(missing_ok=True)
        with osmium.SimpleWriter(str(target)) as w:
            planted = [path, house]
            for o in osmium.FileProcessor(source):
                if o.is_relation():
                    while planted:
                        w.add(planted.pop(0))
                if o.is_node() and o.id == camera:
                    w.add(o.replace(tags={"highway": "speed_camera"}))
                elif name == "new" and o.is_way() and o.id in (slowed, spoiled, renamed, school):
                    tags = dict(o.tags)
                    tags.update({slowed: {"maxspeed": "20 mph"}, spoiled: {"maxspeed": "45"}, renamed: {"name": "Rehearsal Road"},
                                 school: {"motor_vehicle:conditional": "no @ (Mo-Fr 08:15-09:15,14:45-15:45)"}}[o.id])
                    w.add(o.replace(tags=tags))
                else:
                    w.add(o)
            for o in planted:
                w.add(o)
    (out / "planted.txt").write_text(str(spoiled))
    (out / "school.txt").write_text(str(school))


def backup(out):
    """OUT/sites/older: last week's Wells in two parts. OUT/sites/day: three days of changes, the last renames a road."""
    import hashlib
    import osmium
    out = Path(out)
    older, day = out / "sites/older", out / "sites/day/000/000"
    older.mkdir(parents=True, exist_ok=True)
    day.mkdir(parents=True, exist_ok=True)
    raw, parts = (out / "old.osm.pbf").read_bytes(), []
    for i, piece in enumerate((raw[:len(raw) // 2], raw[len(raw) // 2:])):
        (older / f"part-{i}").write_bytes(piece)
        parts.append({"name": f"part-{i}", "sha256": hashlib.sha256(piece).hexdigest()})
    today = datetime.datetime.now(datetime.timezone.utc).date()
    ago = lambda days: (today - datetime.timedelta(days=days)).isoformat()
    (older / "manifest.json").write_text(json.dumps({"parts": parts, "source_replication_timestamp": ago(2) + "T21:21:21+00:00"}))
    (out / "sites/day/state.txt").write_text("sequenceNumber=9\n")
    for n in range(4, 10):
        (day / f"{n:03d}.state.txt").write_text(f"sequenceNumber={n}\ntimestamp={ago(9 - n)}T00\\:00\\:00Z\n")
        changes = day / f"{n:03d}.osc.gz"
        changes.unlink(missing_ok=True)
        with osmium.SimpleWriter(str(changes)) as w:
            for o in osmium.FileProcessor(str(out / "old.osm.pbf")):
                if n == 9 and o.is_way() and o.tags.get("highway") == "residential" and o.tags.get("name"):
                    w.add(o.replace(tags=dict(o.tags, name="Backup Road"), version=o.version + 1))
                    break


def after(out):
    out = Path(out)
    planted = (out / "planted.txt").read_text()
    assert any(r.split("\t")[:2] == ["impossible speed limit", planted] for r in (out / "errors.tsv").read_text().splitlines()), "the planted mistake was missed"
    sys.path.insert(0, str(Path(__file__).parent))
    import publish
    import summary
    new = json.loads((out / "new-summary.json").read_text())
    lost = json.loads((out / "new-summary.json").read_text())
    lost["km"] = {k: v * 0.5 for k, v in new["km"].items()}
    lost["joined_up"] //= 2
    assert summary.compare(new, lost), "half the roads went and nothing was said"
    (out / "publish" / "summary.json").write_text(json.dumps(new))
    publish.make_routing("routing-20260101", "2026-01-01", out / "old", out / "new", out / "publish", {"steps": []})
    made = json.loads((out / "publish" / "routing.json").read_text())
    assert [f["name"] for f in made["files"]] == ["uk.dmcore", "uk.dmcore.ways", "uk-cameras.tsv", "uk-lanes.tsv"]
    # What older apps do not know is not where they would fetch it.
    raw = (out / "new" / "uk-walk.dmwalk").read_bytes()
    assert raw[:8] == b"DMWALK01" and int.from_bytes(raw[12:16], "little") > 0 and int.from_bytes(raw[24:28], "little") >= 2, "the footpath is missing"
    raw = (out / "new" / "uk-heights.dmhigh").read_bytes()
    assert raw[:8] == b"DMHIGH01" and raw[-4] == 18, "the building of three storeys is missing"   # 9 m
    assert [f["name"] for f in made["optional"]] == ["uk-timed.tsv", "uk-walk.dmwalk", "uk-heights.dmhigh", "uk-spots.tsv"]
    assert [s["name"] for s in made["steps"]] == ["uk.dmcore", "uk.dmcore.ways"] and made["summary"] == "summary.json"


if __name__ == "__main__":
    {"parts": parts, "weeks": weeks, "backup": backup, "timed": timed, "after": after}[sys.argv[1]](*sys.argv[2:])
