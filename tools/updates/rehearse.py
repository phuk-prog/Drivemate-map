#!/usr/bin/env python3
"""The checks behind rehearse.sh.

rehearse.py parts UPDATES_DIR      publish.py, summary.py and alarm.py on made-up lists
rehearse.py weeks WELLS.osm OUT    old.osm.pbf, and new.osm.pbf with a week's worth of changes and one planted mistake
rehearse.py after OUT              the planted mistake was found, and the lists for phones can be made
"""
import datetime
import json
import os
import sys
from pathlib import Path


def parts(folder):
    sys.path.insert(0, folder)
    import alarm
    import publish
    import summary

    # Ten weeks of steps are kept, joined up; older phones download the whole file.
    steps = [{"id": "a", "from": str(i), "to": str(i + 1)} for i in range(15)]
    assert [s["from"] for s in publish.chain(steps, "id", "a", "15")] == [str(i) for i in range(5, 15)]
    assert publish.chain(steps, "id", "b", "15") == []
    publish.current = lambda kind: {"date": "2026-12-17", "version": "20261217"}
    assert publish.due("routing", datetime.date(2026, 12, 23)) and not publish.due("packs", datetime.date(2026, 12, 22))
    publish.current = lambda kind: None
    assert publish.due("routing")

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
    camera = ways[slowed][1]   # Wells has none mapped, and the camera step rightly refuses an empty map
    for name in ("old", "new"):
        target = out / f"{name}.osm.pbf"
        target.unlink(missing_ok=True)
        with osmium.SimpleWriter(str(target)) as w:
            for o in osmium.FileProcessor(source):
                if o.is_node() and o.id == camera:
                    w.add(o.replace(tags={"highway": "speed_camera"}))
                elif name == "new" and o.is_way() and o.id in (slowed, spoiled, renamed):
                    tags = dict(o.tags)
                    tags.update({slowed: {"maxspeed": "20 mph"}, spoiled: {"maxspeed": "45"}, renamed: {"name": "Rehearsal Road"}}[o.id])
                    w.add(o.replace(tags=tags))
                else:
                    w.add(o)
    (out / "planted.txt").write_text(str(spoiled))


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
    assert [s["name"] for s in made["steps"]] == ["uk.dmcore", "uk.dmcore.ways"] and made["summary"] == "summary.json"


if __name__ == "__main__":
    {"parts": parts, "weeks": weeks, "after": after}[sys.argv[1]](*sys.argv[2:])
