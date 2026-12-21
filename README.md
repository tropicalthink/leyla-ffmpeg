<p align="center"><a href="https://leyla.media"><img src="images/banner.png" alt="A film projector throwing its beam. Meanwhile, up in the booth: leyla-ffmpeg, the ffmpeg inside Leyla." width="860"></a></p>

# leyla-ffmpeg

[Leyla](https://leyla.media) is your cinema at home: a media server for the
films and shows you own. This is its projection booth. When a screen can't
show a film as it is, this ffmpeg turns it into something the screen can, and
the picture should still look the way it was meant to.

It is [jellyfin-ffmpeg](https://github.com/jellyfin/jellyfin-ffmpeg)
v8.1.3-2 underneath, with FFmpeg 8.1.4's fixes and Leyla's own patches on top.
Much of what is good here is Jellyfin's and FFmpeg's work, and all of
Jellyfin's patches are kept. Everything is here to read, build and reuse.

## The right light

Most of our work went into one thing: HDR films on screens that aren't HDR.
We measured where white lands after the conversion, and it was landing in the
wrong place.

<p align="center"><img src="images/white.png" alt="The same film on two screens. Before: white at 161, about a quarter too dark. Now: white at 212, where it belongs." width="860"></p>

<p align="center"><sub>HLG reference white, on a scale of 255. The film is drawn; the difference in brightness is the measured one.</sub></p>

- **HLG video was too dark.** Many broadcasts and phone videos use HLG. White
  came out at 161 and now comes out at 212, the same as in an HDR10 film.
- **Bright films lost their highlights.** In a film graded to 4,000 nits,
  everything above 1,000 was cut off. The film's own peak is now read, and
  highlights keep rising all the way up to it.
- **The graphics card and the processor disagreed.** On a file that doesn't
  state its brightness, an NVIDIA card put white at 163 where the processor
  put it at 212. On a GTX 1060 they now agree to within one step.

The "before" is jellyfin-ffmpeg 8.1.3, measured on flat test patches.

## Small, and shut in

A media server opens files that came from anywhere, so this build can do less
on purpose.

- **No network.** It reads files and pipes and nothing else, so a crafted file
  can't make it fetch anything. Only the separate `-helper` builds, for Leyla's
  desktop app, can read over HTTP.
- **One file.** The static Linux `ffmpeg` is about 80 MB. Jellyfin's is 110 MB and
  BtbN's is 176 MB.
- **Hardened.** Built with `--toolchain=hardened`, and `fuzz.sh` throws broken
  files at the 17 formats a film library is made of.
- **Watched.** `pins.py check` looks for new releases and known vulnerabilities
  in every library it bundles. Anything held back is in `pins-held.txt` with
  the reason.
- **Free software.** GPL-3.0-or-later, with nothing non-free in it.

## As fast as the others

The speed comes from the same upstream code, so no build wins everywhere: ours
is within about 10 % of the others on every line. CPU seconds, best of three on 6 cores of a busy
machine, lower is better:

| | Leyla | jellyfin-ffmpeg 8.1.3 | BtbN n8.1.4 | BtbN n9.1 |
|---|---|---|---|---|
| Decode HEVC 10-bit, 1080p | 12.0 | 12.0 | 11.9 | 11.0 |
| Decode AV1, 1080p | 2.9 | 2.8 | 2.7 | 2.7 |
| Encode x264 veryfast, 1080p | 37.4 | 34.8 | 34.0 | 35.6 |
| Encode x265 fast, 1080p | 37.6 | 39.0 | 38.6 | 38.5 |
| Encode SVT-AV1 preset 10, 1080p | 33.9 | 33.2 | 32.7 | 32.4 |
| 4K HDR10 to 1080p SDR, `tonemapx` | 7.0 | 7.2 | no `tonemapx` | no `tonemapx` |

The Leyla column is our previous build, 8.1.3-1. A later run of 8.1.3-2 beside
it came out about the same. Since then `tonemapx` has been made 11 to 16 %
cheaper on a Ryzen 7 3700X, with output identical to the bit.
`scoreboard/run.sh` runs the whole table on your own machine.

## Is it for you?

**Take it** if you build a media server or a tool that converts films, and you
want HDR to look right on ordinary screens. The tone-mapping patches also stand
alone, for a jellyfin-ffmpeg build of your own.

**Take [jellyfin-ffmpeg](https://github.com/jellyfin/jellyfin-ffmpeg) or
[BtbN's builds](https://github.com/BtbN/FFmpeg-Builds) instead** if you need
to read from a URL, or need DASH input, Vulkan, libplacebo, OpenCL, or a build
to download.

There are no binaries here. The built one comes inside
[Leyla](https://leyla.media/download).

## Build it

You need Docker, and one to two hours per architecture.

```sh
./build.sh images                 # Debian packages, amd64 and arm64
./build-static.sh linux64 out/    # one static build: linux64, linuxarm64 or win64
./check.sh <dir>                  # test what you built, patch by patch
./tree.sh <dir>                   # only the patched source, to read or change
```

`build-mac.sh` makes the macOS build on a Mac, and `FFMPEG_BUILD_CPUS` limits
how many cores the Debian build takes. Each tag here is one build,
`v8.1.3-2-leyla.<hash>`, where the hash is the end of what `./build.sh tag`
prints.

## Runs on

Linux on x86-64 and 64-bit ARM (a Raspberry Pi 4 or 5 included), Windows and
macOS. NVIDIA, Intel, AMD, Raspberry Pi and Apple video hardware is built in.
Only NVIDIA has been measured on a real card for this release, with driver 550
or newer.

## Every patch

<details>
<summary>What each one changes, and why</summary>

| Patch | What it does |
|---|---|
| `leyla-upstream-8.1.4.patch` | FFmpeg 8.1.4's fixes on Jellyfin's 8.1.3 tree: the 998 of its 1040 commits that apply. The 42 left out touch files Jellyfin rewrites and are named in the patch. `upstream-backports.sh` remakes it for the next release. |
| `leyla-tonemapx-hlg.patch` | `tonemapx` read HLG as if made for a 291-nit display, then compressed it as from 1000 nits. It now follows BT.2100: 75 % HLG at 212, was 161. |
| `leyla-tonemap-peak.patch` | `tonemapx` never read MaxCLL, because its peak was already set to 1000 nits. `tonemap_cuda` took PQ with no metadata as 10000 nits and had the HLG fault too. Both now read the stated peak, and agree. |
| `leyla-tonemap-scene.patch` | Holds reference white at 212 whatever the film's peak (`anchor`, 203 nits by default), with a shoulder above it that reaches SDR white at the peak. `peak` can change while running, `dynamic` reads Dolby Vision L1 and HDR10+ frame by frame, and the new `hdrmeasure` filter measures each frame's light. |
| `leyla-tonemapx-avx.patch` | The AVX2 kernel makes its constants once per frame instead of for every eight pixels. Same output, less work. |
| `leyla-vpp-amf-hdr.patch` | HDR to SDR on AMD cards under Windows, through `vpp_amf`. |
| `leyla-hls-grid-lead.patch` | `-hls_grid_lead`: an HLS copy restarted anywhere cuts where the full run would have. |
| `leyla-restart-decode.patch` | `-seek_at_pts` and `-skip_nonref_before`: a conversion restarted mid-film decodes less before its first picture. |
| `leyla-thumb/` | `ffprobe -leyla_thumb`: a small helper that stays open and answers with one keyframe as a JPEG, for the pictures over a scrub bar. |
| `leyla.patch`, `leyla-static.patch` | The build recipes: no `libfdk_aac`, network, Vulkan, libplacebo or OpenCL, and current libraries. |

</details>

The tone-mapping faults are in the upstream projects, and these patches are
written so they can be offered there.

## Licence

GPL-3.0-or-later (`LICENSE`); FFmpeg's own licence texts apply to FFmpeg's
code. Leyla's server is a separate program that runs this ffmpeg as a child
process and talks to it over pipes.

<p align="center"><a href="https://leyla.media">Leyla</a>. A thousand nights, and one more.</p>
