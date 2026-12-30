#!/usr/bin/env python3
"""picture_heights.py OUT.npz

How high the buildings are that OpenStreetMap has no height for: measured from pictures from above by Microsoft, and matched to OpenStreetMap's
buildings by Overture Maps, whose newest file is read (only the rows and columns wanted: some 2 GB of 280, in a few minutes).
building_heights.py puts them in uk-heights.dmhigh.

The app gives a building without a height one that is usual for its size on the ground (usualHeightM in the app's heights.cpp). A height that is
about the same would say nothing new, so only those that are not are kept.

Against 292,000 buildings that a mapper gave storeys or a height, the pictures say 0.6 m less in the middle, which is added here; half are within
about a metre and nine in ten within 2.6 m. A house has a pitched roof, of which they see the mean and the app draws the top: 1.6 m for those.
They make tall buildings too low. The app takes the higher of two heights, so a mapper's word for a tall one stands.
Heights (c) Microsoft, buildings (c) OpenStreetMap contributors, by Overture Maps Foundation, all ODbL 1.0.
"""
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from building_heights import LEAST, SIDE, inside

BUCKET, REGION = "overturemaps-us-west-2", "us-west-2"
WEST, SOUTH, EAST, NORTH = -8.7, 49.8, 1.8, 60.9
LOW, PITCHED, NEWS = 0.6, 1.6, 1.5   # metres: what the pictures miss, the same for a house, and how far from the usual a height has to be to be kept


def usual(ground):
    """As usualHeightM in the app's engine/src/map/heights.cpp."""
    return np.select([ground < 12, ground < 45, ground < 260, ground < 900], [0, 2.6, 7.0, 8.5], 9.5)


def newest():
    names = urllib.request.urlopen(f"https://{BUCKET}.s3.amazonaws.com/?list-type=2&prefix=release/&delimiter=/", timeout=60).read().decode()
    return max(re.findall(r"<Prefix>release/(\d{4}-\d\d-\d\d\.\d+)/</Prefix>", names))


def places(lon, lat):
    s = np.sin(np.radians(lat))
    return (lon + 180) / 360 * SIDE, (0.5 - np.log((1 + s) / (1 - s)) / (4 * np.pi)) * SIDE


def points(shapes, high):
    """x, y (in squares of zoom 14) and metres: a point in each building, in each square it lies across."""
    import shapely
    middle = shapely.point_on_surface(shapes)
    x, y = places(shapely.get_x(middle), shapely.get_y(middle))
    west, south, east, north = shapely.bounds(shapes).T
    (x0, y1), (x1, y0) = places(west, south), places(east, north)
    ground = shapely.area(shapes) * 111195.0 ** 2 * np.cos(np.radians(south))
    high = high + np.where(ground < 260, PITCHED, LOW)
    news = (np.abs(high - usual(ground)) >= NEWS) & (high >= LEAST) & (ground >= 12)
    one = (np.floor(x0) == np.floor(x1)) & (np.floor(y0) == np.floor(y1))
    found = [np.column_stack([x, y, high])[news & one]]
    for i in np.nonzero(news & ~one)[0]:
        for part in shapely.get_parts(shapes[i]):
            px, py = places(*shapely.get_coordinates(shapely.get_exterior_ring(part)).T)
            ring = list(zip(px[:-1], py[:-1]))
            for sx in range(int(px.min()), int(px.max()) + 1):
                for sy in range(int(py.min()), int(py.max()) + 1):
                    if p := inside([ring], sx, sy, sx + 1, sy + 1):
                        found.append(np.array([[*p, high[i]]]))
    return np.concatenate(found)


def main(out):
    import pyarrow.compute as pc
    import pyarrow.fs as fs
    import pyarrow.parquet as pq
    import shapely
    s3 = fs.S3FileSystem(anonymous=True, region=REGION)
    release = newest()
    files = [f.path for f in s3.get_file_info(fs.FileSelector(f"{BUCKET}/release/{release}/theme=buildings/type=building")) if f.path.endswith(".parquet")]

    def read(path):
        """How many of the file's buildings are ours, and the points in them. One file at a time holds few rows in memory at once."""
        file = pq.ParquetFile(s3.open_input_file(path))
        about, count, found = file.metadata, 0, [np.zeros((0, 3))]
        for g in range(about.num_row_groups):
            group = about.row_group(g)
            box = {c.path_in_schema[5:]: c.statistics for c in map(group.column, range(group.num_columns)) if c.path_in_schema.startswith("bbox.")}
            if box["xmin"].min > EAST or box["xmax"].max < WEST or box["ymin"].min > NORTH or box["ymax"].max < SOUTH:
                continue
            t = file.read_row_group(g, columns=["height", "geometry", "sources.list.element.dataset", "sources.list.element.property"], use_threads=False)
            sources = t["sources"].combine_chunks()
            said, starts = sources.values, sources.offsets.to_numpy()[:-1]
            # OpenStreetMap's outline, with the height from Microsoft.
            outline = np.asarray(pc.equal(said.field("dataset"), "OpenStreetMap").fill_null(False))
            pictures = np.asarray(pc.and_(pc.equal(said.field("dataset"), "Microsoft ML Buildings"), pc.equal(said.field("property"), "/properties/height")).fill_null(False))
            any_of = lambda flags: np.add.reduceat(np.append(flags, False).astype(int), starts) > 0
            high = t["height"].to_numpy(zero_copy_only=False).astype(float)
            keep = np.nonzero(any_of(outline) & any_of(pictures) & ~np.isnan(high))[0]
            if len(keep):
                count += len(keep)
                found.append(points(shapely.from_wkb(t["geometry"].combine_chunks().take(keep).to_numpy(zero_copy_only=False)), high[keep]))
        return count, np.concatenate(found)

    def again(path):
        for k in range(5):
            try:
                return read(path)
            except OSError:
                if k == 4:
                    raise
                time.sleep(5 * (k + 1))

    with ThreadPoolExecutor(4) as many:
        got = list(many.map(again, files))
    known = np.concatenate([p for n, p in got])
    print("Overture", release, "buildings with a height from pictures", sum(n for n, p in got), "kept", len(known))
    with open(out, "wb") as f:
        np.savez_compressed(f, x=known[:, 0], y=known[:, 1], high=known[:, 2].astype(np.float32))


if __name__ == "__main__":
    main(sys.argv[1])
