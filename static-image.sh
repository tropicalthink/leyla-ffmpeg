#!/usr/bin/env bash
# Publishes build-static.sh's output the way build.sh publishes the .debs:
#
#   <registry>/tropicalthink/leyla-ffmpeg-static:<tag>         ffmpeg-<target>.tar.xz per target
#   <registry>/tropicalthink/leyla-ffmpeg-static-source:<tag>  source-<target>.tar.gz per target
#   <registry>/tropicalthink/leyla-ffmpeg-helper:<helper tag>         ffmpeg-win64-helper.zip
#   <registry>/tropicalthink/leyla-ffmpeg-helper-source:<helper tag>  source-win64-helper.tar.gz
#
#   deploy/ffmpeg/static-image.sh tag                 # the tag the release job names
#   deploy/ffmpeg/static-image.sh helper-tag          # the helper images' tag (windows.yml)
#   deploy/ffmpeg/static-image.sh images <out dir>    # pack build-static.sh's output, local only
#   deploy/ffmpeg/static-image.sh base-tag            # the Linux archives' tag (no Windows-only patch)
#   deploy/ffmpeg/static-image.sh windows-images <out dir>  # the base images with a new win64 build over them
#   deploy/ffmpeg/static-image.sh ensure              # push unless the registry has them
#
# A static build takes hours, so it is built (build-static.sh, one
# target at a time, never beside CI), packed with `images` and loaded into
# the CI daemon (README.md); rust.yml's ci-image job runs `ensure`, which
# pushes what it finds there with CI's registry login. The tag hashes the
# pins, leyla-static.patch and the target list, so a patch edit or a new
# target names a new image and the release jobs fail until it is built.
# The Linux archives are the release packages' ffmpeg (release-packages);
# win64 is a zip, ffmpeg-win64.zip, the Windows installer's
# (release-windows). The encode helper's build (build-static.sh
# win64-helper) is its own pair of images, so a change to
# the helper's protocols names a new helper image and leaves the server's
# alone; the Windows app's zip carries its ffmpeg.exe (windows.yml).
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REGISTRY="${CI_REGISTRY:-localhost:5000}"
TARGETS=(linux64 linuxarm64 win64)
HELPER_TARGETS=(win64-helper)

# The patch without its cross-toolchain hunks (builder/images/*/ct-ng-config):
# those only say which mirror crosstool-ng fetches its checksummed sources
# from, not what is built. Nor do the index lines git writes per file.
patch_body() {
  awk '/^diff --git /{skip = ($3 ~ /^a\/builder\/images\//)} !skip && !/^index /' "$here/leyla-static.patch"
}

# build.sh's quilt list and the functions that read it.
eval "$(grep '^LEYLA_QUILT=' "$here/build.sh"; sed -n '/^thumb_patch() {/,/^}/p; /^leyla_quilt_inputs() {/,/^}/p' "$here/build.sh")"

# The tag of everything every target is built from: the Linux archives'.
base_tag() {
  local hash
  hash="$({ grep -E '^(JELLYFIN_(TAG|COMMIT)|LEYLA_QUILT)=' "$here/build.sh"; patch_body; leyla_quilt_inputs; echo "${TARGETS[*]}"; } | sha256sum | cut -c1-12)"
  echo "$(sed -n 's/^JELLYFIN_TAG=v//p' "$here/build.sh")-static-$hash"
}

# The image's tag: the base, and what only the Windows builds add
# (leyla-vpp-amf-hdr.patch, build-static.sh).
tag() {
  local hash
  hash="$({ base_tag; cat "$here/leyla-vpp-amf-hdr.patch"; } | sha256sum | cut -c1-12)"
  echo "$(sed -n 's/^JELLYFIN_TAG=v//p' "$here/build.sh")-static-$hash"
}

# The server's tag, the helper targets and what build-static.sh changes
# for a helper build.
helper_tag() {
  local hash
  hash="$({ tag; echo "${HELPER_TARGETS[*]}"; sed -n '/^if \[ "\$helper" = 1 \]; then/,/^fi/p' "$here/build-static.sh"; } | sha256sum | cut -c1-12)"
  echo "$(sed -n 's/^JELLYFIN_TAG=v//p' "$here/build.sh")-helper-$hash"
}

