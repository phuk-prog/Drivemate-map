#!/usr/bin/env python3
"""car_parks.py OUT.dmpark

The outlines of car parks, for the app to draw and to find the ways into: from OpenStreetMap, by way of Overture Maps' newest file (its rows for
the UK, some 1 GB, in two or three minutes). Small private ones are left out: a drive with a car on it is no car park to a stranger.
Where a way goes in is not in this file, but for the few entrances that are mapped as such: the app finds where a road crosses the outline.

File (little endian): "DMPARK01", int32 days since 1970, int32 cells, int32 size of a cell in millionths of a degree; keys of the cells (int64,
row << 32 | column, counted from 90 south and 180 west); the first byte of each (int32, cells + 1); then the car parks of a cell, by the middle of
their box, as varints: what it is (bits 0-1: open to all, for customers, private; 2-3: on the ground, multi-storey, underground or on a roof, beside
a street; 4-5: not known, free, to be paid; 6: not a car park but an entrance to one), the length of the name and the name, how many corners, and
the corners in millionths of a degree, zigzag, each from the one before, the first of all from the cell's corner.
Buildings and car parks (c) OpenStreetMap contributors, by Overture Maps Foundation, ODbL 1.0.
"""
import datetime
import math
import struct
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from picture_heights import BUCKET, EAST, NORTH, REGION, SOUTH, WEST, newest

CELL = 10_000
SHUT = {"private", "no", "permit", "residents", "employees", "delivery", "forestry", "agricultural", "military"}
SMALL, SMALL_SHUT = 40.0, 250.0   # square metres
ROUGH = 6e-6                      # degrees: half a metre is as near as an outline needs to be


def what(tags):
    """The number for what it is."""
    access = tags.get("motorcar") or tags.get("motor_vehicle") or tags.get("vehicle") or tags.get("access") or ""
    parts = {p.strip() for p in access.split(";")}
    who = 2 if parts & SHUT and not parts & {"yes", "customers"} else 1 if parts & {"customers", "destination"} else 0
    kind = {"multi-storey": 1, "underground": 2, "rooftop": 2, "street_side": 3, "lane": 3, "layby": 3, "on_kerb": 3, "half_on_kerb": 3}.get(tags.get("parking"), 0)
    fee = tags.get("fee")
    return who | kind << 2 | (0 if not fee else 1 if fee == "no" else 2) << 4


def in_the_uk(lat, lon):
    """Roughly: not France, nor most of Ireland."""
    return not (lat < 51.05 and lon > 1.45) and not (lon < -5.5 and 50.7 < lat < 54.0) and not (lon < -8.2 and lat < 56) and lat > 49.85


def varint(v):
    out = bytearray()
    while v > 127:
        out.append(v & 127 | 128)
        v >>= 7
    out.append(v)
    return bytes(out)


def zigzag(v):
    return varint(v << 1 if v >= 0 else (-v << 1) - 1)


def write(out, parks):
    """parks: (what, name, [(lat, lon), ...]), the corners once each."""
    cells = {}
    for w, name, corners in parks:
        at = [(round(lat * 1e6) + 90_000_000, round(lon * 1e6) + 180_000_000) for lat, lon in corners]
        at = [p for i, p in enumerate(at) if i == 0 or p != at[i - 1]]
        ys, xs = zip(*at)
        cells.setdefault(((min(ys) + max(ys)) // 2 // CELL, (min(xs) + max(xs)) // 2 // CELL), []).append((at, w, name.encode()[:120]))
    keys, starts, blob = sorted(cells), [0], bytearray()
    for y, x in keys:
        py, px = y * CELL, x * CELL
        for at, w, name in sorted(cells[y, x]):
            blob += varint(w) + varint(len(name)) + name + varint(len(at))
            for a, b in at:
                blob += zigzag(a - py) + zigzag(b - px)
                py, px = a, b
        starts.append(len(blob))
    with open(out, "wb") as f:
        f.write(b"DMPARK01" + struct.pack("<3i", (datetime.date.today() - datetime.date(1970, 1, 1)).days, len(keys), CELL))
        f.write(struct.pack(f"<{len(keys)}q", *(y << 32 | x for y, x in keys)))
        f.write(struct.pack(f"<{len(starts)}i", *starts))
        f.write(blob)
    return len(keys)


def main(out):
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.fs as fs
    import pyarrow.parquet as pq
    import shapely
    s3 = fs.S3FileSystem(anonymous=True, region=REGION)
    release = newest()
    files = [f.path for f in s3.get_file_info(fs.FileSelector(f"{BUCKET}/release/{release}/theme=base/type=infrastructure")) if f.path.endswith(".parquet")]

    def wanted(path):
        about = pq.ParquetFile(s3.open_input_file(path)).metadata
        for g in range(about.num_row_groups):
            group = about.row_group(g)
            box = {c.path_in_schema[5:]: c.statistics for c in map(group.column, range(group.num_columns)) if c.path_in_schema.startswith("bbox.")}
            if box["xmin"].min <= EAST and box["xmax"].max >= WEST and box["ymin"].min <= NORTH and box["ymax"].max >= SOUTH:
                yield path, g

    def read(where):
        t = pq.ParquetFile(s3.open_input_file(where[0])).read_row_group(where[1], columns=["class", "geometry", "names", "source_tags"], use_threads=False)
        t = t.filter(pc.is_in(t["class"], pa.array(["parking", "parking_entrance"])))
        found = []
        if not len(t):
            return found
        names, tags, kinds = t["names"].to_pylist(), t["source_tags"].to_pylist(), t["class"].to_pylist()
        for shape, name, tag, kind in zip(shapely.from_wkb(t["geometry"].combine_chunks().to_numpy(zero_copy_only=False)), names, tags, kinds):
            tag, name = dict(tag or ()), (name or {}).get("primary") or ""
            for part in shapely.get_parts(shape):
                middle = shapely.point_on_surface(part)
                lat, lon = shapely.get_y(middle), shapely.get_x(middle)
                if not in_the_uk(lat, lon):
                    continue
                w = what(tag)
                if kind == "parking_entrance" or part.geom_type == "Point":
                    if w & 3 != 2:
                        found.append((w | (64 if kind == "parking_entrance" else 0), name, [(lat, lon)]))
                elif part.geom_type == "Polygon":
                    ground = shapely.area(part) * 111195.0 ** 2 * math.cos(math.radians(lat))
                    if ground < (SMALL_SHUT if w & 3 == 2 else SMALL):
                        continue
                    ring = shapely.get_coordinates(shapely.get_exterior_ring(shapely.simplify(part, ROUGH)))[:-1]
                    if len(ring) >= 3:
                        found.append((w, name, [(y, x) for x, y in ring.tolist()]))
        return found

    def again(work, where):
        for k in range(5):
            try:
                return work(where)
            except OSError:
                if k == 4:
                    raise
                time.sleep(5 * (k + 1))

    with ThreadPoolExecutor(4) as many:
        groups = [g for some in many.map(lambda p: again(lambda q: list(wanted(q)), p), files) for g in some]
        parks = [p for some in many.map(lambda g: again(read, g), groups) for p in some]
    cells = write(out, parks)
    print("Overture", release, "car parks", len(parks), "cells", cells, dict(Counter(["open", "customers", "private"][p[0] & 3] for p in parks)),
          "entrances", sum(p[0] >= 64 for p in parks))


if __name__ == "__main__":
    main(sys.argv[1])
