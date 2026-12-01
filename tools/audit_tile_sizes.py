#!/usr/bin/env python3
"""Audit a PMTiles v3 vector map for tiles too dense for the phone to draw.

The Android decoder reads at most MAX_FEATURES features and MAX_VERTICES vertices per tile
(NativeMvtDecoder in Drivemate-app). It now draws what fits instead of dropping the tile, but anything past the
limit is missing on screen, so the build reports every tile over (or near) the limit with its z/x/y.

Standard library only. Usage:
  audit_tile_sizes.py MAP.pmtiles [--report report.json] [--fail-over-limit]
"""
import argparse, gzip, json, sys, zlib
from pathlib import Path

MAX_FEATURES = 64000      # keep in step with NativeMvtDecoder.MAX_FEATURES (Drivemate-app 2.3.12)
MAX_VERTICES = 240000     # keep in step with NativeMvtDecoder.MAX_VERTICES
NEAR = 0.8                # also report tiles at 80 % of a limit


def varint(buf, pos):
    result = shift = 0
    while True:
        b = buf[pos]; pos += 1
        result |= (b & 0x7F) << shift
        if b < 0x80: return result, pos
        shift += 7
        if shift > 63: raise ValueError("Bad varint")


def decompress(data, kind):
    if kind in (0, 1): return data            # unknown / none
    if kind == 2: return gzip.decompress(data)
    if kind == 3: raise ValueError("Brotli tiles are not supported by the app either")
    if kind == 4: raise ValueError("Zstd tiles are not supported by the app either")
    raise ValueError("Unknown compression %d" % kind)


def header(raw):
    if raw[:7] != b"PMTiles" or raw[7] != 3: raise ValueError("Not a PMTiles v3 file")
    u = lambda i: int.from_bytes(raw[8 + i * 8:16 + i * 8], "little")
    return {"root_offset": u(0), "root_length": u(1), "leaf_offset": u(4), "data_offset": u(6),
            "internal_compression": raw[97], "tile_compression": raw[98], "tile_type": raw[99],
            "min_zoom": raw[100], "max_zoom": raw[101]}


def directory(data):
    n, pos = varint(data, 0)
    ids, runs, lengths, offsets = [], [], [], []
    last = 0
    for _ in range(n):
        d, pos = varint(data, pos); last += d; ids.append(last)
    for _ in range(n):
        r, pos = varint(data, pos); runs.append(r)
    for _ in range(n):
        l, pos = varint(data, pos); lengths.append(l)
    for i in range(n):
        o, pos = varint(data, pos)
        offsets.append(offsets[i - 1] + lengths[i - 1] if o == 0 and i > 0 else o - 1)
    return list(zip(ids, runs, lengths, offsets))


def entries(f, h):
    """Every (tile_id, run_length, data offset, length) in the archive, following leaf directories."""
    def read(off, length):
        f.seek(off); return f.read(length)
    stack = [(h["root_offset"], h["root_length"])]
    while stack:
        off, length = stack.pop()
        for tid, run, ln, o in directory(decompress(read(off, length), h["internal_compression"])):
            if run == 0: stack.append((h["leaf_offset"] + o, ln))
            else: yield tid, run, h["data_offset"] + o, ln


