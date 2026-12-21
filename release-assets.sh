#!/usr/bin/env bash
# The files of one public leyla-ffmpeg release, from what the builds wrote:
# build.sh's ffmpeg-<arch>.deb and build-static.sh's ffmpeg-<target>.tar.xz
# (or .zip for win64) and source-<target>.tar.gz, renamed to carry the
# version, with SHA256SUMS, a CycloneDX SBOM of the recipe (pins.py sbom)
# and check.sh's report for each Linux build that runs here.
#
#   deploy/ffmpeg/release-assets.sh <in dir> <out dir>
#
# Prints the gh command that would publish them; publishes nothing itself.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
in="${1:?the directory holding the built files}" out="${2:?an output directory}"
mkdir -p "$out"
eval "$(grep -E '^JELLYFIN_TAG=' "$here/build.sh")"
deb_tag="$(bash "$here/build.sh" tag)"
version="${deb_tag%-*}-leyla.${deb_tag##*-}"
# Reproducible metadata: the SBOM's timestamp is the recipe's last commit.
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$here" log -1 --format=%ct -- . 2>/dev/null || date +%s)}"

n=0
for f in "$in"/ffmpeg-amd64.deb "$in"/ffmpeg-arm64.deb "$in"/ffmpeg-linux64.tar.xz "$in"/ffmpeg-linuxarm64.tar.xz \
         "$in"/ffmpeg-win64.zip "$in"/source-*.tar.gz; do
  [ -f "$f" ] || continue
  base="$(basename "$f")"
  cp -p "$f" "$out/leyla-${base/ffmpeg-/ffmpeg-$version-}"
  n=$((n + 1))
done
[ "$n" -gt 0 ] || { echo "no built files in $in" >&2; exit 1; }
python3 "$here/pins.py" sbom --out "$out/sbom.cdx.json" >/dev/null

# check.sh on each Linux static build this host can run.
for t in linux64 linuxarm64; do
  a="$out/leyla-ffmpeg-$version-$t.tar.xz"
  [ -f "$a" ] || continue
  d="$(mktemp -d)"
  tar -xJf "$a" -C "$d"
  if "$(find "$d" -name ffmpeg -type f | head -1)" -version >/dev/null 2>&1; then
    bash "$here/check.sh" "$d" > "$out/check-$t.txt" 2>&1 || echo "check.sh found failures in $t: $out/check-$t.txt" >&2
  fi
  rm -rf "$d"
done

(cd "$out" && sha256sum -- * | grep -v ' SHA256SUMS$' > SHA256SUMS)
echo "$out: $n builds, version $version"
echo "publish: gh release create v$version --repo tropicalthink/leyla-ffmpeg --notes-file <notes> $out/*"
