#!/usr/bin/env python3
"""building_heights.py UK.osm.pbf OUT.dmhigh [PICTURES.npz]

How high buildings are, for the ones OpenStreetMap says it of: their height, or the storeys counted by a mapper at 3 m each.
Nothing is guessed: a building without either is only in the file when picture_heights.py found a height for it. The map pictures have the
outlines; this has a point in each building (in each square of the map, for one that lies across several) and its height.

File (little endian): "DMHIGH01", int32 days since 1970, int32 squares; keys of the squares (int64, y << 32 | x, zoom 14);
the first entry of each (int32, squares + 1); entries uint32: x << 20 | y << 8 | height, places in 4096ths of the square.
Height: half metres up to 100 m, then 200 + steps of 4 m.
Map data (c) OpenStreetMap contributors, ODbL 1.0.
"""
import datetime
import math
import re
import struct
import sys
from collections import Counter
from pathlib import Path

SIDE = 1 << 14
LEAST, MOST = 2.5, 320.0
STOREY = 3.0


def metres(text):
    """"12", "12.5 m" or 39'4" in metres, or None."""
    t = (text or "").strip().lower().replace(",", ".")
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:m|metres?|meters?)?", t):
        return float(m[1])
    if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:'|ft|feet)\s*(?:(\d+)\s*(?:\"|in)?)?", t):
        return float(m[1]) * 0.3048 + int(m[2] or 0) * 0.0254
    return None


def height_of(tags):
    """(metres, "height" or "storeys"), or None when the map does not say, or says what cannot be."""
    h, how = metres(tags.get("height")) or metres(tags.get("building:height")), "height"
    if h is None:
        try:
            storeys = float(tags.get("building:levels", ""))
            roof = float(tags.get("roof:levels", 0) or 0)
        except ValueError:
            return None
        if not 1 <= storeys <= 75 or not 0 <= roof <= 5:
            return None
        h, how = (storeys + roof / 2) * STOREY, "storeys"
    return (h, how) if LEAST <= h <= MOST else None


def code(h):
    return min(200, round(h * 2)) if h <= 100 else min(255, 200 + round((h - 100) / 4))


def inside(rings, west, north, east, south):
    """A point in the shape and in the box: halfway along the widest part of it, on the line across its middle; or None."""
    ys = [y for x, y in rings[0]]
    top, bottom = max(min(ys), north), min(max(ys), south)
    for part in (0.5, 0.31, 0.71):
        y = top + (bottom - top) * part
        cuts = sorted(a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]) for r in rings for a, b in zip(r, r[1:] + r[:1]) if (a[1] > y) != (b[1] > y))
        best = max(((min(b, east) - max(a, west), max(a, west), min(b, east)) for a, b in zip(cuts[::2], cuts[1::2])), default=(0, 0, 0))
        if best[0] > 0.00005:
            return (best[1] + best[2]) / 2, y
    return None


def main(source, out, pictures=None):
    import osmium
    squares, count = {}, Counter()

    def place(lon, lat):
        s = math.sin(math.radians(lat))
        return (lon + 180) / 360 * SIDE, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * SIDE

    class Buildings(osmium.SimpleHandler):
        def area(self, a):
            if a.tags.get("building", "no") == "no" or a.tags.get("location") == "underground":
                return
            h = height_of(dict(a.tags))
            count["said something" if h is None else h[1]] += 1
            if h is None:
                return
            for outer in a.outer_rings():
                try:
                    rings = [[place(n.lon, n.lat) for n in ring][:-1] for ring in [outer, *a.inner_rings(outer)]]
                except osmium.InvalidLocationError:
                    continue
                if len(rings[0]) < 3:
                    continue
                xs, ys = zip(*rings[0])
                for x in range(int(min(xs)), int(max(xs)) + 1):
                    for y in range(int(min(ys)), int(max(ys)) + 1):
                        p = inside(rings, x, y, x + 1, y + 1)
                        if p:
                            at = (min(4095, int((p[0] - x) * 4096)), min(4095, int((p[1] - y) * 4096)))
                            squares.setdefault(y << 32 | x, set()).add(at[0] << 20 | at[1] << 8 | code(h[0]))

    Buildings().apply_file(source, locations=True, idx="flex_mem")
    if pictures:
        import numpy as np
        with np.load(pictures) as more:
            for x, y, h in zip(more["x"].tolist(), more["y"].tolist(), more["high"].tolist()):
                at = min(4095, int(x % 1 * 4096)) << 20 | min(4095, int(y % 1 * 4096)) << 8
                squares.setdefault(int(y) << 32 | int(x), set()).add(at | code(h))
                count["pictures"] += 1
    keys = sorted(squares)
    starts = [0]
    for k in keys:
        starts.append(starts[-1] + len(squares[k]))
    with open(out, "wb") as f:
        f.write(b"DMHIGH01" + struct.pack("<2i", (datetime.date.today() - datetime.date(1970, 1, 1)).days, len(keys)))
        f.write(struct.pack(f"<{len(keys)}q", *keys))
        f.write(struct.pack(f"<{len(starts)}i", *starts))
        for k in keys:
            f.write(struct.pack(f"<{len(squares[k])}I", *sorted(squares[k])))
    print(dict(count), "squares", len(keys), "entries", starts[-1], "bytes", Path(out).stat().st_size)


if __name__ == "__main__":
    main(*sys.argv[1:4])
