# Drivemate-map orientation

Map datasets and production Python/shell tooling. The owner's cleanup removed
all old audit/test suites and all existing workflow files. Tests, builds,
deployment and workflow runs are allowed now.

The fresh plan is in phuk-prog/Drivemate-build at
docs/audits/remote-v1/PLAN.md. See README.md and
docs/audits/remote-v1/CLEANUP.md for repository boundaries and cleanup scope.

`.github/workflows/map-updates.yml` rebuilds and publishes the maps weekly
(owner's request, 23 Dec 2026). See tools/updates/README.md.

Keep source-data integrity checks, licences and attribution intact.
Routing/intelligence candidates are not automatically road-validated.

