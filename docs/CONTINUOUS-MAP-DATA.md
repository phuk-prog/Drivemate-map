# Continuous map data, search and traffic updates

Scope: DriveMate map data and its processing only. No Android changes, signed APKs, signing-key changes, paid infrastructure or automatic map-catalog promotion. The complete checksum-verified UK OSM PBF stays the authoritative source; derived indexes never establish that every real-world road, address, restriction or incident is present or correct.

## Automatic work after merge

| Dataset | Check frequency | Work when unchanged |
|---|---|---|
| UK OSM source, display tiles and routing graph | Hourly at minute 43 UTC | Tiny checksum/manifest checks; no full source download, osmium installation or large-disk requirement on the unchanged path. Existing exact-source tile/graph freshness guards decide rebuilds. |
| Detailed UK map/search index | After a successful trusted UK source pipeline | Source SHA and builder recipe identify an immutable candidate release. Existing complete dataset skips reconstruction and indexing. Changed inputs rebuild from the exact verified source. |
| Authoritative GB postcodes | Daily at 05:19 UTC | Discover official OS metadata, compare full checksum and builder identity, and verify the previously published assets. No ZIP download or coordinate-tool installation for an unchanged dataset. |
| Official traffic observations | Every 15 minutes, at minutes 7/22/37/52 UTC | Conditional HTTP requests with ETag/Last-Modified when supported. This is scheduled polling, not guaranteed real-time delivery. |
| Regional pack catch-up | Every six hours at minute 29 UTC | The section planner caches its cell-to-shard lookup and skips complete/current coverage; otherwise dispatches the existing main-only builder, at most four sections per run, preserving learned split hints and signed-catalog safeguards. |

GitHub schedules can be delayed. Failed or incomplete data never counts as current. There is no deployment outside GitHub and no continuous background process in ChatGPT.

## What the indexes contain

The detailed OSM index preserves full tag dictionaries on all tagged entities, including previously unclassified tags, original ordered way coordinates/references and relation members. Untagged supporting nodes remain in the original PBF and way geometries. It retains source identity, unresolved geometry counts and observed coverage rather than inventing missing lanes, speeds or legal restrictions. A separate indexed table supports mapped house/street/postcode prefixes, alongside the existing indexed name/ref/spatial lookups. Old verified index packs remain readable. This is mapped OSM search, not a complete address register or doorstep geocoder.

`postcodes-gb-<source-md5-prefix>-<recipe-prefix>` candidate Releases contain an independent Code-Point Open SQLite prefix index, compressed database, checksums and coverage manifest. OS metadata, download size/MD5, then local SHA-256 are checked. The builder rejects duplicates, wrong countries, malformed coordinates, unexpected archive sizes and fewer than 1.5 million rows. Original EPSG:27700 coordinates and quality indicators are retained; derived latitude/longitude does not turn a representative postcode point into an entrance. Unknown-location postcodes stay present with null coordinates.

Great Britain is England, Scotland and Wales. Code-Point Open is not a complete Northern Ireland dataset. ONS documents separate Northern Ireland reuse terms and a commercial licence requirement for BT data. This pipeline does not silently republish it or claim complete UK addresses. OSM-mapped Northern Ireland postcode observations remain available in the separate OSM index.

## Traffic contract

`traffic-current/traffic.json` is a separate, self-contained snapshot, not part of the static ODbL map or routing restrictions. Each source records provider, original URL, terms, network coverage, check time, successful observation time, content digest, status and original expiry. National Highways' legacy endpoint is monitored for recovery but currently degraded; Scotland and all-road traffic-flow speeds remain explicitly unavailable until a verified provider/access is configured. No unofficial aggregator is silently substituted. Traffic Wales and Trafficwatch NI attribution and source-specific reuse terms are retained.

`fresh` means the provider supplied a sufficiently recent snapshot timestamp. `observed` means a valid response was fetched from an explicitly approved undated provider (Traffic Wales currently omits a channel timestamp); it is not a provider freshness claim. `cached` retains only a checksum-matching previous observation until its original expiry. `unavailable` contains no usable events. Errors cannot extend expiry, resurrect expired traffic through HTTP 304, imply clear roads, infer closure instructions or claim all-UK coverage. An entirely failed collection records an outage and fails the workflow. TTL is at most 30 minutes; provider-timestamped data additionally has a six-hour age bound. Consumers must enforce expiry at read time and keep unknown data unknown. Human descriptions are sanitized, and coordinates are only retained when supplied by the provider and valid for the UK.

Free incident/roadworks feeds do not provide every local road, measured congestion speed, all lane closures, every camera or every address. The registry exposes these gaps. Current official Digital Lab / Traffic Scotland access, licensed traffic-flow data and authorised Northern Ireland postcode coverage are separate inputs, not facts this pipeline fabricates.

## Publication, recovery and verification

Large indexes and postcodes are independent immutable candidate Releases. They start as drafts; publication requires every expected uploaded asset with the correct size and, when supplied by GitHub, the correct server digest. Existing completed candidates are never overwritten. Consumers must also verify each downloaded SHA-256. Traffic has one mutable JSON asset so there is no mixed-version multi-file catalog; brief unavailability during replacement is handled by bounded cache expiry. No new dataset is silently activated in the APK or substituted for the existing signed `map-current` catalog; app consumption remains a separate integration task.

Network-free regressions cover source no-change/probe behavior, postcode scope/checksums/counts/prefix lookup, retained raw tags and mapped address search, stale/invalid/conditional traffic responses, source gaps, publication failures and workflow guards. Existing map tests still run. Live evidence on 4 December 2026: official Code-Point Open import indexed 1,749,385 GB postcodes (1,748,497 with coordinates); real Wells indexing preserved 130 mapped address/postcode records; live Wales and NI feeds were parsed with their distinct freshness semantics. These are processing checks, not nationwide routing or physical-road approval. Whole-UK indexing performance and scheduled publication remain to be verified on their real CI runs. The prescribed `scripts/unified_preflight.py` is absent and is not reported as passed.

Failure learning now observes source, dataset-refresh, detailed-index and region jobs as well as map tests, distinguishing traffic expiry and postcode coverage failures. Stage fingerprints guide diagnosis; they do not prove a root cause or automatically weaken assertions. Rollback: revert this PR to restore the earlier schedules and stop new sidecar publication; preserve all dated data and signed-map safeguards. Never use stale traffic as a rollback substitute.

Sources: [OS Downloads API](https://docs.os.uk/os-apis/accessing-os-apis/os-downloads-api), [Code-Point Open](https://www.ordnancesurvey.co.uk/products/code-point-open), [ONS licences](https://www.ons.gov.uk/methodology/geography/licences/), [Traffic Wales developers](https://traffic.wales/developers), [NI official dataset](https://www.data.gov.uk/dataset/75842be9-20af-43f2-be9c-22897c125080/live-traffic-information-from-transportni), [National Highways updates](https://nationalhighways.co.uk/roads-and-travel/live-travel-updates/).
