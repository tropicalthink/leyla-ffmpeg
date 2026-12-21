#!/usr/bin/env python3
"""Every library in Leyla's ffmpeg builds, at its pin: what is newer upstream,
what is known vulnerable, and an SBOM.

    pins.py list      [--tree DIR]          # name, kind, repository, pinned ref, commit
    pins.py outdated  [--tree DIR] [--json] # pins behind their project's newest release
    pins.py cve       [--tree DIR] [--json] # OSV.dev vulnerabilities whose affected commits include a pin
    pins.py sbom      [--tree DIR] --out sbom.cdx.json [--target linux64]
    pins.py check     [--tree DIR]          # outdated + cve + new ffmpeg / jellyfin-ffmpeg releases; exit 1 on news

The pins are read from the recipe itself, not from a list kept by hand:
build.sh's jellyfin-ffmpeg pin; the .deb recipe's docker-build.sh (git clone
-b and *_ver= lines) with leyla.patch applied; and the static builder's
scripts.d SCRIPT_REPO/SCRIPT_COMMIT pins with leyla-static.patch applied,
skipping what the patch switches off. --tree is a jellyfin-ffmpeg checkout
at the pin with nothing applied; without it the pin is cloned (shallow) into
~/.cache/leyla-ffmpeg-pins. Needs git and network; only the standard library.
"""
import argparse, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
UA = {'User-Agent': 'leyla-ffmpeg-pins/1'}

def sh(*a, cwd=None, check=True):
    return subprocess.run(a, cwd=cwd, check=check, text=True, capture_output=True).stdout

def build_pin():
    txt = (HERE / 'build.sh').read_text()
    tag = re.search(r'^JELLYFIN_TAG=(\S+)', txt, re.M).group(1)
    commit = re.search(r'^JELLYFIN_COMMIT=(\S+)', txt, re.M).group(1)
    return tag, commit

def ffmpeg_ref(tree):
    """The FFmpeg release the build carries: jellyfin's base, or the point
    release whose fixes quilt patch 8999 (leyla-upstream-<version>.patch)
    adds, when LEYLA_QUILT lists one."""
    base = 'n' + (tree / 'VERSION').read_text().strip()
    m = re.search(r'leyla-upstream-(\d+\.\d+(?:\.\d+)?)\.patch', (HERE / 'build.sh').read_text())
    return max([base, 'n' + m.group(1)], key=vkey) if m else base

def held():
    """pins-held.txt: news that is known and decided, one '<start of the
    news line><TAB><why>' per line, so a scheduled check stays green
    until something new happens."""
    f = HERE / 'pins-held.txt'
    if not f.exists():
        return []
    return [l.split('\t', 1) for l in f.read_text().splitlines() if l.strip() and not l.startswith('#') and '\t' in l]

def tree_at_pin(given):
    tag, commit = build_pin()
    if given:
        return Path(given)
    d = Path.home() / '.cache/leyla-ffmpeg-pins' / tag
    if not (d / '.git').exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        sh('git', 'clone', '-q', '--depth', '1', '--branch', tag, 'https://github.com/jellyfin/jellyfin-ffmpeg.git', str(d))
    if sh('git', 'rev-parse', 'HEAD', cwd=d).strip() != commit:
        raise SystemExit(f'{tag} is not {commit} in {d}')
    return d

def patched_copy(tree, patch):
    work = Path(tempfile.mkdtemp(prefix='leyla-pins-'))
    sh('git', 'worktree', 'add', '-q', '--detach', str(work / 't'), 'HEAD', cwd=tree)
    sh('git', 'apply', str(HERE / patch), cwd=work / 't')
    return work / 't'

def drop_worktree(tree, wt):
    subprocess.run(['git', 'worktree', 'remove', '--force', str(wt)], cwd=tree, capture_output=True)

# Libraries a URL alone does not name well.
NAMES = {'svn.code.sf.net/p/lame': 'lame', 'webm/libvpx': 'libvpx', 'webm/libwebp': 'libwebp',
         'AOMediaCodec/SVT-AV1': 'svt-av1', 'Multicorewareinc/x265': 'x265', 'videolan/x264': 'x264',
         'sekrit-twc/zimg': 'zimg', 'xiph/opus': 'opus', 'xiph/vorbis': 'vorbis', 'xiph/ogg': 'ogg'}

def lib_name(repo, fallback):
    for k, v in NAMES.items():
        if k in repo:
            return v
    return fallback

