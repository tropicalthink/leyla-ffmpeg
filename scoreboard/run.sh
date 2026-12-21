#!/usr/bin/env bash
# Runs scoreboard.py on several ffmpeg builds in one Debian trixie container,
# on a fixed CPU set, so every build meets the same cores and libraries.
#
#   deploy/ffmpeg/scoreboard/run.sh [--cpus 0-5] [--repeat 3] [--only REGEX] [--source FILE]
#                                   --out DIR  NAME=BUILD [NAME=BUILD ...]
#
# BUILD is a directory with ffmpeg and ffprobe in it (a static build, or an
# unpacked archive), a .tar.xz of one, or a jellyfin-style .deb (unpacked
# beside the others, its Depends installed in the container, its bundled
# libraries put on LD_LIBRARY_PATH). A directory with a lib/ beside its
# binaries (from-image.sh: another product's build out of its image) gets
# lib/ on LD_LIBRARY_PATH. The first build makes the inputs.
# Writes DIR/scoreboard.json and DIR/scoreboard.md; DIR/work keeps the
# inputs for the next run.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cpus="" repeat=3 only="" source="" out=""
while [ $# -gt 0 ]; do
  case "$1" in
    --cpus) cpus="$2"; shift 2 ;;
    --repeat) repeat="$2"; shift 2 ;;
    --only) only="$2"; shift 2 ;;
    --source) source="$(realpath "$2")"; shift 2 ;;
    --out) out="$(realpath -m "$2")"; shift 2 ;;
    *) break ;;
  esac
done
[ -n "$out" ] && [ $# -gt 0 ] || { sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
mkdir -p "$out/builds" "$out/work"

depends=""
args=()
for spec in "$@"; do
  name="${spec%%=*}" path="$(realpath "${spec#*=}")"
  dest="$out/builds/$name"
  rm -rf "$dest"; mkdir -p "$dest"
  case "$path" in
    *.deb)
      dpkg-deb -x "$path" "$dest"
      depends="$depends, $(dpkg-deb -f "$path" Depends)"
      lib="$(dirname "$(find "$dest" -name 'libavcodec.so*' -print -quit)")"
      args+=(--build "$name=/sb/builds/$name:/sb/builds/$name${lib#"$dest"}")
      ;;
    *.tar.xz)
      tar -xJf "$path" -C "$dest"
      args+=(--build "$name=/sb/builds/$name")
      ;;
    *)
      cp -a "$path/." "$dest/"
      if [ -d "$dest/lib" ]; then
        args+=(--build "$name=/sb/builds/$name:/sb/builds/$name/lib")
      else
        args+=(--build "$name=/sb/builds/$name")
      fi
      ;;
  esac
done

image="leyla-ffmpeg-scoreboard:$(printf '%s' "$depends" | sha256sum | cut -c1-12)"
if ! docker image inspect "$image" >/dev/null 2>&1; then
  install="python3"
  printf 'FROM debian:trixie-slim\nRUN apt-get update -qq && apt-get install -y -qq --no-install-recommends python3 %s && rm -rf /var/lib/apt/lists/*\n' \
    "${depends:+&& apt-get satisfy -y -qq --no-install-recommends '${depends#, }'}" | docker build -q -t "$image" -
fi

# /tmp in memory: job_hls_fmp4_copy writes its segments there, and on the
# container's disk the run measured writeback (2026-12-14: 0.23 to 1.08 s
# wall for the same 0.3 to 0.4 CPU seconds across builds; about 0.2 s each
# on a tmpfs).
docker_args=(--rm --tmpfs /tmp:size=1g -v "$out:/sb" -v "$here/scoreboard.py:/scoreboard.py:ro" -v "$here/../check.sh:/check.sh:ro")
[ -z "$cpus" ] || docker_args+=(--cpuset-cpus "$cpus")
[ -z "$source" ] || docker_args+=(-v "$source:/source:ro")
run_args=(run "${args[@]}" --work /sb/work --out /sb/scoreboard.json --repeat "$repeat")
[ -z "$only" ] || run_args+=(--only "$only")
[ -z "$source" ] || run_args+=(--source /source)
docker run "${docker_args[@]}" "$image" python3 /scoreboard.py "${run_args[@]}"
docker run --rm -v "$out:/sb" -v "$here/scoreboard.py:/scoreboard.py:ro" "$image" \
  python3 /scoreboard.py report /sb/scoreboard.json > "$out/scoreboard.md"
echo "wrote $out/scoreboard.md"
