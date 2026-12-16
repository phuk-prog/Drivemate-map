# Drivemate-map orientation

Map datasets and production Python/shell tooling. The owner's cleanup removed
all old audit/test suites and all existing workflow files. No replacements
exist yet. Do not run tests, builds, deployment or workflow dispatch until
the owner explicitly says start.

The fresh plan is in phuk-prog/Drivemate-build at
docs/audits/remote-v1/PLAN.md. See README.md and
docs/audits/remote-v1/CLEANUP.md for repository boundaries and cleanup scope.

Keep source-data integrity checks, licences and attribution intact.
Routing/intelligence candidates are not automatically road-validated.

Avoid reading large binary/generated assets: overview/*.pmtiles,
pilot/*.pmtiles, derived/*.dmap2, osm/*.osm and __pycache__/.
Use metadata/provenance and bounded inspection when later work requires it.
