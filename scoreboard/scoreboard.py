#!/usr/bin/env python3
"""ffmpeg scoreboard: one set of media-server workloads run on several ffmpeg builds.

    scoreboard.py run --build NAME=DIR [--build NAME=DIR ...] --work DIR --out FILE.json
                      [--repeat 3] [--only REGEX] [--source FILE] [--gpu]
    scoreboard.py report FILE.json [--ref NAME] > scoreboard.md

A build is a directory holding ffmpeg and ffprobe (searched to depth 4), or
NAME=DIR:LIBDIR for a shared build whose libraries are in LIBDIR. Every build
decodes the same inputs, which the first build makes once in --work (from
testsrc2 with film grain, or from --source cut to ten seconds). Each workload
runs --repeat times; the best wall time and the CPU seconds and peak RSS of
that run are kept (os.wait4, so a build's own threads count, nothing else on
the host does). Run it inside run.sh's container for a fixed CPU set.

Categories: speed (decode, encode, filter), cost (startup, size, memory),
correctness (capabilities, patches, network off), picture (tone mapping and
scaling against a known answer). FATE runs on the source tree (fate.sh), not
here.
"""
import argparse, json, os, platform, re, resource, shutil, statistics, subprocess, sys, time
from pathlib import Path

DUR = 10          # seconds of each made input
FPS = 24

def find_bin(d, name):
    d = Path(d)
    for depth in range(5):
        for p in d.glob('/'.join(['*'] * depth + [name])):
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
    raise SystemExit(f'no {name} under {d}')

class Build:
    def __init__(self, spec):
        name, _, rest = spec.partition('=')
        path, _, lib = rest.partition(':')
        self.name, self.dir, self.lib = name, path, lib or None
        self.ffmpeg, self.ffprobe = find_bin(path, 'ffmpeg'), find_bin(path, 'ffprobe')
        self.env = dict(os.environ)
        if self.lib:
            self.env['LD_LIBRARY_PATH'] = self.lib

    def run(self, args, prog='ffmpeg', capture=False, check=True):
        exe = self.ffmpeg if prog == 'ffmpeg' else self.ffprobe
        argv = [exe, '-hide_banner', '-nostdin'] + args if prog == 'ffmpeg' else [exe, '-hide_banner'] + args
        t0 = time.perf_counter()
        p = subprocess.Popen(argv, env=self.env, stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
                             stderr=subprocess.PIPE)
        out, err = p.communicate()
        wall = time.perf_counter() - t0
        return p.returncode, out, err, wall

    def timed(self, args, prog='ffmpeg'):
        """wall s, cpu s, peak RSS MiB of one run (fork/exec + wait4)."""
        exe = self.ffmpeg if prog == 'ffmpeg' else self.ffprobe
        argv = [exe, '-hide_banner'] + (['-nostdin'] if prog == 'ffmpeg' else []) + args
        t0 = time.perf_counter()
        pid = os.posix_spawn(exe, argv, self.env, file_actions=[
            (os.POSIX_SPAWN_OPEN, 1, '/dev/null', os.O_WRONLY, 0),
            (os.POSIX_SPAWN_OPEN, 2, '/tmp/scoreboard-err.txt', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)])
        _, status, ru = os.wait4(pid, 0)
        wall = time.perf_counter() - t0
        if status != 0:
            err = Path('/tmp/scoreboard-err.txt').read_text(errors='replace').strip().splitlines()[-3:]
            return None, ' | '.join(err)
        return {'wall': wall, 'cpu': ru.ru_utime + ru.ru_stime, 'rss_mib': ru.ru_maxrss / 1024}, None

    def text(self, args, prog='ffmpeg'):
        rc, out, err, _ = self.run(args, prog, capture=True, check=False)
        return (out or b'').decode(errors='replace') + (err or b'').decode(errors='replace')

# --- inputs ---------------------------------------------------------------

GRAIN = f'testsrc2=s={{s}}:r={FPS}:d={DUR},noise=alls=14:allf=t+u'

