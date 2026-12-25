# Routing builder

Makes the UK routing files for the phone. Run by `tools/updates/routing.sh`.

- `export.py`: roads from an OpenStreetMap extract to a database, plus `uk.dmcore.ways` (names, lanes, limits).
- `build_core.cpp`: that database to `uk.dmcore`, the routing file.

The app reads both in `engine/include/dm/routing_core.hpp` and `way_tags.hpp` (phuk-prog/drivemate-app). A change of
format needs a change there too.

Copied unchanged from phuk-prog/drivemate-improvements at d022c32 on 25 Dec 2026. The Java files named in the comments,
and the old hand-run comparison with release 5, are still there. Change the builder here only.

Since then: mini-roundabouts are kept (15,600 in the UK had been left out).
