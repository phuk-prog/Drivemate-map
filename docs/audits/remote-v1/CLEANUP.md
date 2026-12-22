# Cleanup and fresh-audit handoff

Owner instruction: remove old audit/test material and EVERY existing workflow
from Drivemate-build and Drivemate-map. Upload the new information; do not
start the audit.

## Cleanup contents

| Repository | Removed files | Workflow files included | Other scope |
| --- | ---: | ---: | --- |
| Drivemate-build | 416 | 13 | 232 unit/instrumentation files; 169 lab files; 2 historical benchmark documents |
| Drivemate-map | 59 | 13 | 43 test files; retired benchmark, CI-learning and old UK journey-audit scripts |

The counts are removed paths, not loss of all their source content: three
production routing-core builder/export/publish files are moved unchanged from
lab/core/ to tools/routing_core/. Git blob identities establish preservation.
No application runtime source or map dataset is deleted.

The old Android test runner, test dependencies and test-only Gradle options
are removed. Runtime/build dependency lock entries are retained rather than
regenerated without an authorised build.

A production map compiler imported two integrity functions from the removed
UK journey-audit script. Those functions and their exception class are
retained verbatim in tools/routing_pack_integrity.py; the compiler's import is
updated. This retains pack provenance/checksum checks without the old audit
runner, sample journeys or results.

Production map integrity tools (such as tile-size validation and checksum/
signature validation) are retained as build tooling, not adopted as the new
test suite. Documentation now states that all previous workflows are removed.

## Operational effect

No APK build/signing workflow, map refresh/publication workflow, old test
workflow or workflow-driven recovery job remains in the current trees.
No replacement workflow is added and none is dispatched. Existing releases
and workflow-run history are retained. Scheduled automation on other branches,
external services or other repositories is not claimed removed.

Pending pull requests may contain old workflow files. In particular build
pull request #30 was observed modifying build-apk.yml and app/build.gradle;
merging it unchanged could reintroduce removed configuration. It is not
merged, closed or rewritten as part of this cleanup.

## Verification scope

Only static cleanup checks are authorised now:
- Intended deletion/move manifest matches the proposed trees.
- Retained files preserve their Git blob identities except listed edits.
- No workflow file, old lab directory or old test suite remains.
- New document links resolve and all 13 stages are present.
- Extracted production integrity functions have identical syntax trees.
- The retained Python compiler has no import of the deleted audit module.
- Remote commit/tree readback matches the submitted change.

No product test, APK build, emulator launch or new audit stage is run.
No historical pass is carried forward.

## Next action

Stage 1 may begin now, as the owner has allowed runs. Begin Stage 1 in
[the new plan](https://github.com/phuk-prog/Drivemate-build/blob/main/docs/audits/remote-v1/PLAN.md). Preparation readiness is not product acceptance.