def make_inputs(b, work, source):
    work.mkdir(parents=True, exist_ok=True)
    def mk(name, args):
        p = work / name
        if p.exists() and p.stat().st_size > 0:
            return
        tmp = work / ('tmp-' + name)
        rc, _, err, _ = b.run(['-v', 'error', '-y'] + args + [str(tmp)])
        if rc != 0:
            raise SystemExit(f'making {name} failed: {err.decode(errors="replace")[-400:]}')
        tmp.rename(p)
    if source:
        src = lambda s: ['-ss', '0', '-t', str(DUR), '-i', source, '-map', '0:v:0', '-vf', f'scale={s.replace("x", ":")},fps={FPS}']
    else:
        src = lambda s: ['-f', 'lavfi', '-i', GRAIN.format(s=s)]
    # A lossless 1080p master, the picture checks' reference.
    mk('master_1080p.mkv', src('1920x1080') + ['-pix_fmt', 'yuv420p', '-c:v', 'ffv1'])
    m = ['-i', str(work / 'master_1080p.mkv')]
    mk('h264_1080p.mkv', m + ['-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-g', '96'])
    mk('hevc10_1080p.mkv', m + ['-pix_fmt', 'yuv420p10le', '-c:v', 'libx265', '-preset', 'fast', '-crf', '20',
                               '-x265-params', 'log-level=error:keyint=96'])
    mk('av1_1080p.mkv', m + ['-c:v', 'libsvtav1', '-preset', '8', '-crf', '30', '-g', '96'])
    mk('vp9_1080p.webm', m + ['-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-cpu-used', '8', '-b:v', '6M', '-g', '96'])
    mk('mpeg2_576i.ts', m + ['-vf', 'scale=720:576,interlace', '-c:v', 'mpeg2video', '-b:v', '6M', '-flags', '+ildct+ilme'])
    # 4K HDR10 and 1080p HLG, made from the grain picture with SDR white at 203 nits (BT.2408).
    hdr = 'zscale=t=smpte2084:m=bt2020nc:p=bt2020:npl=203:r=tv,format=yuv420p10le'
    hlg = 'zscale=t=arib-std-b67:m=bt2020nc:p=bt2020:npl=203:r=tv,format=yuv420p10le'
    tag709 = 'setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv'
    mk('hevc10_4k_hdr10.mkv', src('3840x2160') + ['-t', '5', '-vf', f'{tag709},{hdr}', '-c:v', 'libx265', '-preset', 'ultrafast',
        '-x265-params', 'log-level=error:hdr10=1:repeat-headers=1:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc'])
    mk('hdr10_1080p.mkv', m + ['-vf', f'{tag709},{hdr}', '-c:v', 'libx265', '-preset', 'fast', '-crf', '12',
        '-x265-params', 'log-level=error:colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc'])
    mk('hlg_1080p.mkv', m + ['-vf', f'{tag709},{hlg}', '-c:v', 'libx265', '-preset', 'fast', '-crf', '12',
        '-x265-params', 'log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc'])
    # Sound: 5.1 at 48 kHz in the codecs a library holds.
    tone = ['-f', 'lavfi', '-i', f'sine=f=220:d=60:sample_rate=48000,aformat=channel_layouts=5.1']
    mk('eac3_51.mka', tone + ['-c:a', 'eac3', '-b:a', '640k'])
    mk('dts_51.mka', tone + ['-strict', '-2', '-c:a', 'dca', '-b:a', '1509k'])
    mk('truehd_51.mka', tone + ['-strict', '-2', '-c:a', 'truehd'])
    mk('flac_51.mka', tone + ['-c:a', 'flac'])

# --- workloads --------------------------------------------------------------

LEYLA_TONEMAPX = 'tonemapx=tonemap=bt2390:t=bt709:m=bt709:p=bt709:r=tv:format=yuv420p'
ZSCALE_HABLE = ('zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,'
                'tonemap=tonemap=hable:desat=0:peak=5,zscale=t=bt709:m=bt709:r=tv,format=yuv420p')

