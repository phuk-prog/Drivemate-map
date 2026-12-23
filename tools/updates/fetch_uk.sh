#!/usr/bin/env bash
# fetch_uk.sh OUT.osm.pbf: the newest UK map from Geofabrik, checked. Prints its day (YYYY-MM-DD) on the last line.
set -euo pipefail
out=$1
url=https://download.geofabrik.de/europe/united-kingdom-latest.osm.pbf
agent="DriveMate-map-updates/1.0 (https://github.com/phuk-prog/Drivemate-map)"
get() { curl -fsSL --retry 8 --retry-delay 60 --retry-all-errors --connect-timeout 30 -A "$agent" "$@"; }
for try in 1 2 3; do
  want=$(get "$url.md5" | cut -d' ' -f1)
  get -o "$out" "$url"
  got=$(md5sum "$out" | cut -d' ' -f1)
  [ "$want" = "$got" ] && break
  # A new file can be put up between the two downloads.
  [ "$try" = 3 ] && { echo "::error::The UK map does not match its MD5" >&2; exit 1; }
  sleep 120
done
[ "$(stat -c %s "$out")" -gt 1500000000 ] || { echo "::error::The UK map is much too small" >&2; exit 1; }
day=$(osmium fileinfo -g header.option.osmosis_replication_timestamp "$out" | cut -c1-10)
[ "$(date -d "$day" +%s)" -gt "$(date -d '4 days ago' +%s)" ] || { echo "::error::The UK map is from $day: too old" >&2; exit 1; }
echo "$day"
