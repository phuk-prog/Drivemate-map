# UK-wide map data — GitHub-only temporary storage

> **Now:** maps are rebuilt weekly by `.github/workflows/map-updates.yml`, see `tools/updates/README.md`.

> Historical pipeline reference: the owner-authorised cleanup removed ALL
> existing workflow files. The schedules, workflow triggers and dispatch
> instructions below are not active. No replacement automation or new audit
> stage has started. The fresh plan is not in any accessible repository. See the cleanup
> record at docs/audits/remote-v1/CLEANUP.md.

Scope: **Map source data only**, not routing, navigation, traffic or UI.

## Current arrangement (GitHub)

**Source:** https://download.geofabrik.de/europe/united-kingdom-latest.osm.pbf

The complete UK PBF covers England, Scotland, Wales and Northern Ireland.
It excludes the Isle of Man and Channel Islands. Copyright:
© OpenStreetMap contributors, ODbL 1.0 — https://www.openstreetmap.org/copyright.

**Workflow:** `.github/workflows/uk-map-github.yml` checks the published
Geofabrik UK map checksum automatically **once daily at 03:43 UTC**
(GitHub schedules use UTC; executions can be delayed). It also runs when map
pipeline code changes on main, or via manual dispatch. Every check runs the
source unit tests in GitHub Actions. On an actual source change it downloads,
validates and publishes a new full UK PBF Release; if unchanged it does not
redownload gigabytes or create another source Release.

After every source check, `tools/uk_tiles_status.py` compares the UK source
Release with the last successfully published map-tile report on the GitHub
`live` branch, then verifies the dated and compatibility Release assets.
If map tiles are current, the expensive rebuild is skipped. If the source
changed or a previous map build failed/partially published, the source workflow
**calls `.github/workflows/build-tiles.yml` automatically**; that workflow
runs its own tests, boundary/world preflight, full source SHA-256 verification,
Planetiler/PMTiles generation, catalog creation, GitHub Release publication
and `live` branch update. A code change on main also forces a regeneration.
No personal access token, separate cloud storage, manual promotion or external
scheduler is required for the routine GitHub-only process.

**Storage:** GitHub Releases in this public map-data repository, not Git
history, Git LFS or expiring GitHub Actions artifacts. A full UK file is
around 2.1 GB. GitHub limits *each* release asset to under 2 GiB; therefore
the workflow splits the complete byte-identical PBF into parts of at most
850,000,000 bytes, and uploads a manifest and the parts as release assets.
Reassembling the parts in the listed order produces the exact source PBF.
The manifest records SHA-256 for each part and the complete PBF, Geofabrik
MD5, source replication timestamp, licence, attribution and previous tag.

**Publication safety:** A release starts in draft. It becomes published
only after all assets have uploaded and their sizes have been checked. The
previous published UK map remains available if anything fails. A snapshot
whose source MD5 matches the previous version is skipped; no release is
made for unchanged data. The PBF is rejected if it is too small, its
Geofabrik checksum disagrees, its contents cannot be scanned by osmium, or
the source timestamp is too old/far in the future.

Published release tags have the format `uk-map-YYYYMMDDTHHMMSSZ-sha12`.
The latest *UK-specific* published release is the newest tag with that
prefix. Releases unrelated to UK maps and incomplete draft releases
are not considered current.

## UK vector tile regeneration (map display data only)

The `Build offline tiles` reusable workflow is invoked by the UK map
workflow only when source data or map build code has changed, or the last
map-tile publication is stale/incomplete. It uses the latest published
`uk-map-*` Release, reconstructs the source PBF and verifies both per-part
and whole-file SHA-256. Official Geofabrik regional polygons are bundled in
`tiles/boundaries/` and verified before building, avoiding the former 404
failure. Planetiler/PMTiles produces the whole-UK, England, Scotland,
Wales and Northern Ireland map display datasets. These
assets and their build catalog are stored as dated GitHub Releases; the
`live` branch catalog advances only after a successful build.

