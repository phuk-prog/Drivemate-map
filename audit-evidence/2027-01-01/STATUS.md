# Stage 03.01–03.03 — observed GitHub run 53138689947

- Source: de8253d3a09eb2199f3092c605cac497d4c21bfd
- [GitHub run](https://github.com/phuk-prog/Drivemate-map/actions/runs/53138689947): completed successfully. All 6 byte shards and metadata evaluator job succeeded.
- Downloaded six run-specific artifact ZIPs via GitHub API. Parsed each provenance and complete result JSON; matched exact expected shard membership, full union and independently compared each recorded actual byte length and SHA-256 to frozen metadata. 40 unique assets, no missing or duplicate; 3,948,050,184 bytes; 40 PASS. Raw search SHA-256 and size confirmed (155,775,102 bytes), 24 gzip streams and 13 PMTiles v3 headers/section bounds passed. This is actual integrity evidence but not full map semantics, legality, coverage or UI.
- GitHub job timestamps: six byte jobs took 21, 19, 17, 32, 23, 18 seconds (130 cumulative job-seconds), overlapping from 12:30:36 to 12:31:09 UTC (33 seconds elapsed). This is observed parallel elapsed time, not a measured sequential benchmark. Downloads assigned exactly once.
- Stage 03.02 pinned-release integrity check: PASS. Stage 03.03 limited header check: PASS; complete PMTiles decoding and road-data semantics, stage 03.04–06: pending. Do not mark all of Stage 03 completed.
- `run-53138689947.json` is the durable union of downloaded per-asset result rows including artifact ID and shard; signed URLs not retained. Original artifacts expire per GitHub settings.