def deb_pins(tree):
    wt = patched_copy(tree, 'leyla.patch')
    try:
        txt = (wt / 'docker-build.sh').read_text()
    finally:
        drop_worktree(tree, wt)
    pins = []
    for m in re.finditer(r'git clone (?:-b (\S+) )?(?:--recursive )?--depth=1 (https://\S+?)(?:\.git)?(?:\s+(\S+))?\s*$', txt, re.M):
        ref, repo, as_dir = m.group(1), m.group(2), m.group(3)
        if ref and ref.startswith('${'):
            ref = re.search(rf'{ref[2:-1]}="([^"]+)"', txt).group(1)
        name = lib_name(repo, as_dir or repo.rstrip('/').split('/')[-1])
        pins.append({'name': name, 'build': 'deb', 'repo': repo, 'ref': ref or 'HEAD'})
    # Tarball pins: name_ver="x" then a link built from it.
    for var, repo in (('iconv_ver', 'https://git.savannah.gnu.org/git/libiconv.git'), ('libdrm_ver', 'https://gitlab.freedesktop.org/mesa/drm.git'),
                      ('mesa_ver', 'https://gitlab.freedesktop.org/mesa/mesa.git'), ('amf_ver', 'https://github.com/GPUOpen-LibrariesAndSDKs/AMF.git')):
        m = re.search(rf'{var}="([^"]+)"', txt)
        if m:
            ref = m.group(1)
            ref = {'iconv_ver': f'v{ref.replace(".", "_")}', 'amf_ver': f'v{ref}'}.get(var, ref)
            pins.append({'name': var[:-4].replace('iconv', 'libiconv'), 'build': 'deb', 'repo': repo, 'ref': ref})
    # What the package takes from Debian instead (its Depends), for the SBOM.
    return pins

def static_pins(tree, target):
    wt = patched_copy(tree, 'leyla-static.patch')
    try:
        out = subprocess.run(['bash', str(HERE / 'static-sources.sh'), str(wt), target, '-'], env=dict(os.environ, PINS_ONLY='1'),
                             text=True, capture_output=True, check=True).stdout
    finally:
        drop_worktree(tree, wt)
    pins = []
    for line in out.splitlines():
        script, repo, ref = line.split()[:3]
        name = lib_name(repo, re.sub(r'^\d+-', '', script))
        pins.append({'name': name, 'build': f'static-{target}', 'repo': repo, 'ref': ref, 'script': script})
    return pins

def all_pins(a):
    tree = tree_at_pin(a.tree)
    tag, commit = build_pin()
    pins = [{'name': 'jellyfin-ffmpeg', 'build': 'all', 'repo': 'https://github.com/jellyfin/jellyfin-ffmpeg', 'ref': tag, 'commit': commit},
            {'name': 'ffmpeg', 'build': 'all', 'repo': 'https://github.com/FFmpeg/FFmpeg', 'ref': ffmpeg_ref(tree)}]
    pins += deb_pins(tree) + static_pins(tree, getattr(a, 'target', 'linux64') or 'linux64')
    return pins

# --- upstream ----------------------------------------------------------------

_remote = {}
def remote_refs(repo):
    if repo not in _remote:
        if repo.startswith('https://svn.'):
            _remote[repo] = {}
            return {}
        try:
            out = sh('git', 'ls-remote', '--tags', repo)
        except subprocess.CalledProcessError:
            out = ''
        refs = {}
        for line in out.splitlines():
            sha, ref = line.split('\t')
            name = ref[len('refs/tags/'):]
            if name.endswith('^{}'):
                refs[name[:-3]] = sha          # a tag's commit, over the tag object
            else:
                refs.setdefault(name, sha)
        _remote[repo] = refs
    return _remote[repo]

PRE = re.compile(r'(rc|alpha|beta|pre|dev|test|snapshot|preview|-ci|nightly|jellyfin-mpp|backport)', re.I)

def vkey(tag):
    nums = re.findall(r'\d+', tag)
    return tuple(int(n) for n in nums[:4]) if nums else ()

def family(tag):
    """The tag's naming, so libdrm-2.4.x is not compared with a bare 2.4.x."""
    return re.sub(r'\d+', '#', tag)

def newest(repo, like=None):
    tags = [t for t in remote_refs(repo) if vkey(t) and not PRE.search(t) and not t.startswith(('CVE', 'before_', 'XORG', 'xf86', 'DATE', 'draft', 'clisp', 'staging', 'rkaiq'))]
    if like:
        fam = family(like)
    else:
        # The project's usual naming: the commonest form among its tags
        # that are versions rather than dates.
        counts = {}
        for t in tags:
            if vkey(t)[0] < 1900:
                counts[family(t)] = counts.get(family(t), 0) + 1
        fam = max(counts, key=counts.get) if counts else None
    same = [t for t in tags if family(t) == fam]
    if like and vkey(like) and vkey(like)[0] < 1900:
        same = [t for t in same if vkey(t)[0] < 1900]   # libvpl's old 2023.x scheme is not newer than 2.17
    return max(same or tags, key=vkey) if (same or tags) else None