The updated map display depends on consumers selecting the newest published
tile catalog; the presence of new source files alone does not force an app
or offline device to refresh. **No routing code or navigation system is
changed.** The first full-UK rebuilt map must pass a real integration run
before the update process is considered fully operational.

The existing `tiles-latest` Release is a mutable compatibility alias; the
dated tile releases are the recoverable immutable snapshots. Publishing
multiple tile files to the alias cannot be truly atomic. Consumers should
prefer the versioned catalog that points to dated release assets.

## How to retrieve and reconstruct a map

From a working copy of this private repository with `gh` authenticated:

1. Open the repository's GitHub **Releases** and select the newest
   published release with a tag starting `uk-map-`.
2. Download `manifest.json` and every `uk.osm.pbf.part-NNN` asset.
3. Concatenate parts in the order listed in the manifest's `parts` field
   using binary concatenation.
4. Verify each part's SHA-256 and the reconstructed file's SHA-256 against
   the manifest. Do not use any file when a hash check fails.

The workflow preserves all UK source release snapshots until they are
explicitly deleted. **Storage growth** is approximately 2.3 GB for each
changed daily full UK PBF (roughly 69 GB in 30 days, before map-tile assets).
Three *checks* per day do not multiply that storage if Geofabrik has not changed
its published snapshot. Configure
retention or migration once the trial establishes reliable daily publication;
avoid allowing an unbounded archive. Large downloads and GitHub Releases
upload limits may also cause retries or failures. GitHub Actions usage in a
private repository may incur billable minutes. Monitor the Actions runs and
release sizes regularly.

This GitHub-only approach deliberately favours simple, verifiable complete
daily source snapshots over a more complex delta-chain archive. It uses more
bandwidth than a persistent incremental service and is **temporary**.
Incremental Geofabrik updates and a persistent cache are worth adopting
for long-term efficiency if/when storage outside GitHub is acceptable.

## Remaining validation before production use

- Full UK PBF release publication succeeded on 21 November 2026; independently reconstruct and re-hash it before production use.
- Download and reconstruct a published release; independently check the whole-file SHA-256.
- Confirm a subsequent run detects the unchanged-source case correctly.
- Inspect all three scheduled GitHub Action checks, PBF freshness, new/unchanged
  decisions, successful rebuilds and actual storage growth.
- Verify a no-change run skips the expensive tile rebuild, and a failure
  is retried from the last good UK source on the following check.
- Measure geographic feature completeness independently if required; PBF
  integrity checks do not prove every road is accurately mapped.

## Other data sources — references only, not merged

- **Overture transportation:** monthly open data to compare map completeness;
  https://docs.overturemaps.org/guides/transportation/
- **TomTom Orbis:** request UK raw-data sample, price, bulk rights, update
  frequency, attribution and redistribution terms before any adoption;
  https://docs.tomtom.com/tomtom-orbis-maps/documentation/introduction
- **OS NGD Transport Network:** authoritative but Great Britain only and
  licensing-dependent; https://www.ordnancesurvey.co.uk/products/os-transport-network

**Never silently merge** proprietary or ODbL-derived map datasets without
checking data provenance and licence compatibility.

## Earlier optional S3/diff approach (not enabled)

A gated alternative using external S3-compatible storage and Geofabrik diffs (`uk-map-sync.yml`) was removed on 6 Dec 2026 because it never ran; it is in git history if it is needed again.

**Transient network reliability (22 Nov 2026):** If the Geofabrik checksum endpoint temporarily fails (for example a GitHub runner reporting `Network is unreachable`), the source check now retries that endpoint at most three times, with bounded backoff. A persistently unavailable endpoint fails the check visibly; no unchecked map is published and the last successful Release remains untouched. Invalid checksums are rejected without retries. Network-free unit regressions cover all three cases.

**Automatic recovery across GitHub runners:** A separate `workflow_run` automation retries *only* a failed UK `check-source` job on a fresh runner (up to three total run attempts). It never replays PR jobs, failed tests, or tile publication. Persistent failures stay visibly failed; previously published map Releases and the `live` catalog are preserved.

