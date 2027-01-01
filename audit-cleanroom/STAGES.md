# DriveMate map — shared numbered register

The canonical [app audit stage register](https://github.com/phuk-prog/drivemate-app/blob/audit/clean-room-audit/audit-cleanroom/STAGES.md) applies to both repositories. Map work has equal product status, and no existing data, layer, tool, workflow or feature may be removed without explicit owner approval. Preserve legacy tests but do not use their inputs/expectations/results in the fresh audit.

Current scope:
- 03.01 metadata: initial 36 PASS, 3 BLOCKED (metadata only).
- 03.02 release bytes: new independent streaming audit sharded by artifact bytes. Verify actual size/SHA-256, gzip integrity, raw search pin, report per asset; downloads from frozen public release pins only. All runner results initially unverified.
- 03.03 PMTiles v3 magic/version and bounded section offsets: first forensic checks only; not proof of rendered features.
- 03.04 region coverage, tile seams, labels; 03.05 routing topology and independently sourced lawful rules; 03.06 update/offline/recovery; 04/05/07 app integration, 11 comparable engine and UX evidence.
- ID examples: DM-03.02-routing_core-uk.dmcore.000.gz, F-03.02-0001, EX-03.02-0001-A. Preserve identity when sharding changes.
- Every fix requires unchanged independent before/after corpus, actual outputs, pinned source/data, new protective cases, and honest BLOCKED findings. Visual redesigns need owner-visible current/proposed render and safety rationale before adoption; removal approval remains mandatory.
