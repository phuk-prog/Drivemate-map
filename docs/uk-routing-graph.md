# UK-wide offline car routing (experimental)

The app's PMTiles files display the map; **they cannot calculate a route**.
The `build-uk-routing.yml` job derives a separate UK car road network from
the same verified Geofabrik OpenStreetMap PBF, covering England, Scotland,
Wales and Northern Ireland. Isle of Man/Channel Islands are outside this extract.

The custom streaming Python builder preserves the original OSM node IDs across
national boundaries, keeps directed one-way road segments, OSM turn restrictions,
estimated traversal time, road names, major-road/toll/ferry flags and populated
place-name anchors. Unknown access rules, conditional-access roads and uncertain
turns are excluded or restricted rather than silently guessed open. This can
cause legitimate journeys to fail, and **does not** prove road legality.

The SQLite network is gzip-compressed, divided into release parts no larger than
850 MB, and accompanied by `uk-routing-manifest.json`. This contains the
source PBF SHA-256, whole decompressed database SHA-256, compressed SHA-256 and
SHA-256 for each ordered part. Downloads and imports must verify all checksums.
Published builds are under dated `routes-*` and `routes-latest` GitHub Releases.

Developer build:

```sh
python3 -m pip install osmium
python3 tools/build_uk_roads.py --source cache/united-kingdom.osm.pbf \
  --source-tag "$SOURCE_TAG" --source-sha256 "$SOURCE_SHA256" --out routing
```

A full UK graph is potentially many gigabytes when decompressed, needs phone
storage and performance measurements, and has not been road validated. No live
traffic, legally verified speed limits, HGV restrictions, current closures or
physical-device acceptance is claimed.

Data © OpenStreetMap contributors, ODbL 1.0.

The build manifest records a `builder_sha256` fingerprint. The three daily
source checks rebuild routing data if the importer changes even if Geofabrik's
PBF does not. Dated routing Releases include the builder fingerprint in the
tag to avoid overwriting the previous build. A previous full UK Release from
22 November 2026 had a name-normalisation defect; do **not** use a pack without
the corrected builder fingerprint, as place and street searches cannot work.

## Nationwide released-data route acceptance

`.github/workflows/verify-uk-routing.yml` runs network-free unit tests on PRs
and, after a successful main-branch UK map-source update, checks whether
`routes-latest` has a new source+importer fingerprint. For a new routing
snapshot it downloads the entire published route database, validates every
ordered gzip part and both compressed/decompressed SHA-256 hashes, then loads
the actual nationwide SQLite graph and runs DriveMate-style bounded A* sample
journeys in England, Scotland, Wales, Northern Ireland, plus border crossings.
A passing run publishes a small `route-probe-*` evidence release; repeated
source checks skip packs with existing evidence. Any disconnected or timed-out
journey fails visibly and is **not** marked verified. These engineering checks
are not a UK road-driving safety certification, and the emulator/physical GPS
acceptance still needs separate work.

## Status check, 5 December 2026

Verified from the published releases and workflow runs, not from older notes:

- **National graph:** `routes-20261205T024624Z-…` (26.6 M nodes, 52.1 M edges, 5.8 GB decompressed) passed the nationwide
  probe (`route-probe-…`, `failures: []`, bounded A* in England, Scotland, Wales, Northern Ireland and border
  crossings). `road_validated` stays `false`.
- **Phone-sized packs:** the signed `map-current` catalog lists 537 `dmregion-uk-*` packs covering the UK. Each pack
  routes inside itself only; a trip that crosses two packs is not joined on the phone (the app never splices
  separate graphs). Pack node IDs are the original OSM IDs and boundary ways are cut with `complete_ways`, so a join
  at shared node IDs is possible, but it is not built.
- **Road class per edge:** compiled tiles carry `highway` on every routing way (and `surface`/`tracktype` where
  mapped), which is what the app's avoid motorways/ferries/unpaved rule reads. `tools/test_road_class_in_tiles.py`
  checks it.
- **Daily refresh fix:** the 4 December scheduled run lost most shards because a cell that needed no splitting had
  its extract deleted before its pack was built. Fixed in `tools/uk_region_packs.py` with a regression test; the
  catalog is refreshed by the next scheduled run.
- **Valhalla:** the UK graph builds and passes its probes but is not deployed. DriveMate routes on the phone and
  uses no hosted routing service, so there is no deployment planned; the graph stays an offline comparator for the
  lab.
