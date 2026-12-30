#!/usr/bin/env bash
# routing.sh UK.osm.pbf DAY OUT: the week's routing files, their deltas and routing.json, in OUT/publish.
# Needs: $APP (drivemate-app), $TOOLS (the engine's tools, built).
set -euo pipefail
uk=$1 day=$2 out=${3:?}
here=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$out/old" "$out/new" "$out/publish"
edition=$(python3 "$here/tools/updates/publish.py" edition "$day")   # the day, or 2026-12-24-2 for a second one
number=${edition:10}
release=routing-${day//-/}$number
echo "$release" > "$out/release"
delta=$TOOLS/dm_data_delta

echo "::group::The files phones have now"
python3 "$here/tools/updates/publish.py" fetch-routing "$out/old"
ls -l "$out/old"
echo "::endgroup::"

echo "::group::Roads"
osmium tags-filter "$uk" w/highway w/route=ferry r/type=restriction n/barrier -o "$out/roads.osm.pbf" --overwrite --no-progress
osmium tags-filter "$uk" r/type=enforcement n/place -o "$out/extras.osm.pbf" --overwrite --no-progress
python3 "$APP/tools/roadside/extract.py" "$uk" "$out/cameras-found.tsv"
python3 "$APP/tools/roadside/lanes.py" "$uk" "$out/new/uk-lanes.tsv"
# Which lane leads into which, and what the road signs say, at the end of the same file: apps that do not know those lines skip them.
cp "$out/new/uk-lanes.tsv" "$out/lanes-only.tsv"
python3 "$here/tools/routing_core/lane_links.py" "$uk" "$here" "$out/new/uk-lanes.tsv" ||
  { cp "$out/lanes-only.tsv" "$out/new/uk-lanes.tsv"; echo "::warning::No lane links or road signs this time"; }
g++ -std=c++17 -O3 "$here/tools/routing_core/build_core.cpp" -lsqlite3 -o "$out/build_core"
python3 "$here/tools/routing_core/export.py" "$out/roads.osm.pbf" "$here" "$out/core.sqlite" "$out/extras.osm.pbf"
# Roads shut only at set times: a file of their own, which only apps that know the times fetch.
python3 "$here/tools/routing_core/timed_roads.py" "$out/roads.osm.pbf" "$here" "$out/core.sqlite" "$out/new/uk-timed.tsv"
# Footpaths, for the way from the car to the door. Optional too: the app does without.
osmium tags-filter "$uk" w/highway=footway,path,pedestrian,steps,cycleway,bridleway,track -o "$out/paths.osm.pbf" --overwrite --no-progress
python3 "$here/tools/routing_core/walk_paths.py" "$out/paths.osm.pbf" "$out/roads.osm.pbf" "$here" "$out/new/uk-walk.dmwalk"
rm "$out/paths.osm.pbf"
# Chargers, ways in at large places, and the height of the ground (Ordnance Survey). The maps go out without any that cannot be made: the app has
# older ones of the first two in it, and does without the third.
optional() { # NAME LEAST COMMAND...: made whole, and no smaller than LEAST bytes, or not at all
  local name=$1 least=$2; shift 2
  if "$@" "$out/$name" && [ "$(stat -c %s "$out/$name")" -ge "$least" ]; then mv "$out/$name" "$out/new/$name"
  else rm -f "$out/$name"; echo "::warning::No $name this time"; fi
}
# What to look out for on the road: level crossings, fords, low bridges, schools and more. The app has an older one in it.
osmium tags-filter "$uk" n/railway=level_crossing n/highway=speed_camera n/enforcement r/enforcement nwr/amenity=school \
  w/highway=motorway,motorway_link,trunk,trunk_link,primary,primary_link,secondary,secondary_link,tertiary,tertiary_link,unclassified,residential,living_street \
  -o "$out/spots.osm.pbf" --overwrite --no-progress
optional uk-spots.tsv 9000000 timeout 3000 python3 "$APP/tools/roadside/spots.py" "$out/spots.osm.pbf"
rm -f "$out/spots.osm.pbf"
# The lanes read from street photos, as they are in the app's main branch today, so that phones need not wait for a new app.
optional uk-lanes-checked.tsv 1000 curl -fsSL --retry 3 "${CHECKED_URL:-https://raw.githubusercontent.com/phuk-prog/drivemate-app/main/app/src/main/assets/roadside/uk-lanes-checked.tsv}" -o
# Heights of buildings: the map's, and those measured from pictures where it has none. Without the second the file is made of the first.
optional heights-pictures.npz 5000000 timeout 1800 python3 "$here/tools/routing_core/picture_heights.py"
pictures=$out/new/heights-pictures.npz
[ -f "$pictures" ] && mv "$pictures" "$out/heights-pictures.npz" && pictures=$out/heights-pictures.npz || pictures=
osmium tags-filter "$uk" a/height a/building:height a/building:levels -o "$out/high.osm.pbf" --overwrite --no-progress
python3 "$here/tools/routing_core/building_heights.py" "$out/high.osm.pbf" "$out/new/uk-heights.dmhigh" ${pictures:+"$pictures"}
rm -f "$out/high.osm.pbf" "$out/heights-pictures.npz"
# Car parks and where cars go in. The app has an older one in it.
optional uk-parks.dmpark 6000000 timeout 1800 python3 "$here/tools/routing_core/car_parks.py"
osmium tags-filter "$uk" nwr/amenity=charging_station -o "$out/chargers.osm.pbf" --overwrite --no-progress
optional uk-chargers.tsv 250000 python3 "$here/tools/routing_core/chargers.py" "$out/chargers.osm.pbf"
osmium tags-filter "$uk" n/entrance n/amenity=parking_entrance a/amenity a/shop a/tourism a/leisure a/healthcare a/office a/railway=station \
  a/aeroway=terminal,aerodrome a/historic -o "$out/doors.osm.pbf" --overwrite --no-progress
optional uk-doors.tsv 2500000 python3 "$here/tools/routing_core/doors.py" "$out/doors.osm.pbf"
rm "$out/chargers.osm.pbf" "$out/doors.osm.pbf"
python3 -c 'import numpy' 2>/dev/null || python3 -m pip install --quiet --break-system-packages numpy || true
optional uk-terrain.dmhill 10000000 python3 "$here/tools/routing_core/terrain.py"
follow=()
[ -f "$out/old/uk.dmcore.order" ] && follow=(--follow "$out/old/uk.dmcore" "$out/old/uk.dmcore.order")
"$out/build_core" "$out/core.sqlite" "$out/new/uk.dmcore" --order "$out/new/uk.dmcore.order" "${follow[@]}" 2>&1 | tee "$out/build.txt"
[ "$(head -c 8 "$out/new/uk.dmcore")" = DMCORE04 ] || { echo "::error::The core is not format 4"; exit 1; }
mv "$out/core.sqlite.ways" "$out/new/uk.dmcore.ways"
"$TOOLS/dm_roadside_build" "$out/new/uk.dmcore" "$out/new/uk.dmcore.ways" "$out/cameras-found.tsv" "$out/new/uk-cameras.tsv"
ls -l "$out/new"
echo "::endgroup::"

echo "::group::Is it believable?"
python3 "$here/tools/updates/summary.py" make "$out/roads.osm.pbf" "$out/build.txt" "$out/publish/summary.json"
if [ -f "$out/old/summary.json" ]; then
  python3 "$here/tools/updates/summary.py" compare "$out/old/summary.json" "$out/publish/summary.json" | tee "$out/held-back.txt" ||
    { [ "${ACCEPT:-}" = true ] && echo "Accepted by hand."; } || { echo "::error::Held back: too much changed at once"; exit 1; }
fi
rm -f "$out/held-back.txt"
python3 "$here/tools/updates/find_errors.py" "$out/roads.osm.pbf" "$out/publish/map-errors.tsv" "$out/map-errors.md"
# Lane arrows for a person to check, and a page to answer on. The list is not one of the files phones read.
# A list that fails does not hold the maps back.
lanes=$APP/tools/roadside reviewed=$APP/app/src/main/assets/roadside/uk-lanes-reviewed.tsv
if [ -f "$lanes/lane_suspects.py" ]; then
  # Only what a person has checked goes any further.
  python3 "$lanes/lane_review.py" check || { echo "::warning::uk-lanes-reviewed.tsv is not in order: left out"; reviewed=; }
  { python3 "$lanes/lane_suspects.py" "$out/roads.osm.pbf" "$out/publish/lane-review.tsv" --holdout "$out/publish/lane-holdout.tsv" --summary "$out/map-errors.md" \
      --unchecked "$APP/app/src/main/assets/roadside/uk-lanes-checked.tsv" ${reviewed:+--seen "$reviewed"} --seen "$lanes/lanes-rejected.tsv" &&
    python3 "$lanes/lane_review.py" page "$out/publish/lane-review.tsv" "$out/publish/lane-review.html" &&
    python3 "$lanes/lane_review.py" page "$out/publish/lane-holdout.tsv" "$out/publish/lane-holdout.html"
  } || echo "::warning::No list of lanes to check this week"
fi
echo "::endgroup::"

echo "::group::Checks"
side=$out/new/uk-cameras.tsv,$out/new/uk-lanes.tsv,$APP/app/src/main/assets/roadside/uk-lanes-checked.tsv
[ ! -s "$reviewed" ] || side+=,$reviewed
new=("$out/new/uk.dmcore" "$out/new/uk.dmcore.ways")
# Fewer than nine in ten of the app's own cameras or lanes means something was not read, not that they were taken away.
for f in uk-cameras.tsv uk-lanes.tsv; do
  was=$(grep -vc '^#' "$APP/app/src/main/assets/roadside/$f") now=$(grep -vc '^#' "$out/new/$f")
  echo "$f: $was lines in the app, $now now"
  [ $((now * 10)) -ge $((was * 9)) ] || { echo "::error::$f lost too many lines"; exit 1; }
done
head -100 "$APP/tools/routing/reference/journeys.tsv" > "$out/check.tsv"
timed=$(grep -c '^P' "$out/new/uk-timed.tsv")
echo "uk-timed.tsv: $timed pieces of road"
[ "$timed" -ge 1500 ] || { echo "::error::Most of the roads with times are missing"; exit 1; }
# Those roads are used only when they are open (an older app has no such tool).
[ ! -x "$TOOLS/dm_timed_eval" ] || "$TOOLS/dm_timed_eval" "$out/new/uk.dmcore" "$out/new/uk-timed.tsv" "$out/check.tsv"
[ "$(stat -c %s "$out/new/uk-walk.dmwalk")" -ge 20000000 ] || { echo "::error::Most of the footpaths are missing"; exit 1; }
[ ! -x "$TOOLS/dm_walk_eval" ] || "$TOOLS/dm_walk_eval" "$out/new/uk.dmcore" "$out/new/uk-walk.dmwalk"
# The hierarchy against a plain search of every road, then every test drive: arrival, prompts, cameras, wrong turns.
"$TOOLS/dm_route_eval" "$out/new/uk.dmcore" check "$out/check.tsv"
"$TOOLS/dm_guide_eval" "${new[@]}" "$APP/tools/guidance/reference/journeys.tsv" "$out/steps.tsv" "$side"
"$TOOLS/dm_drive_eval" "${new[@]}" synthetic "$APP/tools/guidance/reference/journeys.tsv" --roadside "$side"
"$TOOLS/dm_drive_eval" "${new[@]}" traces "$APP/engine/tests/data/traces" "$APP/tools/guidance/reference/scorecard-routes.tsv" --roadside "$side"
"$TOOLS/dm_eta_eval" "${new[@]}" "$APP/tools/guidance/reference/journeys.tsv"
echo "::endgroup::"

echo "::group::Small updates"
for f in uk.dmcore uk.dmcore.ways; do
  [ -f "$out/old/uk.dmcore.order" ] || continue
  "$delta" make "$out/old/$f" "$out/new/$f" "$out/publish/$f.delta"
  "$delta" apply "$out/old/$f" "$out/publish/$f.delta" "$out/again"
  cmp "$out/again" "$out/new/$f"
  ls -l "$out/publish/$f.delta"
done
echo "::endgroup::"
python3 "$here/tools/updates/publish.py" make-routing "$release" "$edition" "$out/old" "$out/new" "$out/publish"
