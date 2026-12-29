# Map updates, three times a week

`.github/workflows/map-updates.yml` runs every night, and builds on Mondays, Wednesdays and Fridays (`BUILD_DAYS` in
`publish.py`). When that fails it tries again the next night. It has two parts that do not wait for each other:

| Part | Makes | Published as |
|---|---|---|
| Routing | roads and turns (`uk.dmcore`), names, limits and lanes (`uk.dmcore.ways`), cameras, two-way lanes | `routing-YYYYMMDD`, and `routing-latest/routing.json` says which is newest |
| Pictures | the detailed regions (`*.pmtiles`) | `map-packs-YYYYMMDD`, and `map-packs-latest/map-packs.json` |

`uk-timed.tsv` (roads shut only at set times) is under "optional" in `routing.json`, not among the "files": apps from
before it never fetch it, and for them those roads stay shut. `uk-walk.dmwalk` (footpaths) and `uk-heights.dmhigh` (heights of
buildings) are there as well, and so are `uk-chargers.tsv`, `uk-doors.tsv` and `uk-terrain.dmhill` (hills, from Ordnance Survey):
one of these three that cannot be made is left out, with a warning, and the maps go out without it.

**The phone gets only what changed.** Each release has a small `.delta` from the one before, and the lists hold the last
ten weeks of them. The app puts the new file together from the one it has and checks it against the SHA-256 here. One
week in December 2026: North West England 0.7 MB instead of 245 MB.

- `fetch_uk.sh`: the newest UK map from Geofabrik, checked against its MD5.
- `routing.sh`, `packs.sh`: build, make the deltas, apply each one and compare, and run the checks.
- The regions hold only what the app draws (`dm_data_delta slim`, in drivemate-app's `engine/src/map/slim.cpp`). Something new
  drawn from a layer that is left out there needs that file changed first; the next build then has it.
- `publish.py`: uploads, then switches the "latest" list last. If anything fails before that, phones see nothing.
- Built with the engine in `phuk-prog/drivemate-app` and the routing builder in `tools/routing_core`.
- The app's commit is fixed (`APP_COMMIT` in `map-updates.yml`), so that a mistake in the app cannot stop the maps. **When the app has
  something new for the maps** (a layer to keep, a file's format, lanes a person has checked), put its new commit there. `checks.yml` uses the
  app's newest and shows whether it works.
- Whole files are kept for the newest two releases made here; the deltas stay. Older releases are not touched.

## What can go wrong, and what stops it

| Trouble | What happens |
|---|---|
| Geofabrik is down or its file is broken | `fetch_uk.sh` uses our copy of the last map plus OpenStreetMap's daily changes. If that copy is missing, the one published on 15 Dec 2026. Rehearsed in `rehearse.sh` |
| A build or check fails | Nothing is published, phones keep a working map, an issue is opened (and closed when it works again), and it tries again every night |
| The map itself was damaged (a road deleted, limits rewritten) | `summary.py` holds the build back and says what changed. If it is real, run by hand with "accept" ticked |
| A change to these scripts, the app or the builder breaks the job | `checks.yml` rehearses the whole job on Wells for every pull request and every Wednesday |
| GitHub switches the schedule off after 60 quiet days | the job switches itself on again each night |
| This job is deleted or stops without a word | `map-watch.yml` in drivemate-app looks from outside every day and raises an issue there |
| Mistakes that were always in the map | `find_errors.py` lists likely ones at each build in one issue. A person checks each before it is changed in OpenStreetMap |
| Lane arrows that are wrong or missing | `lane_suspects.py` (in drivemate-app, `tools/roadside`) lists them, most important first: `lane-review.tsv`, and `lane-review.html` to answer on. Phones do not read the list. Only what a person has answered, with a source and a day, goes into `uk-lanes-reviewed.tsv` in the app (`docs/LANE_REVIEW.md` there) |

Map data (c) OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright.

## Signed lists

`publish.py upload` puts a signature (ECDSA P-256, `<list>.sig`) beside `routing.json` and `map-packs.json` when the Actions secret
`MAP_CATALOG_KEY` holds the private half of `tools/map-catalog-public.pem`. The app has the public half (`ListTrust.kt`). Without the
secret the lists go out unsigned, as before, and the app takes them.

**Once a phone has seen a signed list it takes no unsigned one.** So after the secret is set it has to stay set. To change the key, first
give every phone an app that has the new public key. A new pair: `tools/map_catalog.py keygen --out DIR`, somewhere private; the
private half goes into the secret and nowhere else.
