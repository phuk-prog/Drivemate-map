#!/usr/bin/env python3
"""Build DriveMate region packs for the whole UK from one exact UK OSM source.

The UK is covered by a fixed grid of base cells (0.5 degrees of longitude by 0.3 of latitude, about 33 km).
Each base cell is cut from the UK extract; cells with no roads (sea) are skipped, and any cell whose filtered
data is too big for one pack is split into quarters, again and again, until each piece fits. Every resulting
piece becomes one pack built exactly as the Stockport pack is (same compiler, geometry proof and packaging),
so the phone gets the same road data, lane links and camera directions anywhere in the UK.

The work is split into shards (one CI job each); a shard handles every N-th base cell.

  uk_region_packs.py cells --shards 16                       # base cells per shard (JSON)
  uk_region_packs.py build --pbf uk.osm.pbf --source-tag T --source-sha256 S --tag dmregion-uk-X \\
                           --shard 3 --shards 16 --out out    # packs and catalog entries for one shard
"""
import argparse, hashlib, json, math, shutil, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

UK = (-8.25, 49.85, 1.85, 60.95)          # west, south, east, north
CELL_LON, CELL_LAT = 0.5, 0.3
SPLIT_BYTES = 6_000_000                   # filtered PBF above this is split (keeps its XML well under the 160 MB cap)
MAX_DEPTH = 4                             # a base cell splits into at most 4^4 pieces (about 2 km)


def base_cells():
    """[(id, (w, s, e, n))] for the UK grid, west to east then south to north."""
    out = []
    cols = math.ceil((UK[2] - UK[0]) / CELL_LON - 1e-9)
    rows = math.ceil((UK[3] - UK[1]) / CELL_LAT - 1e-9)
    for r in range(rows):
        for c in range(cols):
            w = round(UK[0] + c * CELL_LON, 4); s = round(UK[1] + r * CELL_LAT, 4)
            out.append(("uk-%02d-%02d" % (c, r), (w, s, round(w + CELL_LON, 4), round(s + CELL_LAT, 4))))
    return out


def shard_cells(shard, shards):
    return [cell for i, cell in enumerate(base_cells()) if i % shards == shard]


def quarters(cell_id, box):
    """The four quarters of a cell: id-0 south-west, -1 south-east, -2 north-west, -3 north-east."""
    w, s, e, n = box
    mx, my = round((w + e) / 2, 6), round((s + n) / 2, 6)
    return [(cell_id + "-0", (w, s, mx, my)), (cell_id + "-1", (mx, s, e, my)),
            (cell_id + "-2", (w, my, mx, n)), (cell_id + "-3", (mx, my, e, n))]


def bbox_text(box):
    return ",".join("%.6f" % v for v in box)


EXTRACT_BATCH = 6                         # cells per osmium pass: complete_ways keeps per-cell node sets in memory,
                                          # and ~47 cells at once over the whole UK ran a 16 GB runner out of memory


def batches(cells, size=EXTRACT_BATCH):
    return [cells[i:i + size] for i in range(0, len(cells), size)]


def multi_extract(src, cells, folder):
    """Cut cells from one file, a few per osmium pass to bound memory. Returns {id: path}."""
    folder.mkdir(parents=True, exist_ok=True)
    for n, group in enumerate(batches(list(cells))):
        config = {"directory": str(folder), "extracts": [
            {"output": cid + ".osm.pbf", "bbox": list(box), "output_format": "pbf"} for cid, box in group]}
        cfg = folder / ("extracts-%d.json" % n)
        cfg.write_text(json.dumps(config))
        subprocess.run(["osmium", "extract", "-c", str(cfg), "-s", "complete_ways", "--overwrite", str(src)], check=True)
    return {cid: folder / (cid + ".osm.pbf") for cid, _ in cells}


def road_ways(pbf):
    """Number of ways in a filtered file (0 means no roads or map layers: sea)."""
    out = subprocess.run(["osmium", "fileinfo", "-e", "-g", "data.count.ways", str(pbf)],
                         check=True, capture_output=True, text=True).stdout.strip()
    return int(out or 0)


def plan(cell_id, box, clip, work, depth, decide):
    """Leaves [(id, box, clip)] for one cell: skipped when empty, split while too big.
    decide(clip) -> 'skip' | 'split' | 'build' (osmium in production, a stub in tests)."""
    verdict = decide(clip, depth)
    if verdict == "skip":
        return []
    if verdict == "build":
        return [(cell_id, box, clip)]
    parts = quarters(cell_id, box)
    clips = multi_extract(clip, parts, work / cell_id)
    leaves = []
    for pid, pbox in parts:
        leaves += plan(pid, pbox, clips[pid], work, depth + 1, decide)
    return leaves