def zxy(tile_id):
    acc, z = 0, 0
    while True:
        n = 1 << (2 * z)
        if acc + n > tile_id: break
        acc += n; z += 1
    pos, size, x, y, s = tile_id - acc, 1 << z, 0, 0, 1
    while s < size:                     # Hilbert curve index -> x, y
        rx = 1 & (pos // 2); ry = 1 & (pos ^ rx)
        if ry == 0:
            if rx == 1: x, y = s - 1 - x, s - 1 - y
            x, y = y, x
        x += s * rx; y += s * ry; pos //= 4; s *= 2
    return z, x, y


def fields(buf, start=0, end=None):
    """Protobuf (field, wire type, value) triples; length-delimited values are (start, end) slices."""
    pos, end = start, len(buf) if end is None else end
    while pos < end:
        key, pos = varint(buf, pos); field, wire = key >> 3, key & 7
        if wire == 0: v, pos = varint(buf, pos); yield field, wire, v
        elif wire == 2: ln, pos = varint(buf, pos); yield field, wire, (pos, pos + ln); pos += ln
        elif wire == 1: pos += 8
        elif wire == 5: pos += 4
        else: raise ValueError("Unsupported wire type %d" % wire)


def count_tile(mvt):
    """(features, vertices, {layer: features}) of one Mapbox Vector Tile."""
    features = vertices = 0
    per_layer = {}
    for field, wire, layer in fields(mvt):
        if field != 3 or wire != 2: continue
        name, n = "", 0
        for lf, lw, v in fields(mvt, *layer):
            if lf == 1 and lw == 2: name = mvt[v[0]:v[1]].decode("utf8", "replace")
            elif lf == 2 and lw == 2:
                n += 1
                for ff, fw, g in fields(mvt, *v):
                    if ff != 4 or fw != 2: continue
                    pos, end = g
                    while pos < end:
                        cmd, pos = varint(mvt, pos)
                        cid, cnt = cmd & 7, cmd >> 3
                        if cid in (1, 2):
                            vertices += cnt
                            for _ in range(cnt * 2): _, pos = varint(mvt, pos)
        features += n; per_layer[name] = per_layer.get(name, 0) + n
    return features, vertices, per_layer


def first_id(z):
    return sum(1 << (2 * i) for i in range(z))


def audit(path, near=NEAR, max_zoom=13):
    out = {"file": Path(path).name, "tiles": 0, "max_features": 0, "max_vertices": 0, "over_limit": [], "near_limit": []}
    with open(path, "rb") as f:
        h = header(f.read(127))
        if h["tile_type"] != 1: raise ValueError("Not a vector (MVT) tileset")
        stop = first_id(max_zoom + 1)     # z14 tiles cover small areas; dense low zooms are the risk
        for tid, run, off, ln in entries(f, h):
            if tid >= stop: continue
            f.seek(off)
            feats, verts, layers = count_tile(decompress(f.read(ln), h["tile_compression"]))
            out["tiles"] += run
            out["max_features"] = max(out["max_features"], feats); out["max_vertices"] = max(out["max_vertices"], verts)
            over = feats > MAX_FEATURES or verts > MAX_VERTICES
            if over or feats > MAX_FEATURES * near or verts > MAX_VERTICES * near:
                z, x, y = zxy(tid)
                top = sorted(layers.items(), key=lambda kv: -kv[1])[:4]
                (out["over_limit"] if over else out["near_limit"]).append(
                    {"z": z, "x": x, "y": y, "features": feats, "vertices": verts, "largest_layers": dict(top)})
    for k in ("over_limit", "near_limit"): out[k].sort(key=lambda t: -max(t["features"] / MAX_FEATURES, t["vertices"] / MAX_VERTICES))
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("pmtiles", nargs="+")
    p.add_argument("--report", type=Path)
    p.add_argument("--max-zoom", type=int, default=13, help="audit zoom levels up to this (default 13)")
    p.add_argument("--fail-over-limit", action="store_true", help="exit 1 when any tile is over the phone's limits")
    a = p.parse_args(argv)
    reports = [audit(x, max_zoom=a.max_zoom) for x in a.pmtiles]
    for r in reports:
        print("%s: %d tiles, max %d features / %d vertices, %d over limit, %d near" % (
            r["file"], r["tiles"], r["max_features"], r["max_vertices"], len(r["over_limit"]), len(r["near_limit"])), flush=True)
        for t in r["over_limit"][:20]:
            print("::warning::%s tile %d/%d/%d has %d features, %d vertices (phone limit %d / %d); largest layers %s" % (
                r["file"], t["z"], t["x"], t["y"], t["features"], t["vertices"], MAX_FEATURES, MAX_VERTICES, t["largest_layers"]), flush=True)
    if a.report: a.report.write_text(json.dumps({"limits": {"features": MAX_FEATURES, "vertices": MAX_VERTICES}, "files": reports}, indent=1) + "\n")
    return 1 if a.fail_over_limit and any(r["over_limit"] for r in reports) else 0


if __name__ == "__main__":
    sys.exit(main())
