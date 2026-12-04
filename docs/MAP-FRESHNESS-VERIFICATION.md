# Map freshness and resumable shard evidence

Implemented on the development integration branch based on 2d18647c92edeae67a2fc38a02edd5704651a934. No national build, workflow dispatch or live catalog publication was performed.

Source replication time is optional, validated UTC metadata, carried from the verified source manifest through display-catalog metadata into the signed phone catalog. Missing historical dates remain absent. Publication time is not source age.

Region builds checkpoint progress after each completed leaf and at completion. The guard and catalog builder refuse incomplete checkpoints and any reported failures. Failed jobs now retain shard reports as artifacts. Existing signing, bounded same-SHA recovery, publication observation and rollback checks remain in place.

`tools/uk_region_packs.py build ... --resume` explicitly reuses completed local ZIPs only with identical source SHA, output tag, builder fingerprint and shard identity. ZIP size/hash and manifest hash/source/region are checked before reuse. A mismatch fails closed; use a fresh output directory to rebuild. Keep the output directory and ZIPs together. This is local recovery, not automatic cross-run GitHub ZIP caching. Reports alone cannot resume missing ZIPs.

Errors preserve the first and last portion of stderr while memory/no-road classification examines its full content. Signals other than SIGKILL are not automatically treated as memory failures. This improves diagnosis; the root cause of the earlier refresh failure is still unproven.

Focused network-free command, from tools/:

```
python3 -m unittest test_map_freshness test_uk_region_packs test_map_catalog test_map_refresh_guard test_publish_map_catalog
```

Result: 39 tests pass. New regressions cover interruption after a successful leaf, explicit resume skipping that verified leaf, tampered/missing ZIP and identity rejection, incomplete report rejection at both publication entry points, bounded error diagnostics and optional source timestamp validation. Existing catalog signing, trusted-job recovery and publication rollback tests pass. Extraction and leaf build subprocesses use tiny fixtures; the full UK build is deferred. Python compilation, workflow YAML/heredoc parsing and whitespace checks pass.

Paired app work adds the freshness screen and atomic storage of the verified catalog/signature pair. Main integration and full Android/release/publication checks remain deferred at the user's request. No map pins or road-approved status change.
