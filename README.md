# DriveMate map data

OpenStreetMap-derived map datasets and production build/packaging tools for
the DriveMate app ([drivemate-app](https://github.com/phuk-prog/drivemate-app)).

Map data remains under its applicable ODbL/DbCL terms. Original tooling is
proprietary and source-visible; see [LICENSE.md](LICENSE.md). Public access
does not clear source-data, attribution or redistribution obligations.

## What runs

- `map-updates.yml` looks every night and builds and publishes the maps on Mondays, Wednesdays and Fridays.
- `checks.yml` rehearses that job on one small town for every pull request and every Wednesday.

How it works, and what to do when it fails: `tools/updates/README.md`.

## Repository boundaries

- This repository: map datasets, compilers, packaging, source retrieval and
  catalog/checksum/signature validation.
- drivemate-app: Android app source and build tooling.
- No Android APK signing is performed here. Map catalog signatures authenticate
  map data and do not sign an APK.
- Display tiles, routing graphs and intelligence packs are distinct products.
  A data release is not a live routing service or a road-validation certificate.

## Retained data and tools

- requests/: bounded area/source requests and provenance.
- osm/: source extracts and provenance metadata.
- derived/: app-format road data and reports.
- overview/, pilot/ and tiles/: display-map assets and configuration.
- MANIFEST.json and release-pins.txt: retained data identities.
- tools/: what the two workflows run, and nothing else.

The old pipeline (Valhalla service, map intelligence, region packs) was taken out on 29 Dec 2026. It is in git's history: the last commit
with it is 7417e11. [UK map-data reference](docs/uk-map-data.md) describes it.

No map data was deleted. Retaining a dataset does not establish
coverage, freshness, legal applicability or fitness for real-road guidance.
Candidate routing remains unvalidated unless supported by separate evidence.

Attribution: © OpenStreetMap contributors, ODbL 1.0.