## Daily UK region packs and the signed map catalog

`.github/workflows/daily-map-refresh.yml` runs every morning (07:23 UTC), after the UK source and display tiles
have refreshed. From the exact OSM source of the newest display tiles it builds DriveMate region packs for the
whole UK (`tools/uk_region_packs.py`: a 0.5° × 0.3° grid, sea cells skipped, dense cells split into quarters),
publishes them as `dmregion-uk-<stamp>-s<shard>` releases, and publishes a signed
`catalog.json` + `catalog.json.sig` on the fixed `map-current` release (`tools/map_catalog.py`, ECDSA P-256).
The app checks that catalog every 12 hours, trusts it only when the signature matches the key built into the
app (`tools/map-catalog-public.pem`), and verifies every download against the catalog's sizes and hashes.
The private key lives only in the Actions secret `MAP_CATALOG_SIGNING_KEY`; without it nothing is published.
Routes stay inside one pack; packs are candidate data, not road-validated.

## Daily region pack and catalog recovery

The daily region-pack refresh keeps `map-current` unchanged if any planned shard job fails, a report is missing, or any reported cell fails. Shards with no roads are not failures. Publication requires the existing signed catalog to be downloadable and to verify; if it is missing, recover a verified catalog before retrying. This guard covers all shards planned in the current run, not national coverage when a new source is being built over several runs.

A separate workflow waits for the original run to complete and requests one rerun of failed shard jobs on current `main`. It never retries failed validation or catalog publication. Old dated shard releases are no longer deleted by age because the current catalog can still reference them; any future retention policy must preserve referenced packs. Region data remains a candidate, not road-validated.

### Recovering the live signed pair

Before editing `map-current`, the publish job downloads and verifies the existing pair and saves it as a separate Actions artifact named `previous-map-catalog-<run-id>-<attempt>` (30-day retention). The job checks that the live pair still matches that backup before either asset is replaced. It downloads both live assets again after replacement and checks the exact bytes, signature and basic Android catalog limits. GitHub updates the two release assets separately, so clients can briefly see an invalid or incomplete pair; the Android client rejects it and keeps its verified fallback.

If replacement fails and no complete, valid pair can be read, the job tries restoring the verified previous pair once and checks it again. It will not overwrite a different valid pair. Even when rollback succeeds, the publish job records a failure. If a runner is cancelled mid-upload, or a rollback itself fails, choose the backup artifact from the failed run, download and extract it, and verify the pair with `python3 tools/publish_map_catalog.py --public tools/map-catalog-public.pem validate <backup-directory>`. Confirm no publisher is running and that `map-current` is still invalid before uploading those exact files to restore it; then redownload and verify both live assets. Do not use an invalid or unverifiable backup. No credentials are included in the backup.

## Unchanged areas are not rebuilt (region packs)

`daily-map-refresh.yml` cuts every 0.5 x 0.3 degree base cell from the newest UK source and fingerprints its filtered
road and map-layer data together with the pack-builder code (`uk_region_packs.py cell_hash`; version, time and user
metadata are ignored, so only real data changes count). When the fingerprint equals the one in the published catalog,
the cell's packs are kept: they are not rebuilt or re-uploaded, they keep their own `parentSourceSha256` (what they were
really built from) and the signed catalog adds `verifiedForSourceSha256` (the newest source) with `cellId` and
`cellContentSha256`. A changed cell, a cell with any failed pack, or a change to the builder code is rebuilt.

Why neighbours still join safely: cells are cut with `complete_ways`, so a road crossing a border is in both cells. If
anything about it changes, both cells change and both are rebuilt. The app joins packs only when their `verified`
sources match (`NativeRegionPacks.adjacent`/`openJoined`), and still checks each pack's own manifest against its built source.
Older installed packs keep working offline, but they are only joined to packs verified for the same source as they were.
Rollout: the first run after this change has no fingerprints yet, so it rebuilds every cell once; later runs rebuild only changed cells.
Phones need an app version with this rule before the first catalog containing `verifiedForSourceSha256`; older apps reject it.
