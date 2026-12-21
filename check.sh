#!/usr/bin/env bash
# Checks a built ffmpeg for what Leyla's patches and recipe promise. Every
# patch in README.md has a line here; run it on each build before it ships.
#
#   deploy/ffmpeg/check.sh <dir with ffmpeg and ffprobe> [--no-gpu]
#
# Prints one line per check and exits 1 if any failed. The CUDA checks run
# only where a CUDA device answers (skipped, not failed, elsewhere).
set -uo pipefail
dir="${1:?a directory holding ffmpeg and ffprobe}"
gpu=1; [ "${2:-}" = --no-gpu ] && gpu=0
FF="$(find "$dir" -maxdepth 4 -type f -name ffmpeg | head -1)"
FP="$(find "$dir" -maxdepth 4 -type f -name ffprobe | head -1)"
[ -x "$FF" ] && [ -x "$FP" ] || { echo "no ffmpeg/ffprobe under $dir" >&2; exit 2; }
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
fails=0
ok() { printf 'ok    %s\n' "$1"; }
no() { printf 'FAIL  %s%s\n' "$1" "${2:+: $2}"; fails=$((fails + 1)); }
skip() { printf 'skip  %s%s\n' "$1" "${2:+: $2}"; }
in_range() { awk -v v="$1" -v lo="$2" -v hi="$3" 'BEGIN { exit !(v != "" && v >= lo && v <= hi) }'; }

echo "# $("$FF" -hide_banner -version | head -1)"

ENC="$("$FF" -hide_banner -encoders 2>/dev/null)"
FLT="$("$FF" -hide_banner -filters 2>/dev/null)"
MUX="$("$FF" -hide_banner -muxers 2>/dev/null)"

# Safety: no network, no non-redistributable code.
net="$("$FF" -hide_banner -protocols 2>/dev/null | grep -E '^\s+(http|https|tcp|udp|tls|rtmp|rtp|srt|ftp)$' | tr -d ' ' | tr '\n' ' ')"
[ -z "$net" ] && ok "no network protocols" || no "no network protocols" "$net"
grep -q fdk <<<"$ENC" && no "no libfdk_aac" || ok "no libfdk_aac"
"$FF" -hide_banner -buildconf 2>/dev/null | grep -q -- '--enable-nonfree' && no "not nonfree" || ok "not nonfree"

# Attack surface: no XML demuxers (libxml2 is off), no X11 code, no gz* file API.
DMX="$("$FF" -hide_banner -demuxers 2>/dev/null)"
grep -qE ' (dash|imf) ' <<<"$DMX" && no "no DASH or IMF demuxer (libxml2 off)" || ok "no DASH or IMF demuxer (libxml2 off)"
libs="$(dirname "$FF")/../lib"; [ -d "$libs" ] || libs=""
x11="$(cat "$FF" $( [ -n "$libs" ] && find "$libs" -name 'lib*.so*' -type f) 2>/dev/null | grep -a -c -E 'XOpenDisplay|xcb_connect|gzwrite' || true)"
[ "$x11" = 0 ] && ok "no X11 code, no zlib gz* file API" || no "no X11 code, no zlib gz* file API" "$x11 references"

# What Leyla's server asks of it.
missing=""
for e in libx264 libx265 libvpx-vp9 libsvtav1 aac ac3 eac3 flac libmp3lame libopus h264_nvenc hevc_nvenc; do
  grep -q " $e " <<<"$ENC" || missing="$missing $e"; done
for f in tonemapx zscale tonemap scale ebur128 subtitles bwdif fieldmatch decimate; do
  grep -q " $f " <<<"$FLT" || missing="$missing $f"; done
grep -q ' chromaprint ' <<<"$MUX" || missing="$missing chromaprint"
[ -z "$missing" ] && ok "encoders, filters and muxers Leyla uses" || no "encoders, filters and muxers Leyla uses" "missing$missing"

# 9000: ffprobe -leyla_thumb.
timeout 10 "$FP" -leyla_thumb </dev/null >/dev/null 2>&1 && ok "9000 ffprobe -leyla_thumb" || no "9000 ffprobe -leyla_thumb"
# 9001: -hls_grid_lead.
grep -q hls_grid_lead <<<"$("$FF" -hide_banner -h muxer=hls 2>/dev/null)" && ok "9001 hls_grid_lead" || no "9001 hls_grid_lead"
# 9002: -seek_at_pts and -skip_nonref_before.
"$FF" -hide_banner -seek_at_pts -skip_nonref_before 0 -version >/dev/null 2>&1 && ok "9002 seek_at_pts, skip_nonref_before" || no "9002 seek_at_pts, skip_nonref_before"

# Tone mapping: a flat 10-bit limited patch, Leyla's tonemapx line, mean 8-bit Y'.
patch_src() { echo "color=c=black:s=64x64:r=1:d=1,format=yuv420p10le,geq=lum=$1:cb=512:cr=512,setparams=color_primaries=bt2020:color_trc=$2:colorspace=bt2020nc:range=tv"; }
luma() { "$FF" -hide_banner -v error "${@:3}" -f lavfi -i "$1" -vf "$2" -frames:v 1 -f rawvideo -pix_fmt gray - 2>/dev/null \
  | od -An -tu1 -w1 -v | awk '{s+=$1;n++} END {if (n) printf "%.1f", s/n}'; }
