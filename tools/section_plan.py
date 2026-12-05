#!/usr/bin/env python3
"""Decide which UK map sections to build on this run.

Inputs: the current map catalog (may be missing) and the newest OSM source digest. Output: JSON listing the
sections to build now, capped at a per-run budget, so the UK can be built over several runs and then only
changed sections are rebuilt once a day.

A section is one of the shards in uk_region_packs.py (SHARDS). It needs building when it has no packs in the
catalog, has packs from an older source, or failed on the last run.
"""
import argparse, json, sys
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

@lru_cache(maxsize=32)
def cell_sections(shards):
    if type(shards) is not int or not 1<=shards<=256:raise ValueError('Invalid shard count')
    import uk_region_packs as uk
    return {cid: i % shards for i, (cid, _) in enumerate(uk.base_cells())}


def section_of(region_id, shards):
    """Section number of a region id like 'uk-12-03' or 'uk-12-03-2-1' (cells are numbered in shard order)."""
    cell = "-".join(region_id.split("-")[:3])
    return cell_sections(shards).get(cell)

def plan(catalog, source_sha, shards, budget, all_sections=range(0)):
    """Return the sections to build now, most urgent first, at most `budget`."""
    if type(shards) is not int or not 1<=shards<=256 or type(budget) is not int or not 1<=budget<=256:
        raise ValueError('Invalid bounded section plan')
    covered = {i: {"packs": 0, "stale": 0} for i in range(shards)}
    if catalog:
        for r in catalog.get("regions", []):
            s = section_of(r["id"], shards)
            if s is None:
                continue
            covered[s]["packs"] += 1
            if r.get("parentSourceSha256") != source_sha:
                covered[s]["stale"] += 1
    missing = [i for i in range(shards) if covered[i]["packs"] == 0]
    stale = [i for i in range(shards) if covered[i]["packs"] and covered[i]["stale"]]
    # Missing sections first (the UK is not whole until they exist), then stale ones.
    ordered = missing + [i for i in stale if i not in missing]
    return {"source": source_sha, "build": ordered[:budget], "missing": missing, "stale": stale,
            "complete": not ordered}

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--catalog", help="catalog.json (omit when none is published yet)")
    p.add_argument("--source-sha256", required=True)
    p.add_argument("--shards", type=int, default=16)
    p.add_argument("--budget", type=int, default=4, help="sections to build on this run")
    a = p.parse_args(argv)
    cat = json.loads(Path(a.catalog).read_text()) if a.catalog and Path(a.catalog).is_file() else None
    print(json.dumps(plan(cat, a.source_sha256, a.shards, a.budget)))

if __name__ == "__main__":
    main()
