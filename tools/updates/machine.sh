#!/usr/bin/env bash
# machine.sh APP: makes a GitHub build machine ready (memory, map tools) and builds the engine's tools in ./tools-built.
set -euo pipefail
sudo fallocate -l 12G /mnt/map-swap
sudo chmod 600 /mnt/map-swap
sudo mkswap /mnt/map-swap
sudo swapon /mnt/map-swap
sudo apt-get update -qq
sudo apt-get install -y -qq osmium-tool libsqlite3-dev ninja-build
pip install -q osmium==4.4.0 numpy pyarrow==27.0.0 shapely==2.2.0
cmake -S "$1/engine" -B tools-built -G Ninja -DDM_BUILD_MAP_GL=OFF
cmake --build tools-built
df -h /
free -g
