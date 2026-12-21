#!/usr/bin/env bash
# Fuzzes the demuxers a media library feeds Leyla's ffmpeg, on the source a
# build compiles (tree.sh): FFmpeg's own tools/target_dem_fuzzer.c, one
# libFuzzer binary per demuxer, built with clang's AddressSanitizer and
# UndefinedBehaviorSanitizer. Seeds are short files of each format made by
# an ffmpeg you name; without one each target starts from nothing.
#
#   deploy/ffmpeg/fuzz.sh <tree> <out> [seconds per demuxer] [demuxer ...]
#   FFMPEG=/path/to/ffmpeg deploy/ffmpeg/fuzz.sh /tmp/tree /tmp/fuzz 300
#
# Needs clang with libFuzzer (Debian: clang). A crash leaves its input in
# <out>/<demuxer>/crash-*; the script exits 1 if any target found one.
set -uo pipefail
tree="${1:?a tree from tree.sh}" out="${2:?an output directory}" secs="${3:-120}"
shift $(( $# < 3 ? $# : 3 ))
demuxers=("$@")
[ ${#demuxers[@]} -gt 0 ] || demuxers=(matroska mov mpegts avi asf ogg flac mp3 wav aac ac3 eac3 dts truehd srt ass webvtt)
mkdir -p "$out"
out="$(cd "$out" && pwd)"
jobs="${FUZZ_JOBS:-$(nproc)}"

if [ ! -f "$tree/.leyla-fuzz-built" ]; then
  (cd "$tree" && ./configure --cc=clang --cxx=clang++ --ld=clang++ --toolchain=clang-asan \
     --extra-cflags='-fsanitize=fuzzer-no-link,undefined -fno-sanitize-recover=undefined' \
     --extra-ldflags='-fsanitize=undefined' \
     --enable-ossfuzz --libfuzzer=-fsanitize=fuzzer --disable-x86asm --disable-programs --disable-doc \
     --disable-network --disable-hwaccels --disable-encoders --disable-muxers --disable-devices \
     --disable-filters --disable-bsfs --enable-bsf=aac_adtstoasc,extract_extradata \
     >"$out/configure.log" 2>&1) || { echo "configure failed: $out/configure.log" >&2; exit 2; }
  touch "$tree/.leyla-fuzz-built"
fi

fails=0
for d in "${demuxers[@]}"; do
  t="tools/target_dem_${d}_fuzzer"
  (cd "$tree" && nice make -j"$jobs" "$t" >"$out/build-$d.log" 2>&1) || { echo "$d: build failed ($out/build-$d.log)"; fails=$((fails + 1)); continue; }
  mkdir -p "$out/$d/corpus"
  if [ -n "${FFMPEG:-}" ] && [ -z "$(ls -A "$out/$d/corpus")" ]; then
    case "$d" in
      srt|ass|webvtt) printf '1\n00:00:00,000 --> 00:00:01,000\nhello\n' > "$out/$d/corpus/seed" ;;
      *) "$FFMPEG" -v error -f lavfi -i "testsrc2=s=64x48:d=0.3" -f lavfi -i "sine=d=0.3" -shortest -f "$d" -y "$out/$d/corpus/seed" 2>/dev/null ||
         "$FFMPEG" -v error -f lavfi -i "sine=d=0.3" -f "$d" -y "$out/$d/corpus/seed" 2>/dev/null || true ;;
    esac
  fi
  (cd "$out/$d" && ASAN_OPTIONS=detect_leaks=0 "$tree/$t" -max_total_time="$secs" -rss_limit_mb=2560 -timeout=25 corpus >"$out/run-$d.log" 2>&1)
  rc=$?
  execs="$(grep -o 'stat::number_of_executed_units: *[0-9]*' "$out/run-$d.log" | grep -o '[0-9]*$' || true)"
  [ -n "$execs" ] || execs="$(grep -oE '#[0-9]+' "$out/run-$d.log" | tail -1 | tr -d '#')"
  if ls "$out/$d"/crash-* "$out/$d"/leak-* "$out/$d"/timeout-* >/dev/null 2>&1 || [ "$rc" != 0 ]; then
    echo "$d: FOUND something after ${execs:-?} runs (rc $rc): $(ls "$out/$d" | grep -E '^(crash|leak|timeout|oom)-' | head -3 | tr '\n' ' ') log $out/run-$d.log"
    fails=$((fails + 1))
  else
    echo "$d: clean, ${execs:-?} runs in ${secs} s"
  fi
done
[ "$fails" = 0 ]
