#!/usr/bin/env bash
# packs.sh UK.osm.pbf DAY OUT: the week's detailed regions, their deltas and map-packs.json, in OUT/publish.
# Needs: $TOOLS (the engine's tools, built).
set -euo pipefail
uk=$1 day=$2 out=${3:?}
here=$(cd "$(dirname "$0")/../.." && pwd)
release=map-packs-${day//-/}
# The same versions as tools/build_tiles.sh.
planetiler=0.10.2 planetiler_sha=f310bd0413e2e4512b27f4046d418664e8e1d3bf31603c2a70e23de06c167e4d
pmtiles=1.31.2 pmtiles_sha=3ed7dbf4ec2e6dfe5e25b6f70d1ffc932729f93c86db353bf514dd71010a312f
mkdir -p "$out/bin" "$out/old" "$out/publish"
get() { curl -fsSL --retry 8 --retry-delay 30 --retry-all-errors -A "DriveMate-map-updates/1.0" -o "$2" "$1"; }
get "https://github.com/onthegomap/planetiler/releases/download/v$planetiler/planetiler.jar" "$out/bin/planetiler.jar"
get "https://github.com/protomaps/go-pmtiles/releases/download/v$pmtiles/go-pmtiles_${pmtiles}_Linux_x86_64.tar.gz" "$out/bin/pmtiles.tgz"
printf '%s  %s\n' "$planetiler_sha" "$out/bin/planetiler.jar" "$pmtiles_sha" "$out/bin/pmtiles.tgz" | sha256sum -c
tar -xzf "$out/bin/pmtiles.tgz" -C "$out/bin" pmtiles
get https://osmdata.openstreetmap.de/download/water-polygons-split-3857.zip "$out/water.zip"

echo "::group::UK pictures"
java -Xmx8g -jar "$out/bin/planetiler.jar" shortbread --osm_path="$uk" --ocean_path="$out/water.zip" \
  --polygon="$here/tiles/boundaries/united-kingdom.poly" --maxzoom=14 --storage=mmap --tmpdir="$out/tmp" \
  --output="$out/uk.pmtiles" --force --nodemap-type=sortedtable
echo "::endgroup::"

python3 "$here/tools/updates/publish.py" list-packs "$here/tiles/map-pack-regions.json" | while read -r id bbox; do
  echo "::group::$id"
  "$out/bin/pmtiles" extract "$out/uk.pmtiles" "$out/cut.pmtiles" --bbox="$bbox" > /dev/null
  # Without the layers and properties the app never draws: about half the size. Then every shape and label the app makes of the
  # two is compared, so nothing that is seen can go missing.
  "$TOOLS/dm_data_delta" slim "$out/cut.pmtiles" "$out/publish/$id.pmtiles"
  "$TOOLS/dm_data_delta" looks "$out/cut.pmtiles" "$out/publish/$id.pmtiles"
  "$out/bin/pmtiles" verify "$out/publish/$id.pmtiles"
  if python3 "$here/tools/updates/publish.py" fetch-pack "$id" "$out/old/now.pmtiles"; then
    "$TOOLS/dm_data_delta" make "$out/old/now.pmtiles" "$out/publish/$id.pmtiles" "$out/publish/$id.delta"
    "$TOOLS/dm_data_delta" apply "$out/old/now.pmtiles" "$out/publish/$id.delta" "$out/again"
    cmp "$out/again" "$out/publish/$id.pmtiles"
  fi
  ls -l "$out/publish/$id".*
  echo "::endgroup::"
done
python3 "$here/tools/updates/publish.py" make-packs "$release" "$day" "$here/tiles/map-pack-regions.json" "$out/publish"
