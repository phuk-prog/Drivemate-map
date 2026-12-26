#!/usr/bin/env python3
"""terrain.py OUT.dmhill [terr50_gagg_gb.zip]

The height of the ground in Great Britain, from OS Terrain 50 (Ordnance Survey, Open Government Licence), on a grid of latitude and
longitude some 200 m apart: for the shade of hills on the map and for what a climb costs. Northern Ireland is not in it, and the file
says so by having nothing there. Without a zip it is fetched from Ordnance Survey and checked against the MD5 they give.

File (little endian): "DMHILL01"; doubles: south, west, step north, step east; int32: rows, columns, side of a block, blocks up, blocks
across; for each block (rows from the south) its number or -1 (int32); then the blocks, side x side int16 each, in quarter metres;
-32768: no height.
Contains OS data (c) Crown copyright and database right.
"""
import hashlib
import io
import json
import math
import struct
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import numpy as np

LIST = "https://api.os.uk/downloads/v1/products/Terrain50/downloads"
SOUTH, WEST, NORTH, EAST = 49.8, -8.75, 60.95, 1.85
STEP_N, STEP_E = 0.0018, 0.003   # 200 m, and 180 to 210 m
SIDE, NONE = 64, -32768


def fetch(to):
    offer = next(d for d in json.load(urllib.request.urlopen(LIST, timeout=60)) if d["format"].startswith("ASCII Grid") and d["area"] == "GB")
    with urllib.request.urlopen(offer["url"], timeout=600) as r, open(to, "wb") as f:
        while block := r.read(1 << 20):
            f.write(block)
    if hashlib.md5(Path(to).read_bytes()).hexdigest() != offer["md5"]:
        raise SystemExit("the heights did not come whole")


def british_grid(lat, lon):
    """Easting and northing (OSGB36) of WGS84 places, to some 5 m: Helmert, then Transverse Mercator, as in OS's guide."""
    phi, lam = np.radians(lat), np.radians(lon)
    a, b = 6378137.0, 6356752.314245
    e2 = 1 - b * b / (a * a)
    nu = a / np.sqrt(1 - e2 * np.sin(phi) ** 2)
    x, y, z = nu * np.cos(phi) * np.cos(lam), nu * np.cos(phi) * np.sin(lam), nu * (1 - e2) * np.sin(phi)
    s = 1 + 20.4894e-6
    rx, ry, rz = (math.radians(v / 3600) for v in (-0.1502, -0.2470, -0.8421))
    x, y, z = -446.448 + s * x - rz * y + ry * z, 125.157 + rz * x + s * y - rx * z, -542.060 - ry * x + rx * y + s * z
    a, b = 6377563.396, 6356256.909
    e2 = 1 - b * b / (a * a)
    p = np.hypot(x, y)
    phi = np.arctan2(z, p * (1 - e2))
    for _ in range(4):
        nu = a / np.sqrt(1 - e2 * np.sin(phi) ** 2)
        phi = np.arctan2(z + e2 * nu * np.sin(phi), p)
    lam = np.arctan2(y, x)
    f0, phi0, lam0, n0, e0 = 0.9996012717, math.radians(49), math.radians(-2), -100000.0, 400000.0
    n = (a - b) / (a + b)
    sin, cos, tan = np.sin(phi), np.cos(phi), np.tan(phi)
    nu = a * f0 / np.sqrt(1 - e2 * sin ** 2)
    rho = a * f0 * (1 - e2) / (1 - e2 * sin ** 2) ** 1.5
    eta2 = nu / rho - 1
    d, t = phi - phi0, phi + phi0
    m = b * f0 * ((1 + n + 1.25 * n**2 + 1.25 * n**3) * d - (3 * n + 3 * n**2 + 2.625 * n**3) * np.sin(d) * np.cos(t)
                  + (1.875 * n**2 + 1.875 * n**3) * np.sin(2 * d) * np.cos(2 * t) - 35 / 24 * n**3 * np.sin(3 * d) * np.cos(3 * t))
    l = lam - lam0
    north = m + n0 + nu / 2 * sin * cos * l**2 + nu / 24 * sin * cos**3 * (5 - tan**2 + 9 * eta2) * l**4 + nu / 720 * sin * cos**5 * (61 - 58 * tan**2 + tan**4) * l**6
    east = e0 + nu * cos * l + nu / 6 * cos**3 * (nu / rho - tan**2) * l**3 + nu / 120 * cos**5 * (5 - 18 * tan**2 + tan**4 + 14 * eta2 - 58 * tan**2 * eta2) * l**5
    return east, north


