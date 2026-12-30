#!/usr/bin/env python3
"""The lists phones read, and the releases behind them. Used by routing.sh, packs.sh and map-updates.yml.

publish.py due routing|packs                       prints yes when Monday's, Wednesday's or Friday's build has not been made yet
publish.py fetch-routing DIR                       the routing files phones have now (nothing before the first release)
publish.py make-routing RELEASE DAY OLD NEW OUT    parts and routing.json
publish.py list-packs REGIONS.json                 id and box of each region
publish.py fetch-pack ID OUT.pmtiles               the region phones have now; fails when there is none
publish.py make-packs RELEASE DAY REGIONS.json OUT  map-packs.json
publish.py upload routing|packs RELEASE DIR        the release first, then the list phones read, then old whole files go
publish.py keep-source UK.osm.pbf DAY              our own copy of the source, for when its site is down
"""
import base64
import datetime
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = "phuk-prog/Drivemate-map"
URL = f"https://github.com/{REPO}/releases/download/"
LISTS = {"routing": ("routing-latest", "routing.json"), "packs": ("map-packs-latest", "map-packs.json")}
CREDIT = "(c) OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright"
CHUNK = 100 * 1024 * 1024
OS_CREDIT = ". Contains OS data (c) Crown copyright and database right"
STEPS = 30           # how many small updates in a row a phone can catch up with: ten weeks of them
BUILD_DAYS = (0, 2, 4)   # Monday, Wednesday, Friday
OPTIONAL = ("uk-timed.tsv", "uk-walk.dmwalk", "uk-heights.dmhigh", "uk-chargers.tsv", "uk-doors.tsv", "uk-terrain.dmhill", "uk-parks.dmpark", "uk-spots.tsv", "uk-lanes-checked.tsv")
KEEP = 2             # releases that keep their whole files
MADE_BY = "Made by map-updates.yml."


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def read(url):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=300) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 or attempt == 3:
                raise
        except OSError:
            if attempt == 3:
                raise