def github_behind(repo, base, head):
    """How many commits head is behind base on GitHub (None elsewhere or on error)."""
    m = re.match(r'https://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$', repo)
    if not m:
        return None
    hdr = dict(UA)
    if os.environ.get('GITHUB_TOKEN'):
        hdr['Authorization'] = 'Bearer ' + os.environ['GITHUB_TOKEN']
    try:
        d = json.load(urllib.request.urlopen(urllib.request.Request(
            f'https://api.github.com/repos/{m.group(1)}/{m.group(2)}/compare/{base}...{head}', headers=hdr), timeout=30))
        return {'ahead': d.get('ahead_by'), 'behind': d.get('behind_by')}
    except Exception:
        return None

_btbn = {}
def btbn_pin(script):
    """What BtbN's FFmpeg-Builds, the builder jellyfin's static one derives from, pins today."""
    if script not in _btbn:
        _btbn[script] = None
        try:
            url = f'https://raw.githubusercontent.com/BtbN/FFmpeg-Builds/master/scripts.d/{script}.sh'
            txt = urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read().decode()
            m = re.search(r'^SCRIPT_COMMIT="?([^"\s]+)', txt, re.M) or re.search(r'^SCRIPT_REV="?([^"\s]+)', txt, re.M)
            _btbn[script] = m.group(1) if m else None
        except Exception:
            pass
    return _btbn[script]

def commit_of(p):
    if p.get('commit'):
        return p['commit']
    if re.fullmatch(r'[0-9a-f]{40}', p['ref']):
        return p['ref']
    return remote_refs(p['repo']).get(p['ref'])

def tag_of(p):
    """The release a pin is, when it is one (a sha a tag points at counts)."""
    refs = remote_refs(p['repo'])
    if p['ref'] in refs:
        return p['ref']
    c = commit_of(p)
    hits = [t for t, s in refs.items() if s == c and vkey(t)]
    return max(hits, key=vkey) if hits else None

def cmd_list(a):
    for p in dedupe(all_pins(a)):
        print(f'{p["name"]:22} {p["build"]:16} {p["ref"]:44} {p["repo"]}')

def dedupe(pins):
    seen, out = set(), []
    for p in pins:
        k = (p['name'], p['repo'], p['ref'])
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out

