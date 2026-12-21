# leyla-ffmpeg

FFmpeg 8.1 for media servers: the build that ships with
[Leyla](https://leyla.media), a self-hosted media server, published as its
corresponding source and usable on its own. It is
[jellyfin-ffmpeg](https://github.com/jellyfin/jellyfin-ffmpeg) v8.1.3-2 (pinned
by tag and commit in `build.sh`), plus FFmpeg 8.1.4's fixes, plus the patches
in this repository. Jellyfin's own patches are all kept: the `tonemapx`
filter, the hardware filters and the bundled VAAPI and Quick Sync drivers.

## Why use it

- **Tone mapping that is right.** HDR to SDR with `tonemapx` (CPU) and
  `tonemap_cuda` (NVIDIA) lands reference white where BT.2408 puts it, for
  PQ and HLG alike, reads the film's own peak (MaxCLL, else the mastering
  display), and gives the same picture on the CPU and the GPU. Upstream
  jellyfin-ffmpeg 8.1.3 puts HLG reference white about a quarter too dark,
  clips every film graded above 1000 nits, and its CUDA filter maps a
  203-nit patch 49 code values darker than its CPU filter (numbers below).
- **The same speed.** Decode, encode and filter CPU time within a few per
  cent of jellyfin-ffmpeg and BtbN's FFmpeg-Builds on the same box (the
  scoreboard below); speed comes from the same upstream code.
- **Smaller and closed.** The static binary is 80 MB (jellyfin's 110 MB,
  BtbN's 176 MB). No network code at all: `file`, `pipe`, `fd`, `concat`,
  `data` and `subfile` are the only protocols, so a crafted file cannot
  make it fetch anything. No XML demuxers (DASH, IMF). Built with
  `--toolchain=hardened` (stack protector, `_FORTIFY_SOURCE`, PIE, full RELRO).
- **Redistributable.** GPL-3.0-or-later with nothing non-free: no
  `libfdk_aac`.
- **Kept current.** FFmpeg's point-release fixes are carried on top of
  jellyfin's tree (998 of 8.1.4's 1040 commits), every library is at its
  newest release or has a written reason not to be (`pins-held.txt`), and a
  weekly job checks for new releases and OSV.dev vulnerabilities at every
  pinned commit (`pins.py check`). `pins.py sbom` writes a CycloneDX SBOM.
- **Tested the way it is used.** `check.sh` tests a built binary for each
  patch by its effect; `fuzz.sh` fuzzes the demuxers a media library feeds
  it (17 formats, AddressSanitizer and UndefinedBehaviorSanitizer).

## What it is not

No Vulkan, libplacebo or OpenCL (slower than `tonemapx` and `tonemap_cuda`
for this job, measured below), no network protocols (it cannot read a URL),
no DASH or IMF input, no Theora or WebP encoders (the decoders stay), no
libopenmpt. If you need any of those, BtbN's builds or jellyfin-ffmpeg are
the better choice.

## Runs on

- **Linux x86-64**, any CPU since the first x86-64 (baseline instruction set;
  FFmpeg, x264, x265, dav1d and SVT-AV1 pick SSE, AVX2 or AVX-512 at run
  time), as one static binary linked only against glibc, or as Debian trixie
  packages.
- **Linux aarch64** (ARMv8-A baseline): Raspberry Pi 4 and 5 on a 64-bit OS,
  ARM servers and NAS boxes.
- **Windows x86-64** and **macOS** (universal, built by hand) from the same
  pins and patches.
- **Hardware**: NVENC, NVDEC and CUDA filters (NVIDIA driver 550 or newer);
  VA-API (Intel and AMD); Quick Sync through oneVPL; AMF (AMD on Windows);
  V4L2 M2M (Raspberry Pi and other ARM boards); VideoToolbox (macOS). Only
  NVIDIA has been measured on real hardware for this release; the others are
  built and listed by `ffmpeg -hwaccels`, not yet run on a device.

