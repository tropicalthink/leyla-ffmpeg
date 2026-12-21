<p align="center"><a href="https://leyla.media"><img src="images/banner.png" alt="Leyla. Meanwhile, up in the booth. leyla-ffmpeg, the ffmpeg inside Leyla." width="860"></a></p>

# leyla-ffmpeg

The FFmpeg build that ships with [Leyla](https://leyla.media):
[jellyfin-ffmpeg](https://github.com/jellyfin/jellyfin-ffmpeg) v8.1.3-2, FFmpeg
8.1.4 fixes, and the patches in this repository. Source only, no binaries.

## Patches

| Patch | Quilt | Adds or changes |
|---|---|---|
| `leyla-upstream-8.1.4.patch` | 8999 | 998 of the 1040 commits in `n8.1.3..n8.1.4`. The other 42 conflict with Jellyfin's series and are listed in the patch header. |
| `leyla-thumb/` | 9000 | `ffprobe -leyla_thumb` |
| `leyla-hls-grid-lead.patch` | 9001 | `-hls_grid_lead` |
| `leyla-restart-decode.patch` | 9002 | `-seek_at_pts`, `-skip_nonref_before` |
| `leyla-vpp-amf-hdr.patch` | 9003 | `vpp_amf` HDR to SDR. Windows only. |
| `leyla-tonemapx-hlg.patch` | 9004 | `tonemapx` linearizes HLG per BT.2100. |
| `leyla-tonemap-peak.patch` | 9005 | `tonemapx` and `tonemap_cuda` read MaxCLL, then the mastering peak, then assume 1000 nits. `tonemap_cuda` gets the HLG fix. |
| `leyla-tonemap-scene.patch` | 9006 | `anchor`, `dynamic`, runtime `peak`, and the `hdrmeasure` filter |
| `leyla-tonemapx-avx.patch` | 9007 | `tonemapx` AVX2 kernel: 11 to 16% less CPU (Zen 2), bit-identical output |

Jellyfin's own patches are all kept.

## Tone mapping

Full-range 8-bit Y' of flat patches, `bt2390`. SDR reference white is 212.

| Input | Filter | jellyfin-ffmpeg 8.1.3 | leyla-ffmpeg |
|---|---|---|---|
| HLG 75% | `tonemapx` | 161 | 212 |
| PQ 203 nits, no metadata | `tonemapx` | 212 | 212 |
| PQ 203 nits, no metadata | `tonemap_cuda` | 163 | 212 |

With a 4000-nit peak, 203, 1000, 2000 and 4000 nits map to 212, 245, 250 and
253.

### Options

These apply to `tonemapx` and `tonemap_cuda`.

| Option | Default | Description |
|---|---|---|
| `peak` | `0` | Signal peak, in units of 10 nits. `0` reads it from the metadata. Can be changed at run time with `sendcmd`. |
| `anchor` | `203` | `bt2390` only. The level, in nits, held where a 1000-nit grade puts it. Only light above it rolls off to the peak. `0` restores the stock curve. |
| `dynamic` | `1` | Takes the peak from each frame's Dolby Vision L1 or HDR10+ metadata. |

```sh
ffmpeg -i in.mkv -vf "tonemapx=tonemap=bt2390:t=bt709:m=bt709:p=bt709:r=tv:format=yuv420p" out.mp4
```

### hdrmeasure

Measures each PQ frame and writes frame metadata, for use with
`metadata=print`. `percentile` (default `99.99`) sets the share of pixels at or
under the reported peak.

| Key | Value |
|---|---|
| `lavfi.hdrmeasure.peak` | Peak at `percentile`, in nits |
| `lavfi.hdrmeasure.max` | Brightest pixel, in nits |
| `lavfi.hdrmeasure.avg` | Mean PQ level, in nits |
| `lavfi.hdrmeasure.cut` | Histogram change from the previous frame, 0 to 1 |

## Command-line options

| Option | Scope | Description |
|---|---|---|
| `-seek_at_pts` | Input | `-ss` lands on the keyframe at or before the given time, with no allowance for decode delay. |
| `-skip_nonref_before <time>` | Input | Skips decoding non-reference frames before `<time>`. |
| `-hls_grid_lead <seconds>` | `hls` muxer | Sets the origin of the segment grid this long before the first video packet, so a restarted copy cuts where the full run did. |
| `-leyla_thumb [workers] [threads]` | `ffprobe` | Serves keyframes as JPEG over stdin and stdout. The protocol is documented in `leyla-thumb/leyla_thumb.c`. |

## Build configuration

Differences from jellyfin-ffmpeg:

- **Protocols:** `file`, `pipe`, `fd`, `concat`, `data` and `subfile` only. The
  `-helper` targets add `http` and `tcp`.
- **Removed:** `libfdk_aac`, `libxml2` (DASH and IMF demuxers), Vulkan,
  `libplacebo`, OpenCL, `libopenmpt`, and the Theora and WebP encoders.
- **Hardening:** `--toolchain=hardened` on Linux.
- **Hardware:** NVENC, NVDEC and CUDA (driver 550 or later), VA-API, Quick Sync,
  AMF, V4L2 M2M and VideoToolbox. Only NVIDIA is tested on hardware for this
  release.

## Build

Requires Docker, except for macOS, which requires Xcode and Homebrew. A first
build takes one to two hours per architecture.

```sh
# Debian trixie packages, amd64 and arm64
./build.sh images

# Static build: linux64, linuxarm64 or win64
./build-static.sh linux64 out/

# macOS universal, run on a Mac
./build-mac.sh

# Patched source tree only
./tree.sh <new-dir> [deb|static]
```

Set `FFMPEG_BUILD_CPUS` to limit cores. The default is 6.

## Test

```sh
# Check each patch and the build configuration
./check.sh <dir-with-ffmpeg-and-ffprobe> [--no-gpu]

# Fuzz the demuxers with ASan and UBSan. Requires clang.
./fuzz.sh <tree> <out> [seconds-per-demuxer]

# Benchmark against other builds
./scoreboard/run.sh
```

## Benchmarks

CPU seconds, best of 3, 6 CPUs of a Ryzen 7 3700X under load. The
leyla-ffmpeg column is the 8.1.3-1 Debian build, without patches 8999 and 9004
to 9007.

| Workload | leyla-ffmpeg | jellyfin-ffmpeg 8.1.3 | BtbN n8.1.4 | BtbN n9.1 |
|---|---|---|---|---|
| Decode HEVC 10-bit 1080p | 12.0 | 12.0 | 11.9 | 11.0 |
| Decode AV1 1080p | 2.9 | 2.8 | 2.7 | 2.7 |
| x264 veryfast 1080p | 37.4 | 34.8 | 34.0 | 35.6 |
| x265 fast 1080p | 37.6 | 39.0 | 38.6 | 38.5 |
| SVT-AV1 preset 10 1080p | 33.9 | 33.2 | 32.7 | 32.4 |
| `tonemapx` 4K HDR10 to 1080p SDR | 7.0 | 7.2 | n/a | n/a |
| Static `ffmpeg` size, MB | 80 | 110 | 176 | 179 |

## Versions

Tags have the form `v<jellyfin-version>-leyla.<hash>`. The hash covers the pins
and patches, and matches the end of `./build.sh tag`.

`pins.py check` reports outdated or vulnerable dependencies. `pins-held.txt`
lists the exceptions and why. `pins.py sbom` writes a CycloneDX SBOM.

## License

GPL-3.0-or-later. See `LICENSE`.