def read(path):
    """All of it as one array, 50 m apart, south first; NaN where there is no tile."""
    whole = np.full((26000, 14000), np.nan, np.float32)   # 1,300 km by 700 km
    tiles = 0
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if not name.endswith(".zip"):
                continue
            with zipfile.ZipFile(io.BytesIO(z.read(name))) as t:
                asc = next(n for n in t.namelist() if n.lower().endswith(".asc"))
                text = t.read(asc).decode()
            head, rows = {}, text.split("\n")
            while rows and rows[0][:1].isalpha():
                k, v = rows.pop(0).split()
                head[k.lower()] = float(v)
            grid = np.array(" ".join(rows).split(), np.float32).reshape(int(head["nrows"]), int(head["ncols"]))
            if head["cellsize"] != 50:
                raise SystemExit("not a grid of 50 m: " + name)
            if "nodata_value" in head:
                grid[grid == head["nodata_value"]] = np.nan
            r, c = int(head["yllcorner"] // 50), int(head["xllcorner"] // 50)
            whole[r:r + grid.shape[0], c:c + grid.shape[1]] = grid[::-1]
            tiles += 1
    if tiles < 2800:
        raise SystemExit(f"only {tiles} tiles of heights")
    return whole


def main(out, path=None):
    if path is None:
        path = Path(tempfile.mkdtemp()) / "t50.zip"
        fetch(path)
    whole = read(path)
    # Each place on our grid is the middle of the four squares of 50 m round it, so that a ditch or a bridge is not a hill.
    across, up = math.ceil((EAST - WEST) / STEP_E / SIDE), math.ceil((NORTH - SOUTH) / STEP_N / SIDE)
    index, blocks = [], []
    lons = WEST + STEP_E * np.arange(SIDE)
    for r in range(up):
        lat = SOUTH + STEP_N * (r * SIDE + np.arange(SIDE))
        for c in range(across):
            la, lo = np.meshgrid(lat, lons + STEP_E * c * SIDE, indexing="ij")
            e, n = british_grid(la, lo)
            col, row = e / 50 - 0.5, n / 50 - 0.5
            i, j = np.floor(row).astype(int), np.floor(col).astype(int)
            ok = (i >= 0) & (j >= 0) & (i < whole.shape[0] - 1) & (j < whole.shape[1] - 1)
            i, j = np.where(ok, i, 0), np.where(ok, j, 0)
            fy, fx = row - np.floor(row), col - np.floor(col)
            h = (whole[i, j] * (1 - fy) + whole[i + 1, j] * fy) * (1 - fx) + (whole[i, j + 1] * (1 - fy) + whole[i + 1, j + 1] * fy) * fx
            h = np.where(ok, h, np.nan)
            if not np.nanmax(np.where(np.isnan(h), -99, h)) > 0.5:
                index.append(-1)
                continue
            index.append(len(blocks))
            blocks.append(np.where(np.isnan(h), NONE, np.round(np.nan_to_num(h) * 4)).astype("<i2"))
    with open(out, "wb") as f:
        f.write(b"DMHILL01" + struct.pack("<4d5i", SOUTH, WEST, STEP_N, STEP_E, up * SIDE, across * SIDE, SIDE, up, across))
        f.write(np.array(index, "<i4").tobytes())
        for b in blocks:
            f.write(b.tobytes())
    top = max(int(b.max()) for b in blocks) / 4
    print(f"hills: {len(blocks)} blocks, {Path(out).stat().st_size / 1e6:.1f} MB, highest {top:.0f} m")
    if not 1250 < top < 1360:
        raise SystemExit("the highest place is not Ben Nevis")


if __name__ == "__main__":
    main(*sys.argv[1:])