## What differs from jellyfin-ffmpeg

| Change | Why |
|---|---|
| FFmpeg 8.1.4's fixes (`leyla-upstream-8.1.4.patch`, quilt 8999) | jellyfin-ffmpeg v8.1.3-2 is FFmpeg 8.1.3, and its patches do not apply on 8.1.4 (12 conflict). So the other way round: jellyfin's series first, then the 998 of 8.1.4's 1040 commits that apply on top, nearly all bounds and overflow checks in decoders, demuxers and filters. The 42 left out touch files jellyfin rewrites and are named in the patch header; `upstream-backports.sh` remakes it for the next point release. |
| `tonemapx` maps HLG as BT.2100 states (`leyla-tonemapx-hlg.patch`, quilt 9004) | Upstream linearises HLG for a 291-nit display (BT.2446 Method B) and then compresses it as from 1000 nits: HLG reference white (75 %) at SDR luma 161 of 255 full range, where the same light coded as PQ lands at 212. Now 212. |
| Tone mappers read the film's peak and agree (`leyla-tonemap-peak.patch`, quilt 9005) | `tonemapx` set a 1000-nit peak at init and so never read MaxCLL: a 4000-nit film had everything above 1000 nits clipped, and with BT.2390 a 4000-nit highlight came out darker (223) than a 1000-nit one (255). `tonemap_cuda` took PQ without metadata as 10000 nits (203 nits at 163 where `tonemapx` gives 212) and had the HLG fault above. After: both read MaxCLL (a 4000-nit file's peak 19.70 in reference-white units, was 4.93), and on a GTX 1060 they agree within one code value on every patch. |
| Tone mapping by scene, reference white held (`leyla-tonemap-scene.patch`, quilt 9006) | Stating the real peak keeps highlights rising but darkened everything else: under a 4000-nit peak BT.2390 put a 203-nit patch at 183 instead of 212. Now `bt2390` holds reference white (`anchor=203`, 0 for the old curve): below it the curve is BT.2390's for a 1000-nit grade whatever the peak; above it a concave shoulder reaches SDR white exactly at the peak (4000-nit peak: 1000, 2000, 4000 nits at 245, 250, 253; 203 nits at 212). `peak` can change while running (`sendcmd`, scene by scene), `dynamic` reads Dolby Vision L1 and HDR10+ per frame, and the new `hdrmeasure` filter measures each frame's peak, maximum, mean and a cut score as the tone mappers see them. |
| `tonemapx`'s AVX2 kernel does less work (`leyla-tonemapx-avx.patch`, quilt 9007) | It remade its constants for every eight pixels and took lookup indices out of their vectors one lane at a time. Now once per frame, and through memory: 11 to 16 % less CPU on a Ryzen 7 3700X, output bit for bit the same. |
| `ffprobe -leyla_thumb` (`leyla-thumb/`, quilt 9000) | A long-lived scrub-preview helper: decodes one keyframe and answers with a JPEG over stdin and stdout. A mode of `ffprobe`, so a static build links every codec once. |
| `-hls_grid_lead` (quilt 9001) | Sets the HLS muxer's cut grid back from a pass's first picture, so a copy restarted at any boundary cuts where the full run did. |
| `-seek_at_pts` and `-skip_nonref_before` (quilt 9002) | A conversion restarted mid-file decodes less preroll; pictures from the instant on are identical. |
| `vpp_amf` HDR to SDR (quilt 9003, Windows) | AMD's `vpp_amf` tone-maps on the GPU after a d3d11va decode. |
| No `libfdk_aac`, no network, `--toolchain=hardened`, no libxml2 in FFmpeg, no Vulkan, libplacebo or OpenCL | Above. |
| zvbi 0.2.46 | CVE-2026-110654 (an out-of-bounds write in libzvbi's teletext decoder, through 0.2.45). Debian trixie ships 0.2.44. |
| Newest library releases | libxml2 2.15.4, fribidi 1.0.18, FreeType 2.15.0, HarfBuzz 15.2.0, libunibreak 8.0.1, chromaprint 1.6.2, dav1d 1.5.5, libdrm 2.4.134, AMF 1.5.3, xz 5.8.5, libvpx 1.17.0. nv-codec-headers stays on n12 (n13 needs NVIDIA driver 570). |
| `-Jellyfin-Layla` version suffix | `ffmpeg -version` says which build is running. |

## Scoreboard

`scoreboard/run.sh` runs the same workloads on every build in one container
and writes a table (`scoreboard/scoreboard.py report`). From the run against
the previous release (8.1.3-1; 6 cores, a busy host, best of 3), CPU
seconds:

| workload | Leyla | jellyfin-ffmpeg 8.1.3 | BtbN n8.1.4 | BtbN n9.1 |
|---|---|---|---|---|
| decode HEVC 10-bit 1080p | 12.0 | 12.0 | 11.9 | 11.0 |
| decode AV1 1080p | 2.9 | 2.8 | 2.7 | 2.7 |
| x264 veryfast 1080p | 37.4 | 34.8 | 34.0 | 35.6 |
| x265 fast 1080p | 37.6 | 39.0 | 38.6 | 38.5 |
| SVT-AV1 preset 10 1080p | 33.9 | 33.2 | 32.7 | 32.4 |
| 4K HDR10 to 1080p SDR, tonemapx | 7.0 | 7.2 | (no tonemapx) | (no tonemapx) |
| ffprobe -version, ms (static build) | 4.9 | 5.9 | 15.6 | 15.5 |
| static ffmpeg binary, MB | 80 | 110 | 176 | 179 |

Picture (full-range 8-bit Y' of flat patches, Leyla's `tonemapx` line; 212 is
SDR reference white): HLG 75 % 161 in jellyfin-ffmpeg 8.1.3 and Leyla's
8.1.3-1, 212 in this release; PQ 203 nits 212 in all three; on the GPU
(`tonemap_cuda`, GTX 1060) PQ 203 nits 163 before and 212 now.

For HDR to SDR on an NVIDIA GTX 1060, 5 s of 4K HDR10 HEVC to 1080p:
`tonemapx` 1.53 s (9.5 CPU s), `tonemap_cuda` after NVDEC 1.33 s (0.55 CPU
s), BtbN's `libplacebo` on Vulkan 2.86 s after a software decode and 5.27 s
after NVDEC.

## Downloads

This repository holds the source: the patches, the pins and the scripts that
fetch and build everything else. There are no binaries here; the built ffmpeg
comes inside [Leyla's downloads](https://leyla.media/download). Each tag is
one build, `v8.1.3-2-leyla.<hash>`, where the hash is the end of what
`build.sh tag` prints. Check a binary you built with `./check.sh <dir>`.

## Building

- `build.sh images` builds the Debian packages (amd64 and arm64) and a
  source image; `build.sh tag` prints the tag a build is named by.
- `build-static.sh <linux64|linuxarm64|win64> <out>` runs jellyfin-ffmpeg's
  portable builder with `leyla-static.patch`.
- `build-mac.sh` builds the macOS universal binary on a Mac.
- `tree.sh <dir> [deb|static]` makes the exact source a build compiles,
  every patch applied without fuzz, for reading or patching.
- `guard.sh <command>` runs a build and stops it if the disk runs low.

Builds take one to two hours per architecture and need Docker. Set
`FFMPEG_BUILD_CPUS` to limit the compile.

## Upstream

The tone-mapping faults are jellyfin-ffmpeg's and FFmpeg's; the patches here
are written to be offered upstream. `pins.py` and the weekly upkeep job keep
the pins honest: `pins.py outdated`, `pins.py cve`, `pins.py sbom`.

## Licence

GPL-3.0-or-later (`LICENSE`). FFmpeg's own licence texts apply to FFmpeg's
code. Leyla's server is a separate program that runs this FFmpeg as a child
process and talks to it over pipes.