def osmium_decide(clip, depth):
    from prepare_stockport_unified import filter_clip
    filtered = clip.with_suffix(".filtered.pbf")
    filter_clip(clip, filtered)
    try:
        if road_ways(filtered) == 0:
            return "skip"
        if filtered.stat().st_size > SPLIT_BYTES and depth < MAX_DEPTH:
            return "split"
        return "build"
    finally:
        filtered.unlink(missing_ok=True)


LEAF_MEMORY = 9 * 1024 ** 3               # one pack build may use at most this much (the runner has 16 GB)
RETRY_DEPTH = 6                           # a pack that runs out of memory is split again, down to this depth


def depth_of(leaf_id):
    return len(leaf_id.split("-")) - 3


def _limit_memory():
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (LEAF_MEMORY, LEAF_MEMORY))


def build_leaf(leaf, lbox, lclip, work, args):
    """Builds one pack in its own memory-capped process, so a pack that is too dense fails alone (and is
    split again) instead of starving the runner. Returns ('ok', entry) | ('noroads', None) | ('memory', err)
    | ('failed', err)."""
    region = work / "packs" / leaf
    cmd = [sys.executable, str(Path(__file__).resolve()), "leaf", "--clip", str(lclip), "--region-dir", str(region),
           "--id", leaf, "--bbox=" + bbox_text(lbox), "--source-tag", args.source_tag,
           "--source-sha256", args.source_sha256, "--tag", args.tag, "--out", str(args.out)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, preexec_fn=_limit_memory, timeout=3600)
    except subprocess.TimeoutExpired:
        return "failed", "timed out"
    finally:
        shutil.rmtree(region, ignore_errors=True)
    err = (r.stderr or "")[-600:]
    if r.returncode == 0:
        return "ok", json.loads(r.stdout.strip().splitlines()[-1])
    if "Routable graph empty" in err:
        return "noroads", None
    if r.returncode < 0 or "MemoryError" in err or "std::bad_alloc" in err or "Cannot allocate memory" in err:
        return "memory", err
    return "failed", err


def load_hints(path):
    """Pack ids that ran out of memory on earlier runs. Missing or unreadable file means no hints."""
    try:
        return set(json.loads(Path(path).read_text())["splitLeaves"])
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def merge_hints(*sets):
    """Union of every run's learned splits, so a pack that once ran out of memory is split up front later."""
    out = set()
    for s in sets:
        out |= set(s)
    return sorted(out)


# Files whose logic decides what a pack contains. A change to any of them rebuilds every pack once.
BUILDER_FILES = ("prepare_stockport_unified.py", "compile_dmtiles.py", "package_native_region.py",
                 "verify_unified_geometry.py", "build_uk_roads.py", "build_roadside_points.py",
                 "build_traffic_signals.py")


def builder_fingerprint():
    h = hashlib.sha256()
    for name in BUILDER_FILES:
        f = Path(__file__).resolve().parent / name
        h.update(name.encode() + b"\0" + (f.read_bytes() if f.is_file() else b"") + b"\0")
    return h.hexdigest()


def cell_hash(clip):
    """Fingerprint of everything a pack of this cell is built from: the filtered road and map-layer data of the
    base-cell extract (cut with complete_ways, so a way crossing into a neighbour is in both cells) plus the
    builder code. Version, time and user metadata are left out: only a real change in data moves it."""
    from prepare_stockport_unified import filter_clip
    filtered = Path(clip).with_suffix(".hash.pbf")
    filter_clip(clip, filtered)
    try:
        h = hashlib.sha256(builder_fingerprint().encode())
        with subprocess.Popen(["osmium", "cat", str(filtered), "-f", "opl,add_metadata=false", "-o", "-"],
                              stdout=subprocess.PIPE) as p:
            for chunk in iter(lambda: p.stdout.read(1 << 20), b""):
                h.update(chunk)
        if p.returncode:
            raise subprocess.CalledProcessError(p.returncode, "osmium cat")
        return h.hexdigest()
    finally:
        filtered.unlink(missing_ok=True)


