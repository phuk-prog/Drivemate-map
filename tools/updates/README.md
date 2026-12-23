# Weekly map updates

`.github/workflows/map-updates.yml` runs every night and does nothing unless the published maps are six days old or
more. So a night when a download site is down costs one day, not a week. It has two parts that do not wait for each other:

| Part | Makes | Published as |
|---|---|---|
| Routing | roads and turns (`uk.dmcore`), names, limits and lanes (`uk.dmcore.ways`), cameras, two-way lanes | `routing-YYYYMMDD`, and `routing-latest/routing.json` says which is newest |
| Pictures | the detailed regions (`*.pmtiles`) | `map-packs-YYYYMMDD`, and `map-packs-latest/map-packs.json` |

**The phone gets only what changed.** Each release has a small `.delta` from the one before, and the lists hold the last
ten weeks of them. The app puts the new file together from the one it has and checks it against the SHA-256 here. One
week in December 2026: North West England 0.7 MB instead of 245 MB.

- `fetch_uk.sh`: the newest UK map from Geofabrik, checked against its MD5.
- `routing.sh`, `packs.sh`: build, make the deltas, apply each one and compare, and run the checks.
- `publish.py`: uploads, then switches the "latest" list last. If anything fails before that, phones see nothing.
- Built with the engine in `phuk-prog/drivemate-app` and the routing builder in `phuk-prog/drivemate-improvements`.
- Whole files are kept for the newest two releases made here; the deltas stay. Older releases are not touched.

Map data (c) OpenStreetMap contributors, ODbL 1.0, https://www.openstreetmap.org/copyright.