def workloads(w):
    f = lambda n: str(w / n)
    null = ['-f', 'null', '-']
    W = []
    def add(id, cat, args, frames=None, needs=()):
        W.append({'id': id, 'cat': cat, 'args': args, 'frames': frames, 'needs': needs})
    n10, n5 = DUR * FPS, 5 * FPS
    # decode
    add('dec_h264_1080p', 'decode', ['-i', f('h264_1080p.mkv')] + null, n10)
    add('dec_hevc10_1080p', 'decode', ['-i', f('hevc10_1080p.mkv')] + null, n10)
    add('dec_hevc10_4k', 'decode', ['-i', f('hevc10_4k_hdr10.mkv')] + null, n5)
    add('dec_av1_1080p', 'decode', ['-i', f('av1_1080p.mkv')] + null, n10)
    add('dec_vp9_1080p', 'decode', ['-i', f('vp9_1080p.webm')] + null, n10)
    add('dec_mpeg2_576i', 'decode', ['-i', f('mpeg2_576i.ts')] + null, n10)
    add('dec_eac3_51', 'decode', ['-i', f('eac3_51.mka')] + null)
    add('dec_dts_51', 'decode', ['-i', f('dts_51.mka')] + null)
    add('dec_truehd_51', 'decode', ['-i', f('truehd_51.mka')] + null)
    # encode (from the lossless master, so decode costs nothing)
    m = ['-i', f('master_1080p.mkv')]
    add('enc_x264_veryfast_1080p', 'encode', m + ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23'] + null, n10)
    add('enc_x264_veryfast_720p', 'encode', m + ['-vf', 'scale=-2:720', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23'] + null, n10)
    add('enc_x265_fast_1080p', 'encode', m + ['-t', '4', '-c:v', 'libx265', '-preset', 'fast', '-crf', '24', '-x265-params', 'log-level=error'] + null, 4 * FPS)
    add('enc_svtav1_p10_1080p', 'encode', m + ['-c:v', 'libsvtav1', '-preset', '10', '-crf', '32'] + null, n10)
    add('enc_vp9_rt_1080p', 'encode', m + ['-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-cpu-used', '8', '-b:v', '4M', '-row-mt', '1'] + null, n10)
    add('enc_aac_51_to_stereo', 'encode', ['-i', f('eac3_51.mka'), '-ac', '2', '-c:a', 'aac', '-b:a', '192k'] + null)
    add('enc_aac_51', 'encode', ['-i', f('flac_51.mka'), '-c:a', 'aac', '-b:a', '384k'] + null)
    add('enc_opus_51', 'encode', ['-i', f('flac_51.mka'), '-c:a', 'libopus', '-b:a', '256k', '-mapping_family', '1'] + null)
    add('enc_ac3_51', 'encode', ['-i', f('flac_51.mka'), '-c:a', 'ac3', '-b:a', '640k'] + null)
    # filter (decode of a lossless 1080p or the 4K HEVC is in the number; the same for every build)
    add('flt_scale_4k_1080_swscale', 'filter', ['-i', f('hevc10_4k_hdr10.mkv'), '-vf', 'scale=1920:1080:flags=bicubic,format=yuv420p'] + null, n5)
    add('flt_scale_4k_1080_zscale', 'filter', ['-i', f('hevc10_4k_hdr10.mkv'), '-vf', 'zscale=w=1920:h=1080:f=spline36,format=yuv420p'] + null, n5)
    add('flt_tonemapx_4k_1080', 'filter', ['-i', f('hevc10_4k_hdr10.mkv'), '-vf', f'scale=-2:1080,{LEYLA_TONEMAPX}'] + null, n5, ('tonemapx',))
    add('flt_zscale_hable_4k_1080', 'filter', ['-i', f('hevc10_4k_hdr10.mkv'), '-vf', f'scale=-2:1080,{ZSCALE_HABLE}'] + null, n5)
    add('flt_bwdif_576i', 'filter', ['-i', f('mpeg2_576i.ts'), '-vf', 'bwdif=mode=send_field'] + null, n10)
    add('flt_ebur128', 'filter', ['-i', f('flac_51.mka'), '-af', 'ebur128=peak=true', '-f', 'null', '-'])
    # media-server jobs end to end
    add('job_hevc10_to_h264_720p', 'job', ['-i', f('hevc10_1080p.mkv'), '-vf', 'scale=-2:720,format=yuv420p', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23'] + null, n10)
    add('job_hdr10_4k_to_sdr_1080p', 'job', ['-i', f('hevc10_4k_hdr10.mkv'), '-vf', f'scale=-2:1080,{LEYLA_TONEMAPX}', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23'] + null, n5, ('tonemapx',))
    add('job_hls_fmp4_copy', 'job', ['-i', f('h264_1080p.mkv'), '-c', 'copy', '-f', 'hls', '-hls_segment_type', 'fmp4', '-hls_time', '4',
                                     '-hls_segment_filename', '/tmp/scoreboard-hls-%d.m4s', '/tmp/scoreboard-hls.m3u8'])
    return W

def has(b, kind, name):
    return re.search(rf'^\s*\S+\s+{re.escape(name)}\s', b.caps.get(kind, ''), re.M) is not None

def check_failures(b):
    """The FAIL lines of deploy/ffmpeg/check.sh (mounted at /check.sh, or
    beside this directory) on this build, without the GPU checks."""
    script = next((p for p in (Path('/check.sh'), Path(__file__).resolve().parent.parent / 'check.sh') if p.exists()), None)
    if not script:
        return None
    r = subprocess.run(['bash', str(script), str(Path(b.ffmpeg).parent), '--no-gpu'], env=b.env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    return [l[6:] for l in r.stdout.splitlines() if l.startswith('FAIL')]

def caps(b):
    b.caps = {k: b.text([f'-{k}']) for k in ('encoders', 'decoders', 'filters', 'protocols', 'hwaccels', 'muxers', 'demuxers')}
    c = {}
    c['version'] = b.text(['-version']).splitlines()[0]
    feats = {
        'libx264': ('encoders', 'libx264'), 'libx265': ('encoders', 'libx265'), 'libsvtav1': ('encoders', 'libsvtav1'),
        'libvpx-vp9': ('encoders', 'libvpx-vp9'), 'libdav1d': ('decoders', 'libdav1d'), 'libopus': ('encoders', 'libopus'),
        'libfdk_aac': ('encoders', 'libfdk_aac'), 'tonemapx': ('filters', 'tonemapx'), 'zscale': ('filters', 'zscale'),
        'libplacebo': ('filters', 'libplacebo'), 'libvmaf': ('filters', 'libvmaf'),
        'h264_nvenc': ('encoders', 'h264_nvenc'), 'av1_nvenc': ('encoders', 'av1_nvenc'), 'tonemap_cuda': ('filters', 'tonemap_cuda'),
        'h264_vaapi': ('encoders', 'h264_vaapi'), 'tonemap_vaapi': ('filters', 'tonemap_vaapi'),
        'h264_qsv': ('encoders', 'h264_qsv'), 'h264_amf': ('encoders', 'h264_amf'),
        'h264_v4l2m2m': ('encoders', 'h264_v4l2m2m'), 'h264_rkmpp': ('encoders', 'h264_rkmpp'),
        'h264_vulkan': ('encoders', 'h264_vulkan'), 'h264_videotoolbox': ('encoders', 'h264_videotoolbox'),
        'chromaprint': ('muxers', 'chromaprint'),
    }
    c['features'] = {k: has(b, kind, n) for k, (kind, n) in feats.items()}
    hw = b.caps['hwaccels']
    c['hwaccels'] = [l.strip() for l in hw.splitlines()[1:] if l.strip() and not l.startswith('Hardware')]
    net = [p for p in ('http', 'https', 'tcp', 'udp', 'rtmp', 'srt', 'tls') if re.search(rf'^\s+{p}$', b.caps['protocols'], re.M)]
    c['network_protocols'] = net
    c['counts'] = {k: len(re.findall(r'^ [A-Z.]{6} \S', b.caps[k], re.M)) for k in ('encoders', 'decoders')}
    c['counts']['filters'] = len(re.findall(r'^ [T.][S.][C.]? ?\S+ +\S+', b.caps['filters'], re.M))
    c['counts']['demuxers'] = len(re.findall(r'^ D', b.caps['demuxers'], re.M))
    c['leyla'] = {
        'check_failed': check_failures(b),
        'leyla_thumb': subprocess.run([b.ffprobe, '-leyla_thumb'], env=b.env, stdin=subprocess.DEVNULL, capture_output=True).returncode == 0,
        'hls_grid_lead': 'hls_grid_lead' in b.text(['-h', 'muxer=hls']),
        'restart_decode': b.run(['-seek_at_pts', '-skip_nonref_before', '0', '-version'], capture=True)[0] == 0,
    }
    sizes = {}
    for p in (b.ffmpeg, b.ffprobe):
        sizes[Path(p).name] = os.path.getsize(p)
    if b.lib:
        sizes['libs'] = sum(f.stat().st_size for f in Path(b.lib).rglob('*.so*') if f.is_file() and not f.is_symlink())
    c['size_bytes'] = sizes
    return c

def luma_of(b, vf_in, chain):
    """Mean 8-bit Y' of one tone-mapped flat patch."""
    rc, out, err, _ = b.run(['-v', 'error', '-f', 'lavfi', '-i', vf_in, '-vf', chain, '-frames:v', '1',
                             '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], capture=True)
    if rc != 0 or not out:
        return None
    return round(sum(out) / len(out), 1)

def patch(code10, trc):
    # A 64x64 flat patch at a 10-bit limited-range code value, BT.2020, stated transfer.
    return (f'color=c=black:s=64x64:r=1:d=1,format=yuv420p10le,geq=lum={code10}:cb=512:cr=512,'
            f'setparams=color_primaries=bt2020:color_trc={trc}:colorspace=bt2020nc:range=tv')

def ssim_all(out, err):
    """The ssim filter's whole-run average ('SSIM Y:... All:0.97 (15.2)'),
    which it logs at info level when the graph closes; the master is
    yuv420p10le, the mapped picture 8-bit, compared after ssim's own
    format negotiation."""
    txt = (out or b'').decode(errors='replace') + (err or b'').decode(errors='replace')
    found = re.findall(r'SSIM Y:.*?All:([0-9.]+)', txt)
    return float(found[-1]) if found else None

def picture(b, w):
    out = {}
    tm = LEYLA_TONEMAPX if b.caps_d['features']['tonemapx'] else ZSCALE_HABLE
    out['tone_mapper'] = 'tonemapx' if tm is LEYLA_TONEMAPX else 'zscale+hable'
    # BT.2408 reference white (203 nits): HLG 75 % = code 721; PQ 58 % = code 572. Both should land near SDR white (200-235).
    out['hlg75_luma'] = luma_of(b, patch(721, 'arib-std-b67'), tm)
    out['pq203_luma'] = luma_of(b, patch(572, 'smpte2084'), tm)
    out['hlg38_luma'] = luma_of(b, patch(397, 'arib-std-b67'), tm)
    # The SDR master, made HDR10 / HLG at 203 nits and mapped back: closeness to the master.
    for name, src in (('hdr10', 'hdr10_1080p.mkv'), ('hlg', 'hlg_1080p.mkv')):
        rc, out_b, err, _ = b.run(['-v', 'info', '-nostats', '-i', str(w / src), '-i', str(w / 'master_1080p.mkv'),
            '-filter_complex', f'[0:v]{tm}[a];[a][1:v]ssim', '-f', 'null', '-'], capture=True)
        out[f'{name}_tonemap_ssim'] = ssim_all(out_b, err)
    # Scaling: 4K made from the master by lanczos, back down by the build's swscale default and zscale spline36.
    for name, vf in (('scale_bicubic', 'scale=1920:1080'), ('scale_zscale_spline36', 'zscale=w=1920:h=1080:f=spline36')):
        rc, out_b, err, _ = b.run(['-v', 'info', '-nostats', '-i', str(w / 'master_1080p.mkv'), '-filter_complex',
            f'[0:v]split[m][r];[m]scale=3840:2160:flags=lanczos,{vf},format=yuv420p[d];[d][r]ssim', '-f', 'null', '-'], capture=True)
        out[name + '_ssim'] = ssim_all(out_b, err)
    return out

def startup(b, w, n=40):
    res = {}
    probe_file = str(w / 'h264_1080p.mkv')
    for id, prog, args in (('ffprobe_version', 'ffprobe', ['-version']),
                           ('ffprobe_streams', 'ffprobe', ['-v', 'error', '-show_format', '-show_streams', '-of', 'json', probe_file]),
                           ('ffmpeg_version', 'ffmpeg', ['-version']),
                           ('ffmpeg_first_frame', 'ffmpeg', ['-v', 'error', '-i', probe_file, '-frames:v', '1', '-f', 'null', '-'])):
        walls, rss = [], []
        for _ in range(n):
            r, err = b.timed(args, prog)
            if r is None:
                break
            walls.append(r['wall'] * 1000)
            rss.append(r['rss_mib'])
        if walls:
            res[id] = {'ms_median': round(statistics.median(walls), 2), 'ms_p90': round(sorted(walls)[int(len(walls) * 0.9) - 1], 2),
                       'rss_mib': round(max(rss), 1)}
    return res

def cmd_run(a):
    builds = [Build(s) for s in a.build]
    w = Path(a.work)
    make_inputs(builds[0], w, a.source)
    load = os.getloadavg()
    result = {'meta': {'date': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'host': platform.node(),
                       'cpu': next((l.split(':', 1)[1].strip() for l in Path('/proc/cpuinfo').read_text().splitlines()
                                    if l.startswith(('model name', 'Model'))), platform.machine()),
                       'cpus': len(os.sched_getaffinity(0)), 'load_start': load, 'repeat': a.repeat,
                       'inputs_made_by': builds[0].name, 'source': a.source or 'testsrc2+grain'},
              'builds': {}, 'results': []}
    for b in builds:
        b.caps_d = caps(b)
        result['builds'][b.name] = b.caps_d
        print(f'# {b.name}: {b.caps_d["version"]}', file=sys.stderr)
        result['builds'][b.name]['startup'] = startup(b, w)
        result['builds'][b.name]['picture'] = picture(b, w)
    wl = [x for x in workloads(w) if not a.only or re.search(a.only, x['id'])]
    # Interleave builds per workload so slow drift in the host's load hits every build alike.
    for x in wl:
        for b in builds:
            if any(not b.caps_d['features'].get(n, True) for n in x['needs']):
                continue
            best, err = None, None
            for _ in range(a.repeat):
                r, err = b.timed(x['args'])
                if r is None:
                    break
                if best is None or r['wall'] < best['wall']:
                    best = r
            row = {'id': x['id'], 'cat': x['cat'], 'build': b.name}
            if best:
                row.update({k: round(v, 3) for k, v in best.items()})
                if x['frames']:
                    row['fps'] = round(x['frames'] / best['wall'], 1)
            else:
                row['error'] = err
            result['results'].append(row)
            print(f'{x["id"]:32} {b.name:14} {row.get("wall", "ERR")} s  {row.get("cpu", "")} cpu  {row.get("rss_mib", "")} MiB',
                  file=sys.stderr)
    result['meta']['load_end'] = os.getloadavg()
    Path(a.out).write_text(json.dumps(result, indent=1))

def cmd_report(a):
    r = json.loads(Path(a.file).read_text())
    names = list(r['builds'])
    ref = a.ref or names[0]
    m = r['meta']
    L = [f'# ffmpeg scoreboard', '',
         f'{m["date"]}, {m["cpu"]}, {m["cpus"]} CPUs, load {m["load_start"][0]:.1f} at start and {m["load_end"][0]:.1f} at the end, '
         f'best of {m["repeat"]}. Inputs: {m["source"]}, made by {m["inputs_made_by"]}. '
         f'Each cell is wall seconds (CPU seconds); the ratio row is wall time against {ref} (below 1 is faster).', '']
    L += ['| build | version |', '|---|---|'] + [f'| {n} | {r["builds"][n]["version"].replace("|", "/")} |' for n in names] + ['']
    for cat in ('decode', 'encode', 'filter', 'job'):
        rows = [x for x in r['results'] if x['cat'] == cat]
        if not rows:
            continue
        L += [f'## Speed: {cat}', '', '| workload | ' + ' | '.join(names) + ' |', '|---|' + '---|' * len(names)]
        for id in dict.fromkeys(x['id'] for x in rows):
            cells, refw = [], next((x.get('wall') for x in rows if x['id'] == id and x['build'] == ref), None)
            for n in names:
                x = next((x for x in rows if x['id'] == id and x['build'] == n), None)
                if not x:
                    cells.append('n/a')
                elif 'error' in x:
                    cells.append('fails')
                else:
                    s = f'{x["wall"]:.2f} ({x["cpu"]:.1f})'
                    if refw and n != ref:
                        s += f' x{x["wall"] / refw:.2f}'
                    cells.append(s)
            L.append(f'| {id} | ' + ' | '.join(cells) + ' |')
        L.append('')
    L += ['## Cost', '', '| | ' + ' | '.join(names) + ' |', '|---|' + '---|' * len(names)]
    for k in ('ffprobe_version', 'ffprobe_streams', 'ffmpeg_version', 'ffmpeg_first_frame'):
        L.append(f'| {k} ms (median) | ' + ' | '.join(str(r['builds'][n]['startup'].get(k, {}).get('ms_median', 'n/a')) for n in names) + ' |')
    L.append('| ffprobe peak RSS MiB | ' + ' | '.join(str(r['builds'][n]['startup'].get('ffprobe_streams', {}).get('rss_mib', 'n/a')) for n in names) + ' |')
    for k in ('ffmpeg', 'ffprobe', 'libs'):
        L.append(f'| {k} MB | ' + ' | '.join(f'{r["builds"][n]["size_bytes"][k] / 1e6:.1f}' if k in r['builds'][n]['size_bytes'] else '-' for n in names) + ' |')
    peak = {n: max((x.get('rss_mib', 0) for x in r['results'] if x['build'] == n), default=0) for n in names}
    L.append('| largest peak RSS of any workload MiB | ' + ' | '.join(f'{peak[n]:.0f}' for n in names) + ' |')
    L += ['', '## Picture', '', '| | ' + ' | '.join(names) + ' |', '|---|' + '---|' * len(names)]
    for k in ('tone_mapper', 'hlg75_luma', 'pq203_luma', 'hlg38_luma', 'hdr10_tonemap_ssim', 'hlg_tonemap_ssim', 'scale_bicubic_ssim', 'scale_zscale_spline36_ssim'):
        L.append(f'| {k} | ' + ' | '.join(str(r['builds'][n]['picture'].get(k)) for n in names) + ' |')
    L += ['', 'Reference white (203 nits) should land on SDR white: about 200 to 235 in 8-bit limited range. hlg75 and pq203 are the same light.', '',
          '## Correctness and breadth', '', '| | ' + ' | '.join(names) + ' |', '|---|' + '---|' * len(names)]
    feats = list(r['builds'][names[0]]['features'])
    for k in feats:
        L.append(f'| {k} | ' + ' | '.join('yes' if r['builds'][n]['features'].get(k) else '-' for n in names) + ' |')
    L.append('| hwaccels | ' + ' | '.join(', '.join(r['builds'][n]['hwaccels']) for n in names) + ' |')
    L.append('| network protocols | ' + ' | '.join(', '.join(r['builds'][n]['network_protocols']) or 'none' for n in names) + ' |')
    for k in ('encoders', 'decoders', 'filters', 'demuxers'):
        L.append(f'| {k} | ' + ' | '.join(str(r['builds'][n]['counts'][k]) for n in names) + ' |')
    def failed(n):
        f = r['builds'][n]['leyla'].get('check_failed')
        return '-' if f is None else str(len(f)) + (': ' + '; '.join(x.split(':')[0] for x in f) if f else '')
    L.append('| check.sh failures | ' + ' | '.join(failed(n) for n in names) + ' |')
    for k in ('leyla_thumb', 'hls_grid_lead', 'restart_decode'):
        L.append(f'| {k} | ' + ' | '.join('yes' if r['builds'][n]['leyla'][k] else '-' for n in names) + ' |')
    print('\n'.join(L))

def main():
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest='cmd', required=True)
    r = s.add_parser('run')
    r.add_argument('--build', action='append', required=True)
    r.add_argument('--work', required=True)
    r.add_argument('--out', required=True)
    r.add_argument('--repeat', type=int, default=3)
    r.add_argument('--only')
    r.add_argument('--source')
    q = s.add_parser('report')
    q.add_argument('file')
    q.add_argument('--ref')
    a = p.parse_args()
    {'run': cmd_run, 'report': cmd_report}[a.cmd](a)

if __name__ == '__main__':
    main()
