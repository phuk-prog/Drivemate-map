# DriveMate map data

OpenStreetMap-derived map datasets and production build/packaging tools for
the DriveMate app ([drivemate-app](https://github.com/phuk-prog/drivemate-app)).

Map data remains under its applicable ODbL/DbCL terms. Original tooling is
proprietary and source-visible; see [LICENSE.md](LICENSE.md). Public access
does not clear source-data, attribution or redistribution obligations.

## Automation and audit status

The old audit/test suites and workflows were removed at the owner's request in
December 2026. Two workflows have been added since: `map-updates.yml` rebuilds
and publishes the maps three times a week, and `checks.yml` rehearses that job on
every pull request and every Wednesday. See tools/updates/README.md.

The new remote audit plan (docs/audits/remote-v1/PLAN.md) is not in any
repository this session can access. It is preparation only. Tests, builds and workflows are allowed now; Stage 1 of
the plan may begin.

See [cleanup record](docs/audits/remote-v1/CLEANUP.md).
Old Git commits, releases and Actions history remain available; they provide
no acceptance credit for the new audit.

## Repository boundaries

- This repository: map datasets, compilers, packaging, source retrieval,
  catalog/checksum/signature validation and service implementation.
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
- tools/: production source retrieval, compilation, packaging, integrity
  validation and service tools.
- deploy/: retained service deployment descriptions and scripts; not executed
  by this cleanup.

The previous data pipeline is described in [UK map-data reference](docs/uk-map-data.md).
Its workflow and schedule descriptions are historical: the named workflows
have been removed. Existing releases are not refreshed by those deleted jobs.

No map data is deleted by this cleanup. Retaining a dataset does not establish
coverage, freshness, legal applicability or fitness for real-road guidance.
Candidate routing remains unvalidated unless supported by separate evidence.

Attribution: © OpenStreetMap contributors, ODbL 1.0.
