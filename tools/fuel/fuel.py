#!/usr/bin/env python3
"""Every filling station in the UK with its prices now, as one small file for phones: fuel.py OUT.tsv.gz

From the government's Fuel Finder scheme, by way of fuelpricetoday.co.uk/data (Open Government Licence v3.0), which needs no key.

DMFUEL01 <seconds since 1970 when it was made> <day of the prices>
lat lon name E10 E5 B7 flags      (tab separated; pence a litre, blank: not sold or not known; flags: m motorway, c members only)

A price that has not been changed or confirmed for a month, or that cannot be right, is left out.
"""
import csv
import datetime
import gzip
import io
import sys
import time
import urllib.error
import urllib.request

BASE = "https://fuelpricetoday.co.uk/data/"
AGENT = "DriveMate-map-updates (https://github.com/phuk-prog/Drivemate-map)"
FUELS = {"E10": 0, "E5": 1, "B7_STANDARD": 2}
LEAST, MOST = 80.0, 300.0
STALE_DAYS = 30
FEWEST_STATIONS = 6000


def get(name):
    for tried in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(BASE + name, headers={"User-Agent": AGENT}), timeout=120) as r:
                return r.read()
        except OSError:
            if tried == 2:
                raise
            time.sleep(20 * (tried + 1))


def rows(data):
    return csv.DictReader(io.StringIO(data.decode("utf-8")))


def month(day):
    return f"history-{day:%Y-%m}.csv.gz"


def newest(history, today):
    """(station, fuel) -> (day, price): the last day there is, no more than three days ago and changed within the month."""
    out = {}
    for r in rows(gzip.decompress(history)):
        fuel = FUELS.get(r["fuel"])
        if fuel is None:
            continue
        try:
            price, changed = float(r["price_ppl"]), datetime.date.fromisoformat((r["price_last_updated"] or r["date"])[:10])
            day = datetime.date.fromisoformat(r["date"])
        except ValueError:
            continue
        if not LEAST <= price <= MOST or (today - day).days > 3 or (today - changed).days > STALE_DAYS:
            continue
        key = (r["node_id"], fuel)
        if key not in out or out[key][0] <= day:
            out[key] = (day, price)
    return out


def main(out):
    today = datetime.datetime.now(datetime.timezone.utc).date()
    prices = {}
    # In the first days of a month, what there is no new price for yet comes from the month before.
    for day in ([today - datetime.timedelta(days=4)] if today.day <= 3 else []) + [today]:
        try:
            prices.update(newest(get(month(day)), today))
        except urllib.error.HTTPError as e:
            if e.code != 404 or today.day > 3:
                raise
    lines = []
    for s in rows(get("stations.csv")):
        if s["temporarily_closed"] == "1":
            continue
        try:
            lat, lon = float(s["latitude"]), float(s["longitude"])
        except ValueError:
            continue
        if not (49 < lat < 61.5 and -9 < lon < 2.5):
            continue
        mine = [prices.get((s["node_id"], k)) for k in range(3)]
        if not any(mine):
            continue
        name = " ".join((s["name"] or s["brand"]).split())[:60]
        flags = ("m" if s["motorway"] == "1" else "") + ("c" if s["members_only"] == "1" else "")
        lines.append((lat, "\t".join([f"{lat:.5f}", f"{lon:.5f}", name, *(f"{p[1]:.1f}" if p else "" for p in mine), flags])))
    if len(lines) < FEWEST_STATIONS:
        sys.exit(f"Only {len(lines)} stations with a price: something is wrong with the source, and nothing is published")
    lines.sort()
    day = max(d for d, _ in prices.values())
    text = f"DMFUEL01\t{int(time.time())}\t{day}\n" + "\n".join(line for _, line in lines) + "\n"
    with open(out, "wb") as f:
        f.write(gzip.compress(text.encode("utf-8"), 9, mtime=0))
    print(f"{len(lines)} stations, prices of {day}")


if __name__ == "__main__":
    main(sys.argv[1])