def current(kind):
    """The list phones read now, or None before the first one."""
    tag, name = LISTS[kind]
    try:
        return json.loads(read(f"{URL}{tag}/{name}"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def day_of(kind, listing):
    if listing is None:
        return None
    text = listing["date"] if kind == "routing" else listing["version"]
    return datetime.date.fromisoformat(text[:10])   # "2026-12-24-2" is the second edition of that day


def edition(day, listing=None):
    """What to call a build of the map of `day`: the day, or "2026-12-24-2" when that day's map is published already.
    Phones fetch a map whose name is not the one they have."""
    listing = listing or current("routing")
    if listing is None or listing["date"][:10] != day:
        return day
    return f"{day}-{int(listing['date'][11:] or 1) + 1}"


def due(kind, today=None):
    day = day_of(kind, current(kind))
    if day is None:
        return True
    last = today or datetime.date.today()
    while last.weekday() not in BUILD_DAYS:
        last -= datetime.timedelta(days=1)
    # The newest map to be had is one or two days old when it is built. A night that failed is made up for on the next.
    return day < last - datetime.timedelta(days=2)


def chain(steps, name_key, name, target):
    """The steps that lead to `target`, newest last, at most STEPS of them."""
    by_end = {s["to"]: s for s in steps if s[name_key] == name}
    out = []
    while target in by_end and len(out) < STEPS:
        out.insert(0, by_end.pop(target))
        target = out[0]["from"]
    return out


def step(name_key, name, old_sha, new_sha, release, delta):
    return {name_key: name, "from": old_sha, "to": new_sha, "url": f"{URL}{release}/{Path(delta).name}",
            "bytes": Path(delta).stat().st_size, "sha256": sha256(delta)}


def pack(out, name, source):
    """A file as gzipped parts, as CoreDownloader.kt reads them."""
    whole, parts = hashlib.sha256(), []
    with open(source, "rb") as f:
        while chunk := f.read(CHUNK):
            whole.update(chunk)
            data = gzip.compress(chunk, 6, mtime=0)
            part = "%s.%03d.gz" % (name, len(parts))
            (out / part).write_bytes(data)
            parts.append({"name": part, "bytes": len(data), "raw": len(chunk), "sha256": hashlib.sha256(data).hexdigest()})
    return {"name": name, "bytes": Path(source).stat().st_size, "sha256": whole.hexdigest(), "parts": parts}


def fetch_routing(folder):
    listing = current("routing")
    if listing is None:
        print("no routing release yet")
        return
    folder = Path(folder)
    for f in listing["files"] + [listing["order"]]:
        if f["name"].endswith(".tsv"):
            continue
        with open(folder / f["name"], "wb") as out:
            for p in f["parts"]:
                data = read(listing["base"] + p["name"])
                if hashlib.sha256(data).hexdigest() != p["sha256"]:
                    raise SystemExit("damaged: " + p["name"])
                out.write(gzip.decompress(data))
        if sha256(folder / f["name"]) != f["sha256"]:
            raise SystemExit("damaged: " + f["name"])
    if "summary" in listing:
        (folder / "summary.json").write_bytes(read(listing["base"] + listing["summary"]))


def make_routing(release, day, old, new, out, listing=None):
    old, new, out = Path(old), Path(new), Path(out)
    listing = listing or current("routing") or {"steps": []}
    files = [pack(out, n, new / n) for n in ("uk.dmcore", "uk.dmcore.ways", "uk-cameras.tsv", "uk-lanes.tsv")]
    steps = []
    for f in files:
        delta = out / (f["name"] + ".delta")
        if delta.exists():
            fresh = step("name", f["name"], sha256(old / f["name"]), f["sha256"], release, delta)
            steps += (chain(listing["steps"], "name", f["name"], fresh["from"]) + [fresh])[-STEPS:]
    result = {"format": 1, "date": day, "base": f"{URL}{release}/", "attribution": CREDIT + (OS_CREDIT if (new / "uk-terrain.dmhill").exists() else ""), "files": files,
              # Files that an app from before them does not know, so it never fetches them. The map works without them.
              "optional": [pack(out, n, new / n) for n in OPTIONAL if (new / n).exists()],
              "order": pack(out, "uk.dmcore.order", new / "uk.dmcore.order"), "steps": steps}
    if (out / "summary.json").exists():
        result["summary"] = "summary.json"
    (out / "routing.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    print("whole:", sum(p["bytes"] for f in files + result["optional"] for p in f["parts"]), "bytes; from the one before:",
          sum(s["bytes"] for s in steps if s["url"].startswith(result["base"])))


def regions(path):
    return [r for r in json.loads(Path(path).read_text())["regions"] if not r.get("bundled")]


def fetch_pack(pack_id, out):
    found = [p for p in (current("packs") or {"packs": []})["packs"] if p["id"] == pack_id]
    if not found:
        raise SystemExit(1)
    Path(out).write_bytes(read(found[0]["urls"][0]))
    if sha256(out) != found[0]["sha256"]:
        raise SystemExit("damaged: " + pack_id)


def make_packs(release, day, region_file, out, listing=None):
    out = Path(out)
    listing = listing or current("packs") or {"packs": []}
    before = {p["id"]: p for p in listing["packs"]}
    packs, steps = [p for p in listing["packs"] if p.get("bundled")], []   # the one inside the app stays as it is
    for r in regions(region_file):
        f = out / (r["id"] + ".pmtiles")
        sha = sha256(f)
        packs.append({"id": r["id"], "name": r["name"], "bbox": r["bbox"], "minzoom": r["minzoom"], "maxzoom": r["maxzoom"],
                      "bundled": False, "version": day.replace("-", ""), "bytes": f.stat().st_size, "sha256": sha,
                      "urls": [f"{URL}{release}/{f.name}"]})
        delta = out / (r["id"] + ".delta")
        if delta.exists():
            fresh = step("id", r["id"], before[r["id"]]["sha256"], sha, release, delta)
            steps += (chain(listing.get("steps", []), "id", r["id"], fresh["from"]) + [fresh])[-STEPS:]
    result = {"schema": 1, "format": "pmtiles-v3", "tile_type": "mvt", "version": day.replace("-", ""), "attribution": CREDIT,
              "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "packs": packs, "steps": steps}
    (out / "map-packs.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")


def gh(*args):
    return subprocess.run(["gh", *args, "--repo", REPO], check=True, capture_output=True, text=True).stdout


def signed(path):
    """The list's signature beside it, as "<list>.sig", when there is a key to sign with (the Actions secret MAP_CATALOG_KEY); else None.
    It is checked against tools/map-catalog-public.pem, which is the key inside the app: a list signed with any other would stop every
    phone from updating, so then nothing is published. Once phones have seen a signed list they take no other: do not drop the key."""
    key = os.environ.get("MAP_CATALOG_KEY", "")
    if not key.strip():
        print("not signed: MAP_CATALOG_KEY is not set")
        return None
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from map_catalog import normalise_pem
    out = Path(str(path) + ".sig")
    with tempfile.TemporaryDirectory() as d:
        pem, raw = Path(d) / "key.pem", Path(d) / "sig"
        pem.touch(mode=0o600)
        pem.write_bytes(normalise_pem(key))
        subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(pem), "-out", str(raw), str(path)], check=True, capture_output=True)
        public = Path(__file__).resolve().parent.parent / "map-catalog-public.pem"
        if subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(public), "-signature", str(raw), str(path)], capture_output=True).returncode:
            raise SystemExit("MAP_CATALOG_KEY does not belong to tools/map-catalog-public.pem: nothing published")
        out.write_text(base64.b64encode(raw.read_bytes()).decode() + "\n")
    return out


