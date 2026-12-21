#!/usr/bin/env bash
# Runs a long ffmpeg build with a disk floor: when the filesystem holding
# $GUARD_PATH (default $HOME) drops under $MIN_FREE_GB (default 40) free,
# the build's process group and every container whose name starts with
# $GUARD_CONTAINERS (default leyla-ffmpeg-build) are killed and the guard
# exits 99. A static build once filled its host's root disk beside CI.
#
#   MIN_FREE_GB=40 deploy/ffmpeg/guard.sh ./build.sh images
#
# The guard's own pid is the group's: kill -- -<pid> stops it all.
set -uo pipefail
min="${MIN_FREE_GB:-40}" path="${GUARD_PATH:-$HOME}" prefix="${GUARD_CONTAINERS:-leyla-ffmpeg-build}"
free_gb() { df -BG --output=avail "$path" | tail -1 | tr -dc 0-9; }
[ "$(free_gb)" -ge "$min" ] || { echo "guard: $(free_gb) GB free under $path, below $min: not starting" >&2; exit 99; }
"$@" &
child=$!
while kill -0 "$child" 2>/dev/null; do
  if [ "$(free_gb)" -lt "$min" ]; then
    echo "guard: $(free_gb) GB free under $path, below $min: stopping the build" >&2
    docker ps --format '{{.Names}}' | grep "^$prefix" | xargs -r docker kill >/dev/null 2>&1
    kill -- -"$(ps -o pgid= $$ | tr -d ' ')" 2>/dev/null
    exit 99
  fi
  sleep 20
done
wait "$child"