def github_release(repo):
    """The newest published, non-prerelease GitHub release's tag, or None (not
    on GitHub, no releases, or the API refused). Intel tags each quarter's
    candidates (intel-media-26.4.4) months before it publishes one."""
    m = re.match(r'https://github\.com/([^/]+/[^/.]+)', repo)
    if not m:
        return None
    hdr = dict(UA)
    if os.environ.get('GITHUB_TOKEN'):
        hdr['Authorization'] = 'Bearer ' + os.environ['GITHUB_TOKEN']
    try:
        d = json.load(urllib.request.urlopen(urllib.request.Request(
            f'https://api.github.com/repos/{m.group(1)}/releases/latest', headers=hdr), timeout=30))
        return d.get('tag_name')
    except Exception:
        pass
    # Without a token the API answers 60 calls an hour, and a refusal made
    # Intel's quarterly candidate tags (intel-media-26.4.4) read as news. The
    # release page's redirect names the same release with no such limit.
    class Stay(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        urllib.request.build_opener(Stay).open(urllib.request.Request(
            f'https://github.com/{m.group(1)}/releases/latest', headers=UA, method='HEAD'), timeout=30)
    except urllib.error.HTTPError as e:
        tag = re.search(r'/releases/tag/([^/?#]+)$', e.headers.get('Location', ''))
        return urllib.parse.unquote(tag.group(1)) if tag else None
    except Exception:
        pass
    return None

def outdated(pins):
    rows = []
    for p in dedupe(pins):
        if p['name'] == 'ffmpeg':
            continue
        cur = tag_of(p)
        latest = newest(p['repo'], cur or (p['ref'] if vkey(p['ref']) and not re.fullmatch(r'[0-9a-f]{40}', p['ref']) else None))
        row = {**p, 'release': cur, 'newest': latest}
        if p.get('script'):
            row['btbn'] = btbn_pin(p['script'])
        if cur is None and row.get('btbn') == p['ref']:
            row['state'] = 'current'          # what BtbN's builder pins today
        elif cur is None and row.get('btbn'):
            cmp = github_behind(p['repo'], row['btbn'], p['ref']) if re.fullmatch(r'[0-9a-f]{40}', row['btbn']) else None
            behind = f', {cmp["behind"]} commits behind it' if cmp and cmp.get('behind') is not None else ''
            row['state'] = f'commit {p["ref"][:12]}; BtbN pins {row["btbn"][:12]} today{behind} (newest release {latest})'
        elif latest is None:
            row['state'] = 'no releases'
        elif cur is None:
            cmp = github_behind(p['repo'], latest, p['ref'])
            if cmp and cmp.get('behind') == 0:
                row['state'] = 'current'          # a commit after the newest release
            else:
                row['state'] = f'commit {p["ref"][:12]} (no release tag on it); newest release {latest}'
        elif vkey(latest) > vkey(cur):
            # A project that publishes releases is judged by them, not by
            # its tags.
            published = github_release(p['repo'])
            if published and vkey(published) and vkey(published) <= vkey(cur):
                row['state'] = 'current'
                row['newest'] = published
            else:
                row['state'] = f'{cur} -> {published if published and vkey(published) and vkey(published) < vkey(latest) else latest}'
        else:
            row['state'] = 'current'
        rows.append(row)
    return rows

def cmd_outdated(a):
    rows = outdated(all_pins(a))
    if a.json:
        print(json.dumps(rows, indent=1))
        return
    for r in rows:
        if r['state'] != 'current':
            print(f'{r["name"]:22} {r["build"]:16} {r["state"]}')

# --- vulnerabilities -------------------------------------------------------------

def osv(pins):
    queries, owners = [], []
    for p in dedupe(pins):
        c = commit_of(p)
        if c:
            queries.append({'commit': c})
            owners.append(p)
    found = []
    for i in range(0, len(queries), 100):
        body = json.dumps({'queries': queries[i:i + 100]}).encode()
        req = urllib.request.Request('https://api.osv.dev/v1/querybatch', body, {**UA, 'Content-Type': 'application/json'})
        res = json.load(urllib.request.urlopen(req, timeout=60))
        for p, r in zip(owners[i:i + 100], res['results']):
            for v in r.get('vulns', []):
                found.append({'name': p['name'], 'build': p['build'], 'ref': p['ref'], 'id': v['id']})
    # Details (summary, aliases) per id, once.
    for v in found:
        try:
            d = json.load(urllib.request.urlopen(urllib.request.Request(f'https://api.osv.dev/v1/vulns/{v["id"]}', headers=UA), timeout=30))
            v['summary'] = (d.get('summary') or d.get('details', '')[:160]).strip()
            v['aliases'] = d.get('aliases', [])
            v['modified'] = d.get('modified')
        except Exception as e:  # a missing detail must not hide the finding
            v['summary'] = f'(details unavailable: {e})'
    return found

def cmd_cve(a):
    pins = all_pins(a)
    # ffmpeg itself: the upstream tag's commit.
    found = osv(pins)
    if a.json:
        print(json.dumps(found, indent=1))
        return
    if not found:
        print('no OSV entry affects any pinned commit')
    for v in found:
        print(f'{v["name"]:18} {v["ref"][:20]:20} {v["id"]:22} {" ".join(v.get("aliases", []))[:40]:40} {v.get("summary", "")[:100]}')

# --- SBOM --------------------------------------------------------------------------

LICENSES = {'ffmpeg': 'GPL-3.0-or-later', 'jellyfin-ffmpeg': 'GPL-3.0-or-later', 'x264': 'GPL-2.0-or-later', 'x265': 'GPL-2.0-or-later',
            'dav1d': 'BSD-2-Clause', 'svt-av1': 'BSD-3-Clause-Clear', 'libvpx': 'BSD-3-Clause', 'zimg': 'WTFPL', 'opus': 'BSD-3-Clause',
            'vorbis': 'BSD-3-Clause', 'ogg': 'BSD-3-Clause', 'lame': 'LGPL-2.0-or-later', 'libass': 'ISC', 'freetype': 'FTL',
            'fribidi': 'LGPL-2.1-or-later', 'harfbuzz': 'MIT', 'fontconfig': 'MIT', 'libxml2': 'MIT', 'zlib': 'Zlib', 'xz': '0BSD',
            'libbluray': 'LGPL-2.1-or-later', 'libudfread': 'LGPL-2.1-or-later', 'chromaprint': 'LGPL-2.1-or-later', 'zvbi': 'GPL-2.0-or-later',
            'gmp': 'LGPL-3.0-or-later', 'libiconv': 'LGPL-2.1-or-later', 'libunibreak': 'Zlib', 'ffnvcodec': 'MIT', 'nv-codec-headers': 'MIT',
            'amf': 'MIT', 'libvpl': 'MIT', 'libva': 'MIT', 'libdrm': 'MIT', 'mesa': 'MIT', 'vmaf': 'BSD-2-Clause-Patent',
            'libpciaccess': 'MIT', 'rkmpp': 'Apache-2.0', 'rkrga': 'Apache-2.0', 'gmmlib': 'MIT', 'media-driver': 'MIT',
            'vpl-gpu-rt': 'MIT', 'MediaSDK': 'MIT', 'intel-vaapi-driver': 'MIT', 'libva-utils': 'MIT'}

def purl(p):
    m = re.match(r'https://github\.com/([^/]+)/([^/.]+)', p['repo'])
    v = p['ref']
    return f'pkg:github/{m.group(1)}/{m.group(2)}@{v}' if m else f'pkg:generic/{p["name"]}@{v}?vcs_url=git%2B{p["repo"]}'

def cmd_sbom(a):
    pins = [p for p in dedupe(all_pins(a)) if p['build'] in ('all', 'deb', f'static-{a.target}')]
    comps = []
    for p in pins:
        c = {'type': 'library', 'name': p['name'], 'version': p['ref'], 'purl': purl(p),
             'externalReferences': [{'type': 'vcs', 'url': p['repo']}],
             'properties': [{'name': 'leyla:build', 'value': p['build']}]}
        lic = LICENSES.get(p['name'])
        if lic:
            c['licenses'] = [{'license': {'id': lic}}]
        sha = commit_of(p)
        if sha:
            c['properties'].append({'name': 'leyla:commit', 'value': sha})
        comps.append(c)
    tag, commit = build_pin()
    doc = {'bomFormat': 'CycloneDX', 'specVersion': '1.5', 'version': 1,
           'metadata': {'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(int(os.environ.get('SOURCE_DATE_EPOCH', time.time())))),
                        'component': {'type': 'application', 'name': 'leyla-ffmpeg', 'version': tag.lstrip('v'),
                                      'licenses': [{'license': {'id': 'GPL-3.0-or-later'}}]}},
           'components': comps}
    Path(a.out).write_text(json.dumps(doc, indent=1) + '\n')
    print(f'wrote {a.out}: {len(comps)} components')

def cmd_check(a):
    pins = all_pins(a)
    news = []
    tag, _ = build_pin()
    jf = newest('https://github.com/jellyfin/jellyfin-ffmpeg', tag)
    if jf and vkey(jf) > vkey(tag):
        news.append(f'jellyfin-ffmpeg {tag} -> {jf}')
    ff = next(p for p in pins if p['name'] == 'ffmpeg')['ref']
    line = re.match(r'n(\d+\.\d+)', ff).group(1)
    tags = [t for t in remote_refs('https://github.com/FFmpeg/FFmpeg') if re.fullmatch(r'n\d+\.\d+(\.\d+)?', t)]
    point = max((t for t in tags if t.startswith(f'n{line}')), key=vkey, default=ff)
    if vkey(point) > vkey(ff):
        news.append(f'ffmpeg point release {ff} -> {point}')
    top = max(tags, key=vkey)
    if vkey(top)[:2] > vkey(ff)[:2]:
        news.append(f'ffmpeg release line {top} (pin is on {ff})')
    for r in outdated(pins):
        if r['state'] != 'current' and r['state'] != 'no releases':
            news.append(f'{r["name"]} ({r["build"]}): {r["state"]}')
    for v in osv(pins):
        news.append(f'VULNERABLE {v["name"]} {v["ref"][:16]}: {v["id"]} {" ".join(v.get("aliases", []))} {v.get("summary", "")[:100]}')
    kept = held()
    fresh = [n for n in news if not any(n.startswith(k) for k, _ in kept)]
    for n in news:
        why = next((w for k, w in kept if n.startswith(k)), None)
        print(f'{"held " if why else "NEW  "}{n}' + (f'\n       ({why})' if why else ''))
    if not news:
        print('nothing new')
    sys.exit(1 if fresh else 0)

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest='cmd', required=True)
    for name in ('list', 'outdated', 'cve', 'sbom', 'check'):
        q = s.add_parser(name)
        q.add_argument('--tree')
        q.add_argument('--target', default='linux64')
        if name in ('outdated', 'cve'):
            q.add_argument('--json', action='store_true')
        if name == 'sbom':
            q.add_argument('--out', required=True)
    a = p.parse_args()
    globals()['cmd_' + a.cmd](a)

if __name__ == '__main__':
    main()
