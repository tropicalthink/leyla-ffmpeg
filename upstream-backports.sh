#!/usr/bin/env bash
# Makes leyla-upstream-<version>.patch: the commits of an FFmpeg point
# release past jellyfin-ffmpeg's base that apply on jellyfin's tree once its
# own series is applied, as one quilt patch (README.md, quilt patch 8999).
#
#   deploy/ffmpeg/upstream-backports.sh <from tag> <to tag>    # e.g. n8.1.3 n8.1.4
#
# Writes leyla-upstream-<to version>.patch here, its header naming every
# commit left out. Needs git and network; a few hundred MB in a temp dir.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
from="${1:?from tag, e.g. n8.1.3}" to="${2:?to tag, e.g. n8.1.4}"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
# jellyfin's tree with only jellyfin's series applied (no Leyla patch).
eval "$(grep -E '^JELLYFIN_(TAG|COMMIT)=' "$here/build.sh")"
git clone -q --depth 1 --branch "$JELLYFIN_TAG" https://github.com/jellyfin/jellyfin-ffmpeg.git "$work/jf" 2>/dev/null
while read -r p; do
  case "$p" in ''|'#'*) continue ;; esac
  patch -d "$work/jf" -p1 -s -F 0 -N < "$work/jf/debian/patches/$p" >/dev/null
done < "$work/jf/debian/patches/series"
rm -rf "$work/jf/.git"
cp -a "$work/jf" "$work/base"
git clone -q --filter=blob:none --no-checkout --single-branch --branch "release/${to#n}" https://github.com/FFmpeg/FFmpeg.git "$work/ff" 2>/dev/null ||
  git clone -q --filter=blob:none --no-checkout https://github.com/FFmpeg/FFmpeg.git "$work/ff"
git -C "$work/ff" fetch -q --filter=blob:none origin tag "$from" tag "$to"
git -C "$work/ff" format-patch -q --no-signature -o "$work/fp" "$from..$to"
: > "$work/skipped"
n=0
for f in "$work"/fp/*.patch; do
  if (cd "$work/jf" && git apply --check "$f" 2>/dev/null); then
    (cd "$work/jf" && git apply "$f"); n=$((n + 1))
  else
    sed -n 's/^Subject: \[PATCH [0-9/]*\] //p' "$f" | head -1 >> "$work/skipped"
  fi
done
total="$(ls "$work"/fp/*.patch | wc -l)"
out="$here/leyla-upstream-${to#n}.patch"
{
  echo "Leyla: the fixes of FFmpeg $to that apply to jellyfin-ffmpeg $JELLYFIN_TAG's tree"
  echo "once jellyfin's own series is applied: $n of the $total commits in $from..$to, as"
  echo "one patch (README.md). Made by upstream-backports.sh. Left out, as they do"
  echo "not apply on jellyfin's tree (most touch files its series rewrites):"
  sed 's/^/  - /' "$work/skipped"
  echo
  (cd "$work" && diff -ruN base jf || true)
} > "$out"
echo "wrote $out: $n of $total commits, $(wc -l < "$work/skipped") left out"