def previous_by_cell(path):
    """{base cell id: [catalog entries]} from the last published catalog (empty when missing or unreadable)."""
    try:
        regions = json.loads(Path(path).read_text())["regions"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    out = {}
    for r in regions:
        if isinstance(r, dict) and r.get("cellId"):
            out.setdefault(r["cellId"], []).append(r)
    return out


def carried_entries(prev_entries, content, source_sha256):
    """The previous packs of a cell when its data fingerprint is unchanged, re-stamped as verified against the new
    source (their own parentSourceSha256 stays what they were really built from); otherwise None."""
    if not prev_entries or any(e.get("cellContentSha256") != content for e in prev_entries):
        return None
    return [dict(e, verifiedForSourceSha256=source_sha256) for e in prev_entries]


def build(args):
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    cells = shard_cells(args.shard, args.shards)
    prev_file = getattr(args, "previous", None)
    previous = previous_by_cell(prev_file) if isinstance(prev_file, str) else {}
    carried = 0
    entries, failures, skipped = [], [], []
    hints = load_hints(args.hints) if getattr(args, "hints", None) else set()
    learned = set()
    with tempfile.TemporaryDirectory(prefix="dm-uk-cells-") as tmp:
        work = Path(tmp)
        clips = multi_extract(Path(args.pbf), cells, work / "base")
        for cid, box in cells:
            content = cell_hash(clips[cid])
            kept = carried_entries(previous.get(cid), content, args.source_sha256)
            if kept is not None:                          # data unchanged: keep the published packs, build nothing
                entries += kept
                carried += len(kept)
                clips[cid].unlink(missing_ok=True)
                continue
            first, failed_before = len(entries), len(failures)
            queue = plan(cid, box, clips[cid], work, 0, osmium_decide)
            # The base clip is itself the leaf when the cell needs no splitting: it is removed after its pack is
            # built (below), not here, or the pack build would run on a missing file.
            if not any(Path(l[2]) == clips[cid] for l in queue):
                clips[cid].unlink(missing_ok=True)
            while queue:
                leaf, lbox, lclip = queue.pop(0)
                if leaf in hints and depth_of(leaf) < RETRY_DEPTH:      # known too dense: split without trying
                    print("::notice::%s split up front (hint from an earlier run)" % leaf, flush=True)
                    parts = quarters(leaf, lbox)
                    pclips = multi_extract(lclip, parts, work / leaf)
                    queue = [(pid, pbox, pclips[pid]) for pid, pbox in parts] + queue
                    lclip.unlink(missing_ok=True)
                    continue
                print("Building %s %s" % (leaf, bbox_text(lbox)), flush=True)
                state, value = build_leaf(leaf, lbox, lclip, work, args)
                if state == "memory" and depth_of(leaf) < RETRY_DEPTH:
                    print("::notice::%s needs too much memory; splitting it" % leaf, flush=True)
                    learned.add(leaf)
                    parts = quarters(leaf, lbox)
                    pclips = multi_extract(lclip, parts, work / leaf)
                    queue = [(pid, pbox, pclips[pid]) for pid, pbox in parts] + queue
                elif state == "ok":
                    entries.append(value)
                elif state == "noroads":                  # coast, sea or moor with map layers but no roads
                    skipped.append(leaf)
                else:                                     # one bad cell must not lose the rest of the UK
                    failures.append({"id": leaf, "error": str(value)[:300]})
                    print("::warning::Region %s failed: %s" % (leaf, str(value)[-200:]), flush=True)
                lclip.unlink(missing_ok=True)
            if len(failures) == failed_before:            # a cell with a failed pack is never treated as complete
                for e in entries[first:]:
                    e["cellId"], e["cellContentSha256"] = cid, content
    (out / ("shard-%02d.json" % args.shard)).write_text(json.dumps({"entries": entries, "failures": failures, "noRoads": skipped,
                                                                    "splitLeaves": merge_hints(hints, learned)}, indent=1) + "\n")
    print("Shard %d: %d packs (%d kept unchanged), %d without roads, %d failed" % (
        args.shard, len(entries), carried, len(skipped), len(failures)), flush=True)


def leaf(args):
    from prepare_stockport_unified import build_from_clip
    from package_native_region import pack
    build_from_clip(Path(args.clip), Path(args.region_dir), args.id, args.bbox, args.source_tag, args.source_sha256, "uk-region")
    print(json.dumps(pack(Path(args.region_dir), Path(args.out), args.tag, args.source_sha256)))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cells"); c.add_argument("--shards", type=int, default=16)
    b = sub.add_parser("build")
    for k in ("--pbf", "--source-tag", "--source-sha256", "--tag", "--out"): b.add_argument(k, required=True)
    b.add_argument("--hints", default=None, help="JSON file of pack ids that ran out of memory before")
    b.add_argument("--previous", default=None, help="last published catalog.json: cells whose data is unchanged are kept, not rebuilt")
    b.add_argument("--shard", type=int, required=True); b.add_argument("--shards", type=int, required=True)
    l = sub.add_parser("leaf")
    for k in ("--clip", "--region-dir", "--id", "--bbox", "--source-tag", "--source-sha256", "--tag", "--out"): l.add_argument(k, required=True)
    a = p.parse_args(argv)
    if a.cmd == "cells":
        print(json.dumps({str(i): [cid for cid, _ in shard_cells(i, a.shards)] for i in range(a.shards)}))
    elif a.cmd == "leaf":
        leaf(a)
    else:
        build(a)


if __name__ == "__main__":
    main()
