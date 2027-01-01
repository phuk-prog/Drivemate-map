# Milestone 01 — fresh release metadata baseline

Pinned map main: `b13eb6fbf4336503dd440e24a9579d07f8f4f2e5`.
Pinned app main: `454bb46f7b2bd9cf07c7cc8b687fb9507f53c9b6`.
No historic tests or expected results used; no existing file removed or modified.

- `source-inventory.json`: first 27 map/config/production-tool candidates by file path and blob identity. Not full data, geographic coverage or feature inventory.
- `release-metadata-snapshot.json`: frozen app data pins, pinned region catalogue, independently retrieved GitHub release asset metadata.
- `map_metadata.py`: checks release identity, published digest and size metadata, declared contiguous chunk indices, syntax of bounding boxes/zoom and presence of declared regional tile assets.
- `test_map_metadata.py`: ten fresh evaluator self-tests, including deliberately corrupt, missing, malformed or mismatched evidence. All passed.
- `release-metadata-result.json`: 36 PASS, 0 FAIL, 3 BLOCKED. Published metadata confirms the pin digests for the routing manifest, overview map and compressed search index; observed compressed routing chunk size matches app pin (859632789 bytes). 13 declared regional/overview assets present. None of these results establishes that actual bytes hash correctly, that the routing model agrees with lawful roads, or that tiles render.

Reproduce from repo root (Python 3.12.16 used):
```sh
python3 -m unittest discover -s audit-cleanroom -p 'test_map_metadata.py' -v
python3 audit-cleanroom/map_metadata.py audit-cleanroom/release-metadata-snapshot.json
```

Next: stream release bytes on a runner with network/disk, verify manifest and chunk digests and decompression, inspect actual routing core and PMTiles format, compare declared/observed extent, zoom and area seams, verify coverage/topology/restrictions with independently sourced geographically and temporally pinned truth. Keep metadata PASS distinct from byte, geometry, legality, rendering and runtime checks. Never remove data, layers or tools without owner approval.