def upload(kind, release, folder):
    tag, name = LISTS[kind]
    signature = signed(Path(folder) / name)
    files = sorted(str(f) for f in Path(folder).iterdir() if f.is_file())
    what = "routing files" if kind == "routing" else "detailed map regions"
    # What an upload that died halfway left behind. A finished release of the same day is never replaced.
    for old in json.loads(gh("release", "list", "--limit", "200", "--json", "tagName,isDraft")):
        if old["tagName"] == release:
            if not old["isDraft"]:
                raise SystemExit(f"{release} is published already")
            gh("release", "delete", release, "--yes")
    gh("release", "create", release, "--draft", "--title", release, "--notes",
       f"DriveMate {what}. {MADE_BY}\nMap data {CREDIT}.\nNot independently road-validated.")
    for f in files:
        gh("release", "upload", release, f)
    gh("release", "edit", release, "--draft=false", "--latest=false")
    listed = {a["name"]: a["size"] for a in json.loads(gh("release", "view", release, "--json", "assets"))["assets"]}
    for f in files:
        if listed.get(Path(f).name) != Path(f).stat().st_size:
            raise SystemExit("not uploaded whole: " + f)
    if subprocess.run(["gh", "release", "view", tag, "--repo", REPO], capture_output=True).returncode:
        gh("release", "create", tag, "--latest=false", "--title", tag, "--notes", f"Which {what} are newest. {MADE_BY}")
    # One call, so that a phone hardly ever finds the new list with the old signature; it then keeps its map and looks again later.
    gh("release", "upload", tag, *([str(signature)] if signature else []), str(Path(folder) / name), "--clobber")
    print("phones now see", release)
    tidy("routing-2" if kind == "routing" else "map-packs-2")


def keep_source(pbf, day):
    """The source map in parts under GitHub's 2 GiB limit, always in the same release. source.json goes last."""
    tag, folder = "uk-source-latest", Path(pbf).parent / "source"
    folder.mkdir(exist_ok=True)
    parts = []
    with open(pbf, "rb") as f:
        while chunk := f.read(CHUNK * 8):
            name = f"uk-{day}.part-{len(parts)}"
            (folder / name).write_bytes(chunk)
            parts.append({"name": name, "bytes": len(chunk), "sha256": sha256(folder / name)})
    (folder / "source.json").write_text(json.dumps({"date": day, "attribution": CREDIT, "parts": parts}, indent=1) + "\n")
    if subprocess.run(["gh", "release", "view", tag, "--repo", REPO], capture_output=True).returncode:
        gh("release", "create", tag, "--latest=false", "--title", tag, "--notes",
           f"The UK map the last build used, in case its site is down. {MADE_BY}\nMap data {CREDIT}.")
    before = [a["name"] for a in json.loads(gh("release", "view", tag, "--json", "assets"))["assets"]]
    for p in parts:
        gh("release", "upload", tag, str(folder / p["name"]), "--clobber")
    gh("release", "upload", tag, str(folder / "source.json"), "--clobber")
    for name in before:
        if name != "source.json" and name not in {p["name"] for p in parts}:
            gh("release", "delete-asset", tag, name, "--yes")


def tidy(prefix):
    """Whole files go from all but the newest releases made here. Their deltas stay: phones catch up with them."""
    made = [r["tagName"] for r in json.loads(gh("release", "list", "--limit", "200", "--json", "tagName,isDraft"))
            if r["tagName"].startswith(prefix) and not r["isDraft"]]
    ours = [t for t in sorted(made, reverse=True)
            if MADE_BY in json.loads(gh("release", "view", t, "--json", "body"))["body"]]
    for t in ours[KEEP:]:
        for a in json.loads(gh("release", "view", t, "--json", "assets"))["assets"]:
            if a["name"].endswith((".gz", ".pmtiles")):
                gh("release", "delete-asset", t, a["name"], "--yes")


def main(argv):
    what, args = argv[0], argv[1:]
    if what == "due":
        print("yes" if due(args[0]) else "no")
    elif what == "edition":
        print(edition(args[0]))
    elif what == "list-packs":
        for r in regions(args[0]):
            print(r["id"], ",".join(map(str, r["bbox"])))
    else:
        {"fetch-routing": fetch_routing, "make-routing": make_routing, "fetch-pack": fetch_pack, "make-packs": make_packs,
         "upload": upload, "keep-source": keep_source}[what](*args)


if __name__ == "__main__":
    main(sys.argv[1:])
