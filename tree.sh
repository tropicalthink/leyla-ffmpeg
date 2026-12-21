#!/usr/bin/env bash
# The source tree a build compiles, without building it: jellyfin-ffmpeg at
# build.sh's pin, leyla.patch (deb) or leyla-static.patch (static) applied,
# LEYLA_QUILT added to the series and the whole series applied the way
# dpkg-source does (patch -p1, no fuzz). For writing a patch against what
# ships, checking a pin bump, and the scoreboard's minimal test builds.
#
#   deploy/ffmpeg/tree.sh <dest dir> [deb|static]
#
# Fails on the first patch that does not apply, naming it.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dest="${1:?destination directory}" flavour="${2:-deb}"
eval "$(grep -E '^(JELLYFIN_(TAG|COMMIT)|LEYLA_QUILT)=' "$here/build.sh"; sed -n '/^thumb_patch() {/,/^}/p; /^add_leyla_patches() {/,/^}/p' "$here/build.sh")"
[ ! -e "$dest" ] || { echo "$dest exists" >&2; exit 1; }
git clone -q --depth 1 --branch "$JELLYFIN_TAG" https://github.com/jellyfin/jellyfin-ffmpeg.git "$dest" 2>/dev/null
[ "$(git -C "$dest" rev-parse HEAD)" = "$JELLYFIN_COMMIT" ] || { echo "$JELLYFIN_TAG is not $JELLYFIN_COMMIT" >&2; exit 1; }
case "$flavour" in
  deb) git -C "$dest" apply "$here/leyla.patch" ;;
  static) git -C "$dest" apply "$here/leyla-static.patch" ;;
  *) echo "deb or static" >&2; exit 1 ;;
esac
add_leyla_patches "$dest"
while read -r p; do
  case "$p" in ''|'#'*) continue ;; esac
  patch -d "$dest" -p1 -s -F 0 -N --no-backup-if-mismatch < "$dest/debian/patches/$p" >/dev/null || {
    echo "$p does not apply without fuzz" >&2; exit 1; }
done < "$dest/debian/patches/series"
echo "$dest: $JELLYFIN_TAG, $flavour, $(grep -c . "$dest/debian/patches/series") patches applied"
