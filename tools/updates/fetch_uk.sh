#!/usr/bin/env bash
# fetch_uk.sh OUT.osm.pbf: the newest UK map, checked. Prints its day (YYYY-MM-DD) on the last line.
# From Geofabrik; if that cannot be reached, from the last map we used plus OpenStreetMap's own daily changes.
set -euo pipefail
out=${1:?}
here=$(cd "$(dirname "$0")/../.." && pwd)
url=${UK_URL:-https://download.geofabrik.de/europe/united-kingdom-latest.osm.pbf}
planet=${PLANET_URL:-https://planet.openstreetmap.org/replication/day}
copy=${COPY_URL:-https://github.com/phuk-prog/Drivemate-map/releases/download/uk-source-latest}
# An older copy that stays published, for when uk-source-latest is missing or damaged.
older=${OLDER_URL:-https://github.com/phuk-prog/Drivemate-map/releases/download/uk-map-20261215T101629Z-edfb76546e63}
least=${LEAST_BYTES:-1500000000}
agent="DriveMate-map-updates/1.0 (https://github.com/phuk-prog/Drivemate-map)"
get() { curl -fsSL --retry "${RETRIES:-5}" --retry-delay "${RETRY_DELAY:-60}" --retry-all-errors --connect-timeout 30 -A "$agent" "$@"; }

big_enough() { [ "$(stat -c %s "$out")" -gt "$least" ] || { echo "The UK map is much too small" >&2; return 1; }; }

from_geofabrik() {
  local try want got day
  for try in 1 2 3; do
    want=$(get "$url.md5" | cut -d' ' -f1) || return 1
    get -o "$out" "$url" || return 1
    got=$(md5sum "$out" | cut -d' ' -f1)
    [ "$want" = "$got" ] && break
    # A new file can be put up between the two downloads.
    [ "$try" = 3 ] && { echo "The UK map does not match its MD5" >&2; return 1; }
    sleep "${RETRY_DELAY:-120}"
  done
  big_enough || return 1
  day=$(osmium fileinfo -g header.option.osmosis_replication_timestamp "$out" | cut -c1-10) || return 1
  [ "$(date -d "$day" +%s)" -gt "$(date -d '4 days ago' +%s)" ] || { echo "The UK map is from $day: too old" >&2; return 1; }
  echo "$day"
}

# our_copy URL LIST: a map we published in parts, put together in $out. Prints the day it is from.
our_copy() {
  local work=$out.work sha name
  RETRIES=${COPY_RETRIES:-2} get -o "$work/list.json" "$1/$2" || return 1
  python3 -c 'import json,sys
for p in json.load(open(sys.argv[1]))["parts"]: print(p["sha256"], p["name"])' "$work/list.json" > "$work/parts" || return 1
  : > "$out"
  while read -r sha name; do
    get -o "$work/part" "$1/$name" || return 1
    echo "$sha  $work/part" | sha256sum -c --quiet >&2 || return 1
    cat "$work/part" >> "$out"
  done < "$work/parts"
  rm -f "$work/part"
  python3 -c 'import json,sys
m = json.load(open(sys.argv[1])); print((m.get("date") or m["source_replication_timestamp"])[:10])' "$work/list.json"
}

# The day is the one the changes run up to: the last whole day before `timestamp`.
from_openstreetmap() {
  local work=$out.work base day last n path stamp
  mkdir -p "$work"
  base=$(our_copy "$copy" source.json) || base=$(our_copy "$older" manifest.json) || return 1
  echo "starting from our copy of $base" >&2
  last=$(get "$planet/state.txt" | sed -n 's/^sequenceNumber=//p') || return 1
  day=$base
  # From the change file that starts on or before the copy's day. Doing a day twice does no harm.
  for ((n = last - ($(date -u +%s) - $(date -u -d "$base" +%s)) / 86400 - 1; n <= last; n++)); do
    path=$(printf '%09d' "$n")
    path=${path:0:3}/${path:3:3}/${path:6:3}
    stamp=$(get "$planet/$path.state.txt" | sed -n 's/^timestamp=\(..........\).*/\1/p') || return 1
    [[ "$stamp" > "$base" ]] || continue
    get -o "$work/day.osc.gz" "$planet/$path.osc.gz" || return 1
    osmium apply-changes "$out" "$work/day.osc.gz" -o "$work/all.osm.pbf" --overwrite --no-progress || return 1
    osmium extract -p "$here/tiles/boundaries/united-kingdom.poly" -s complete_ways "$work/all.osm.pbf" -o "$out" --overwrite --no-progress || return 1
    day=$(date -u -d "$stamp - 1 day" +%F)
    echo "changes of $day added" >&2
  done
  big_enough || return 1
  [ "$(date -d "$day" +%s)" -gt "$(date -d '4 days ago' +%s)" ] || { echo "The rebuilt UK map only reaches $day" >&2; return 1; }
  echo "$day"
}

if day=$(from_geofabrik); then
  echo "source: Geofabrik" >&2
elif day=$(from_openstreetmap); then
  echo "::warning::Geofabrik could not be used, so the last map was brought up to date from planet.openstreetmap.org" >&2
else
  echo "::error::No UK map could be fetched from Geofabrik or OpenStreetMap" >&2
  exit 1
fi
echo "$day"