t="$(tag)"
image="$REGISTRY/tropicalthink/leyla-ffmpeg-static:$t"
source_image="$REGISTRY/tropicalthink/leyla-ffmpeg-static-source:$t"
ht="$(helper_tag)"
helper_image="$REGISTRY/tropicalthink/leyla-ffmpeg-helper:$ht"
helper_source_image="$REGISTRY/tropicalthink/leyla-ffmpeg-helper-source:$ht"

case "${1:-}" in
  tag) echo "$t" ;;
  base-tag) base_tag ;;
  helper-tag) echo "$ht" ;;
  images)
    out="$(cd "${2:?the out dir of build-static.sh}" && pwd)"
    work="$(mktemp -d -p "$out/..")"
    trap 'rm -rf "$work"' EXIT
    mkdir "$work/bin" "$work/source"
    for target in "${TARGETS[@]}"; do
      ext=tar.xz
      [ "$target" != win64 ] || ext=zip
      cp "$out/ffmpeg-$target.$ext" "$work/bin/"
      cp "$out/source-$target.tar.gz" "$work/source/"
    done
    cp "$here/Dockerfile.dist" "$work/bin/Dockerfile"
    cp "$here/Dockerfile.dist" "$work/source/Dockerfile"
    docker build -q -t "$image" "$work/bin"
    docker build -q -t "$source_image" "$work/source"
    echo "built $image and $source_image"
    ;;
  windows-images)
    # A change only the Windows builds carry: the base tag's images with
    # build-static.sh win64's zip and source over them. The Linux archives
    # are built from the same inputs either way, so they are not rebuilt.
    out="$(cd "${2:?the out dir of build-static.sh win64}" && pwd)"
    bt="$(base_tag)"
    work="$(mktemp -d -p "$out/..")"
    trap 'rm -rf "$work"' EXIT
    mkdir "$work/bin" "$work/source"
    cp "$out/ffmpeg-win64.zip" "$work/bin/"
    cp "$out/source-win64.tar.gz" "$work/source/"
    printf 'FROM %s\nCOPY ffmpeg-win64.zip /\n' \
      "$REGISTRY/tropicalthink/leyla-ffmpeg-static:$bt" > "$work/bin/Dockerfile"
    printf 'FROM %s\nCOPY source-win64.tar.gz /\n' \
      "$REGISTRY/tropicalthink/leyla-ffmpeg-static-source:$bt" > "$work/source/Dockerfile"
    docker build -q -t "$image" "$work/bin"
    docker build -q -t "$source_image" "$work/source"
    echo "built $image and $source_image on $bt"
    ;;
  helper-images)
    out="$(cd "${2:?the out dir of build-static.sh}" && pwd)"
    work="$(mktemp -d -p "$out/..")"
    trap 'rm -rf "$work"' EXIT
    mkdir "$work/bin" "$work/source"
    for target in "${HELPER_TARGETS[@]}"; do
      cp "$out/ffmpeg-$target.zip" "$work/bin/"
      cp "$out/source-$target.tar.gz" "$work/source/"
    done
    cp "$here/Dockerfile.dist" "$work/bin/Dockerfile"
    cp "$here/Dockerfile.dist" "$work/source/Dockerfile"
    docker build -q -t "$helper_image" "$work/bin"
    docker build -q -t "$helper_source_image" "$work/source"
    echo "built $helper_image and $helper_source_image"
    ;;
  ensure)
    for pair in "$image $source_image" "$helper_image $helper_source_image"; do
      read -r bin source <<<"$pair"
      if docker manifest inspect --insecure "$bin" >/dev/null 2>&1 &&
         docker manifest inspect --insecure "$source" >/dev/null 2>&1; then
        echo "$bin is in the registry"; continue
      fi
      docker image inspect "$bin" "$source" >/dev/null 2>&1 || {
        echo "$bin is neither in the registry nor on this daemon: build it (README.md, pass 2)" >&2
        exit 1
      }
      docker push "$bin"
      docker push "$source"
      echo "pushed $bin"
    done
    ;;
  *) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
