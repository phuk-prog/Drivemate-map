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
import argparse, hashlib, json, math, re, shutil, subprocess, sys, tempfile, zipfile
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
    full_error = r.stderr or ""
    err = full_error if len(full_error)<=1600 else full_error[:800]+"\n…\n"+full_error[-800:]
    if r.returncode == 0:
        return "ok", json.loads(r.stdout.strip().splitlines()[-1])
    if "Routable graph empty" in full_error:
        return "noroads", None
    if r.returncode in (-9,137) or any(marker in full_error for marker in ("MemoryError","std::bad_alloc","Cannot allocate memory")):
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


def builder_fingerprint():
    digest=hashlib.sha256()
    for path in sorted(Path(__file__).parent.glob("*.py")):
        if path.name.startswith("test_"):continue
        digest.update(path.name.encode());digest.update(b"\0");digest.update(path.read_bytes())
    return digest.hexdigest()


def resume_checkpoint(out,args):
    """Reuse only complete local pack files from the exact source, builder and shard identity."""
    path=out/("shard-%02d.json"%args.shard)
    if not getattr(args,"resume",False) or not path.is_file():return {},set(),set()
    if path.stat().st_size>8000000:raise ValueError("Resume report too large")
    report=json.loads(path.read_text())
    expected={"sourceSha256":args.source_sha256,"tag":args.tag,"shard":args.shard,"shards":args.shards,"builderSha256":builder_fingerprint()}
    if any(report.get(k)!=v for k,v in expected.items()):raise ValueError("Resume source/builder/shard identity mismatch")
    roots={cell for cell,_ in shard_cells(args.shard,args.shards)}
    def allowed(rid):
        return isinstance(rid,str) and re.fullmatch(r"uk-[0-9]{2}-[0-9]{2}(?:-[0-3]){0,6}",rid) and "-".join(rid.split("-")[:3]) in roots
    entries={}
    for entry in report.get("entries",[]):
        rid=entry.get("id")
        if (not allowed(rid) or rid in entries or entry.get("asset")!=rid+".zip" or entry.get("tag")!=args.tag
                or entry.get("parentSourceSha256")!=args.source_sha256 or type(entry.get("bytes")) is not int
                or not 0<entry["bytes"]<=160000000 or not re.fullmatch(r"[a-f0-9]{64}",entry.get("sha256", ""))):
            raise ValueError("Invalid resume entry")
        pack=out/entry["asset"]
        if not pack.is_file() or pack.stat().st_size!=entry["bytes"]:raise ValueError("Resume pack missing or wrong size")
        digest=hashlib.sha256()
        with pack.open("rb") as stream:
            for block in iter(lambda:stream.read(1024*1024),b""):digest.update(block)
        if digest.hexdigest()!=entry["sha256"]:raise ValueError("Resume pack checksum mismatch")
        with zipfile.ZipFile(pack) as archive:
            info=archive.getinfo("manifest.json")
            if info.file_size>2000000:raise ValueError("Resume manifest too large")
            raw=archive.read(info);manifest=json.loads(raw)
        if (hashlib.sha256(raw).hexdigest()!=entry.get("manifestSha256") or manifest.get("region_id")!=rid
                or manifest.get("parent_source_sha256")!=args.source_sha256):raise ValueError("Resume manifest identity mismatch")
        entries[rid]=entry
    skipped=set(report.get("noRoads",[]));hints=set(report.get("splitLeaves",[]))
    if not all(allowed(rid) for rid in skipped|hints) or skipped&entries.keys():raise ValueError("Invalid resume cell ids")
    return entries,skipped,hints


def build(args):
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    cells = shard_cells(args.shard, args.shards)
    restored,restored_empty,old_hints=resume_checkpoint(out,args)
    entries, failures, skipped = list(restored.values()), [], sorted(restored_empty)
    hints = load_hints(args.hints) if getattr(args, "hints", None) else set()
    hints |= old_hints
    learned = set()
    fingerprint=builder_fingerprint()
    def checkpoint(complete=False):
        report={"entries":entries,"failures":failures,"noRoads":skipped,"splitLeaves":merge_hints(hints,learned),
                "sourceSha256":args.source_sha256,"tag":args.tag,"shard":args.shard,"shards":args.shards,
                "builderSha256":fingerprint,"complete":complete}
        target=out/("shard-%02d.json"%args.shard);stage=target.with_suffix(".tmp")
        stage.write_text(json.dumps(report,indent=1)+"\n");stage.replace(target)
    checkpoint()
    with tempfile.TemporaryDirectory(prefix="dm-uk-cells-") as tmp:
        work = Path(tmp)
        clips = multi_extract(Path(args.pbf), cells, work / "base")
        for cid, box in cells:
            if cid in restored or cid in restored_empty:
                clips[cid].unlink(missing_ok=True);continue
            try:queue = plan(cid, box, clips[cid], work, 0, osmium_decide)
            except (OSError,ValueError,subprocess.SubprocessError) as error:
                failures.append({"id":cid,"error":str(error)[:300]});checkpoint();clips[cid].unlink(missing_ok=True);continue
            clips[cid].unlink(missing_ok=True)
            while queue:
                leaf, lbox, lclip = queue.pop(0)
                if leaf in restored or leaf in restored_empty:
                    lclip.unlink(missing_ok=True);continue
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
                checkpoint()
                lclip.unlink(missing_ok=True)
    checkpoint(complete=True)
    print("Shard %d: %d packs, %d without roads, %d failed" % (args.shard, len(entries), len(skipped), len(failures)), flush=True)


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
    b.add_argument("--resume",action="store_true",help="Reuse verified completed packs in --out from the exact same source/builder/shard")
    b.add_argument("--hints", default=None, help="JSON file of pack ids that ran out of memory before")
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