TX="tonemapx=tonemap=bt2390:t=bt709:m=bt709:p=bt709:r=tv:format=yuv420p"
# BT.2408 reference white: HLG 75 % (code 721) and 203-nit PQ (code 572) are the same light; full-range 212 is limited 200.
h=$(luma "$(patch_src 721 arib-std-b67)" "$TX")
in_range "$h" 205 219 && ok "9004 tonemapx HLG reference white at $h (212)" || no "9004 tonemapx HLG reference white" "$h, want 205-219 (jellyfin's is 161)"
p=$(luma "$(patch_src 572 smpte2084)" "$TX")
in_range "$p" 205 219 && ok "9005 tonemapx 203-nit PQ without metadata at $p (212)" || no "9005 tonemapx 203-nit PQ" "$p, want 205-219"
# 9005: the film's own peak is read (MaxCLL 4000 -> 19.70 in 203-nit units, not 1000 nits' 4.93).
"$FF" -hide_banner -v error -y -f lavfi -i "color=c=gray:s=128x128:r=24:d=0.2,format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv" \
  -c:v libx265 -x265-params "log-level=error:hdr10=1:max-cll=4000,400:master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(40000000,50)" "$work/pq4000.mkv" 2>/dev/null
pk=$("$FF" -hide_banner -v debug -i "$work/pq4000.mkv" -vf "$TX" -frames:v 1 -f null - 2>&1 | sed -n 's/.*Computed signal peak: \([0-9.]*\).*/\1/p' | head -1)
in_range "$pk" 19.6 19.8 && ok "9005 tonemapx reads MaxCLL (peak $pk)" || no "9005 tonemapx reads MaxCLL" "peak ${pk:-none}, want 19.70 (4000 nits)"

# 9006: reference white held whatever the peak, highlights rising to it, the
# peak settable while running (sendcmd), and hdrmeasure. PQ codes: 203 nits
# 573, 1000 nits 723, 2000 789, 4000 855.
TX4="$TX:peak=400"
w=$(luma "$(patch_src 573 smpte2084)" "$TX4")
in_range "$w" 205 219 && ok "9006 tonemapx 203 nits under a 4000-nit peak at $w (212)" || no "9006 tonemapx reference white held" "$w, want 205-219 (unanchored 183)"
a=$(luma "$(patch_src 723 smpte2084)" "$TX4"); b=$(luma "$(patch_src 789 smpte2084)" "$TX4"); c=$(luma "$(patch_src 855 smpte2084)" "$TX4")
awk -v a="$a" -v b="$b" -v c="$c" 'BEGIN { exit !(a < b && b < c && c >= 248) }' \
  && ok "9006 highlights rise to a 4000-nit peak (1000, 2000, 4000 nits at $a $b $c)" || no "9006 highlights rise to the peak" "1000, 2000, 4000 nits at $a $b $c"
printf '0.0 tonemapx peak 100;\n0.5 tonemapx peak 400;\n' > "$work/peaks.cmd"
two="$("$FF" -hide_banner -v error -f lavfi -i "color=c=black:s=64x64:r=2:d=1,format=yuv420p10le,geq=lum=789:cb=512:cr=512,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc:range=tv" \
  -vf "sendcmd=f=$work/peaks.cmd,$TX" -frames:v 2 -f rawvideo -pix_fmt gray - 2>/dev/null | od -An -tu1 -w1 -v \
  | awk '{s[int((NR-1)/4096)]+=$1} END {printf "%.1f %.1f", s[0]/4096, s[1]/4096}')"
set -- $two
awk -v x="${1:-0}" -v y="${2:-0}" 'BEGIN { exit !(x - y >= 2) }' \
  && ok "9006 tonemapx peak sent while running (2000 nits at $1, then $2)" || no "9006 tonemapx peak sent while running" "2000 nits at ${1:-none}, then ${2:-none}"
m=$("$FF" -hide_banner -v error -f lavfi -i "$(patch_src 723 smpte2084)" -vf "hdrmeasure,metadata=print:file=-" -frames:v 1 -f null - 2>/dev/null \
  | sed -n 's/^lavfi.hdrmeasure.peak=//p' | head -1)
in_range "$m" 950 1050 && ok "9006 hdrmeasure reads a 1000-nit patch as $m nits" || no "9006 hdrmeasure" "${m:-nothing}, want 1000"

# The same on the GPU, where there is one.
CX="format=p010le,hwupload_cuda,tonemap_cuda=tonemap=bt2390:t=bt709:m=bt709:p=bt709:r=tv:format=nv12,hwdownload,format=nv12"
if [ "$gpu" = 1 ] && "$FF" -hide_banner -v error -init_hw_device cuda=cu -f lavfi -i nullsrc=s=16x16:d=0.04 -f null - >/dev/null 2>&1; then
  for c in "HLG 721 arib-std-b67 $h" "PQ 572 smpte2084 $p"; do
    set -- $c
    g=$(luma "$(patch_src $2 $3)" "$CX" -init_hw_device cuda=cu -filter_hw_device cu)
    in_range "$g" "$(awk -v x="$4" 'BEGIN{print x-2}')" "$(awk -v x="$4" 'BEGIN{print x+2}')" \
      && ok "9005 tonemap_cuda $1 reference white at $g (tonemapx $4)" || no "9005 tonemap_cuda $1 reference white" "$g against tonemapx $4"
  done
  g=$(luma "$(patch_src 573 smpte2084)" "${CX/format=nv12,hw/format=nv12:peak=400,hw}" -init_hw_device cuda=cu -filter_hw_device cu)
  in_range "$g" "$(awk -v x="$w" 'BEGIN{print x-2}')" "$(awk -v x="$w" 'BEGIN{print x+2}')" \
    && ok "9006 tonemap_cuda 203 nits under a 4000-nit peak at $g (tonemapx $w)" || no "9006 tonemap_cuda reference white held" "$g against tonemapx $w"
else
  skip "9005 tonemap_cuda" "no CUDA device"
fi

[ "$fails" = 0 ] && echo "all checks passed" || echo "$fails checks failed"
[ "$fails" = 0 ]
