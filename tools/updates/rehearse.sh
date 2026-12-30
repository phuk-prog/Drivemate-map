#!/usr/bin/env bash
# rehearse.sh OUT: the weekly job on Wells (osm/), last week and this week, with everything that can go wrong tried.
# Needs $APP and $TOOLS as routing.sh does. Nothing is published.
set -euo pipefail
out=${1:?}
here=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$out"
out=$(cd "$out" && pwd)
for f in "$here"/tools/updates/*.sh; do bash -n "$f"; done
python3 "$here/tools/updates/rehearse.py" parts "$here/tools/updates"

echo "== two weeks of Wells"
python3 "$here/tools/updates/rehearse.py" weeks "$here/osm/wells-somerset-2026-11-18.osm" "$out"

echo "== Geofabrik is down and our newest copy is missing"
python3 "$here/tools/updates/rehearse.py" backup "$out"
day=$(UK_URL=file:///missing COPY_URL=file:///missing OLDER_URL="file://$out/sites/older" PLANET_URL="file://$out/sites/day" \
  LEAST_BYTES=1000 RETRIES=0 COPY_RETRIES=0 RETRY_DELAY=0 bash "$here/tools/updates/fetch_uk.sh" "$out/backup.osm.pbf" | tail -1)
[ "$day" = "$(date -u -d yesterday +%F)" ] || { echo "The backup map is from '$day'"; exit 1; }
osmium cat "$out/backup.osm.pbf" -f opl | grep 'Backup%20%Road' > /dev/null   # not -q: it stops reading early, which fails the pipe
if UK_URL=file:///missing COPY_URL=file:///missing OLDER_URL=file:///missing RETRIES=0 COPY_RETRIES=0 RETRY_DELAY=0 \
  bash "$here/tools/updates/fetch_uk.sh" "$out/none.osm.pbf"; then echo "No map at all went unnoticed"; exit 1; fi

echo "== build both weeks"
g++ -std=c++17 -O2 "$here/tools/routing_core/build_core.cpp" -lsqlite3 -o "$out/build_core"
mkdir -p "$out/old" "$out/new" "$out/publish"
for week in old new; do
  osmium tags-filter "$out/$week.osm.pbf" w/highway w/route=ferry r/type=restriction n/barrier -o "$out/$week-roads.osm.pbf" --overwrite --no-progress
  osmium tags-filter "$out/$week.osm.pbf" r/type=enforcement n/place -o "$out/$week-extras.osm.pbf" --overwrite --no-progress
  python3 "$APP/tools/roadside/lanes.py" "$out/$week.osm.pbf" "$out/$week/uk-lanes.tsv"
  python3 "$here/tools/routing_core/lane_links.py" "$out/$week.osm.pbf" "$here" "$out/$week/uk-lanes.tsv"
  python3 "$APP/tools/roadside/spots.py" "$out/$week.osm.pbf" "$out/$week/uk-spots.tsv"
  python3 "$APP/tools/roadside/extract.py" "$out/$week.osm.pbf" "$out/$week-cameras.tsv"
  python3 "$here/tools/routing_core/export.py" "$out/$week-roads.osm.pbf" "$here" "$out/$week.sqlite" "$out/$week-extras.osm.pbf"
  python3 "$here/tools/routing_core/timed_roads.py" "$out/$week-roads.osm.pbf" "$here" "$out/$week.sqlite" "$out/$week/uk-timed.tsv"
  python3 "$here/tools/routing_core/walk_paths.py" "$out/$week.osm.pbf" "$out/$week-roads.osm.pbf" "$here" "$out/$week/uk-walk.dmwalk"
  python3 "$here/tools/routing_core/building_heights.py" "$out/$week.osm.pbf" "$out/$week/uk-heights.dmhigh"
  follow=()
  [ "$week" = new ] && follow=(--follow "$out/old/uk.dmcore" "$out/old/uk.dmcore.order")
  "$out/build_core" "$out/$week.sqlite" "$out/$week/uk.dmcore" --order "$out/$week/uk.dmcore.order" "${follow[@]}" 2>&1 | tee "$out/$week-build.txt" | tail -2
  mv "$out/$week.sqlite.ways" "$out/$week/uk.dmcore.ways"
  "$TOOLS/dm_roadside_build" "$out/$week/uk.dmcore" "$out/$week/uk.dmcore.ways" "$out/$week-cameras.tsv" "$out/$week/uk-cameras.tsv"
  python3 "$here/tools/updates/summary.py" make "$out/$week-roads.osm.pbf" "$out/$week-build.txt" "$out/$week-summary.json"
done

grep -aq mini_roundabout "$out/new/uk.dmcore.ways" || { echo "Mini-roundabouts have been left out"; exit 1; }

echo "== the small updates lead to the same files, and routes are right"
for f in uk.dmcore uk.dmcore.ways; do
  "$TOOLS/dm_data_delta" make "$out/old/$f" "$out/new/$f" "$out/publish/$f.delta"
  "$TOOLS/dm_data_delta" apply "$out/old/$f" "$out/publish/$f.delta" "$out/again"
  cmp "$out/again" "$out/new/$f"
done
printf 'wells\tshort\t51.2091\t-2.6461\t51.2180\t-2.6330\n' > "$out/journey.tsv"
"$TOOLS/dm_route_eval" "$out/new/uk.dmcore" check "$out/journey.tsv" | tee "$out/check.txt"
grep -q 'mismatches 0' "$out/check.txt"

echo "== a street shut in school hours is in the file for the apps that know it, and not in the map for those that do not"
python3 "$here/tools/updates/rehearse.py" timed "$out"
if [ -x "$TOOLS/dm_timed_eval" ]; then "$TOOLS/dm_timed_eval" "$out/new/uk.dmcore" "$out/new/uk-timed.tsv" "$out/journey.tsv" plain | tee "$out/timed.txt"; fi

echo "== on foot through Wells"
if [ -x "$TOOLS/dm_walk_eval" ]; then
  "$TOOLS/dm_walk_eval" "$out/new/uk.dmcore" "$out/new/uk-walk.dmwalk" "$out/new/uk.dmcore.ways" 51.2094 -2.6470 51.2104 -2.6435 | tee "$out/walk.txt"
  grep -q "You are there\|close by" "$out/walk.txt"
fi

echo "== an ordinary week passes; a lost road does not"
python3 "$here/tools/updates/summary.py" compare "$out/old-summary.json" "$out/new-summary.json"
python3 "$here/tools/updates/find_errors.py" "$out/new-roads.osm.pbf" "$out/errors.tsv" "$out/errors.md"
if [ -f "$APP/tools/roadside/lane_suspects.py" ]; then
  python3 "$APP/tools/roadside/lane_review.py" check
  python3 "$APP/tools/roadside/lane_suspects.py" "$out/new-roads.osm.pbf" "$out/lane-review.tsv" --holdout "$out/lane-holdout.tsv" --summary "$out/errors.md" \
    --seen "$APP/app/src/main/assets/roadside/uk-lanes-reviewed.tsv"
  python3 "$APP/tools/roadside/lane_review.py" page "$out/lane-review.tsv" "$out/lane-review.html"
  grep -q '^# NOT CHECKED' "$out/lane-review.tsv" || { echo "The list of lanes does not say it is unchecked"; exit 1; }
fi
python3 "$here/tools/updates/rehearse.py" after "$out"
echo "Rehearsal passed."
