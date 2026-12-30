# Routing builder

Makes the UK routing files for the phone. Run by `tools/updates/routing.sh`.

- `export.py`: roads from an OpenStreetMap extract to a database, plus `uk.dmcore.ways` (names, lanes, limits).
- `timed_roads.py`: the roads and turns that are banned to cars only at set times, to `uk-timed.tsv`. The routing file
  leaves such roads out, so an app that does not know this file never uses one. What is not understood is left out here too.
- `walk_paths.py`: footpaths, steps and pedestrian streets, and the roads not to walk along, to `uk-walk.dmwalk`.
- `building_heights.py`: the height of buildings that have one in OpenStreetMap, to `uk-heights.dmhigh`, with those of the next line.
- `picture_heights.py`: heights for buildings that OpenStreetMap has none for, measured from pictures by Microsoft (ML Building Footprints) and
  matched to OpenStreetMap by Overture Maps. All ODbL 1.0. Only those that differ from what the app would guess. The maps go out without it when
  it cannot be fetched.
- `car_parks.py`: the outlines of car parks and where cars go into them, to `uk-parks.dmpark`: OpenStreetMap by way of Overture Maps, ODbL 1.0.
- `lane_links.py`: which lane of a road leads into which other road, and what the road sign at a junction says (OpenStreetMap relations of type
  `connectivity` and `destination_sign`), added to the end of `uk-lanes.tsv`.
- `chargers.py`: charging points for cars, with their plugs and power where OpenStreetMap has them, to `uk-chargers.tsv`.
- `doors.py`: main doors, other doors and car park entrances of named places, to `uk-doors.tsv`.
- `terrain.py`: the height of the ground from OS Terrain 50 (Open Government Licence; Great Britain only), to `uk-terrain.dmhill`.
  Contains OS data © Crown copyright and database right.
- `build_core.cpp`: that database to `uk.dmcore`, the routing file.

The app reads both in `engine/include/dm/routing_core.hpp` and `way_tags.hpp` (phuk-prog/drivemate-app). A change of
format needs a change there too.

Copied unchanged from phuk-prog/drivemate-improvements at d022c32 on 25 Dec 2026. The Java files named in the comments,
and the old hand-run comparison with release 5, are still there. Change the builder here only.

Since then: mini-roundabouts are kept (15,600 in the UK had been left out).
