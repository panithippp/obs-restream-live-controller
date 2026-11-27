"""Night plan (plan.csv), tape catalog (stream_list .xlsx/.csv), text templates, and
master-video storage locations (video_locations.csv). Stdlib only."""
import csv, io, os, re, json, shutil, zipfile, datetime, subprocess, time
import xml.etree.ElementTree as ET
from pathlib import Path
import common
from common import read_json, write_json, atomic_write, IS_WIN, IS_MAC

VIDEO_EXT = ('.mp4', '.mov', '.mkv', '.m4v')
IMAGE_EXT = ('.jpg', '.jpeg', '.png')

PLAN_FIELDS = ['date', 'start', 'code', 'tape_code', 'title', 'description', 'scroll_text',
               'cover', 'video', 'enabled', 'dry_run', 'note', 'play_limit_s', 'restore_obs', 'template',
               'share_text', 'cover_text']
LOC_FIELDS = ['priority', 'label', 'path', 'host', 'kind', 'enabled', 'note', 'obs_path']   # obs_path (v3.8): this folder as the OBS machine sees it

# ---------------------------------------------------------------- xlsx (stdlib)
NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def _col(ref):
    n = 0
    for ch in re.match(r'[A-Z]+', ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path, sheet_index=0):
    z = zipfile.ZipFile(path)
    ss = []
    if 'xl/sharedStrings.xml' in z.namelist():
        root = ET.fromstring(z.read('xl/sharedStrings.xml'))
        for si in root.findall('m:si', NS):
            ss.append(''.join(t.text or '' for t in si.iter('{%s}t' % NS['m'])))
    sheets = sorted(n for n in z.namelist() if re.match(r'xl/worksheets/sheet\d+\.xml$', n))
    sheets.sort(key=lambda n: int(re.findall(r'\d+', n)[-1]))
    root = ET.fromstring(z.read(sheets[sheet_index]))
    rows = []
    for row in root.iter('{%s}row' % NS['m']):
        cells = {}
        for c in row.findall('m:c', NS):
            t = c.get('t'); v = c.find('m:v', NS)
            if t == 's' and v is not None:
                val = ss[int(v.text)]
            elif t == 'inlineStr':
                val = ''.join(x.text or '' for x in c.iter('{%s}t' % NS['m']))
            else:
                val = v.text if v is not None else ''
            cells[_col(c.get('r'))] = val
        if cells:
            rows.append([cells.get(i, '') for i in range(max(cells) + 1)])
    return rows


LOCAL_DB = 'tapes_local.json'   # app-owned overlay of stream_list (records added from the GUI/API)


def load_local_tapes():
    return read_json(common.DATA / LOCAL_DB, []) or []


def save_local_tapes(rows, keep_backups=200):
    """v3.7: the one writer of tapes_local.json. Every save first copies the existing file to
    tapes_local.json.bak-YYYYmmdd-HHMMSS[-n] (same folder), then writes atomically. Returns the backup path or None."""
    p = common.DATA / LOCAL_DB
    bak = None
    if p.is_file():
        stamp = time.strftime('%Y%m%d-%H%M%S')
        bak = common.DATA / f'{LOCAL_DB}.bak-{stamp}'
        n = 1
        while bak.exists():
            bak = common.DATA / f'{LOCAL_DB}.bak-{stamp}-{n}'
            n += 1
        shutil.copy2(str(p), str(bak))
        olds = sorted(common.DATA.glob(LOCAL_DB + '.bak-*'))
        for o in olds[:-keep_backups] if len(olds) > keep_backups else []:
            try:
                o.unlink()
            except OSError:
                pass
    atomic_write(p, json.dumps(rows, ensure_ascii=False, indent=1))
    return bak


CODE_COL = 'Recording date (BE yymmdd)'


def load_catalog(path=None, overlay=True):
    """Return {tape_code: row-dict} from stream_list.xlsx/.csv (sheet 'Stream list') plus the app's own
    overlay records (tapes_local.json; the xlsx is never modified). xlsx rows win on a code clash, except
    v3.7 *edit records* (`_edit`: true) which carry only the columns the user changed in the GUI and are applied
    on top of the xlsx row (Source = 'stream_list+edit', `_edited_cols` lists the columns)."""
    cat, src = _load_catalog_file(path)
    if overlay:
        loc = load_local_tapes()
        for r in loc:
            code = str(r.get(CODE_COL) or '').strip()
            if code and not r.get('_edit') and code not in cat:
                cat[code] = dict(r, Source='app')
        for r in loc:
            code = str(r.get(CODE_COL) or '').strip()
            if code and r.get('_edit') and code in cat and cat[code].get('Source') != 'app':
                cols = [c for c in r if c not in (CODE_COL, '_edit', 'Edited', 'Added')]
                for c in cols:
                    cat[code][c] = r[c]
                cat[code]['Source'] = 'stream_list+edit'
                cat[code]['_edited_cols'] = cols
    return cat, src


_CAT_CACHE = {}


def _load_catalog_file(path=None):
    cands = [Path(path)] if path else [common.DATA / 'stream_list.csv', common.DATA / 'stream_list.xlsx']
    for p in cands:
        if p.is_file():
            key = (str(p), p.stat().st_mtime, p.stat().st_size)
            if _CAT_CACHE.get('key') == key:
                return {k: dict(v) for k, v in _CAT_CACHE['out'].items()}, str(p)
            if p.suffix.lower() == '.xlsx':
                rows = read_xlsx(p)
            else:
                rows = list(csv.reader(open(p, encoding='utf-8-sig', newline='')))
            hdr = rows[0]
            out = {}
            for r in rows[1:]:
                d = {hdr[i]: (r[i] if i < len(r) else '') for i in range(len(hdr))}
                code = str(d.get('Recording date (BE yymmdd)') or '').strip()
                if code:
                    out[code] = d
            _CAT_CACHE.update(key=key, out=out)
            return {k: dict(v) for k, v in out.items()}, str(p)
    return {}, None

# ---------------------------------------------------------------- templates
DEFAULT_TEMPLATES = {
    'title': 'RERUN{code} {topic} {length_hm}',
    'description': 'RERUN{code} {body}',
    'description_generated': 'RERUN{code} เทปบันทึก{type_th} "{topic}" เทปยาว {length_th} {date_th}\n\n{desc_footer}',
    'desc_footer': '',   # your channel links, e.g. 'Facebook: <page url>\nYouTube: <channel url>' (set it in the GUI: text patterns)
    'desc_extra': '',
    'scroll_text': '{desc_first_para_nocode}',
    'share': ('{desc_first_para}\n\nFACEBOOK\n{fb_link}\n\n'
              'YOUTUBE (ช่องหลัก)\n{yt_main_link}\n\n'
              'YOUTUBE (ช่องที่สอง)\n{yt_second_link}\n'),
    'missing_link': '(ลิงก์ยังไม่มา)',
    'fixes': [['ชัวโมง', 'ชั่วโมง']],   # proofreading replacements applied to catalog text
}


def load_templates():
    t = dict(DEFAULT_TEMPLATES)
    t.update(read_json(common.DATA / 'templates.json', {}) or {})
    return t


def save_templates(t):
    write_json(common.DATA / 'templates.json', t)


class _Safe(dict):
    def __missing__(self, k):
        return '{' + k + '}'


def fmt(tpl, vals):
    return tpl.format_map(_Safe(vals))


def be_code(date_str):
    d = datetime.date.fromisoformat(date_str)
    return f'{(d.year + 543) % 100:02d}{d.month:02d}{d.day:02d}'


def length_hm_from(s):
    m = re.search(r'(\d+)H(\d+)M', s or '')
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r'(\d+)M', s or '')
    return (0, int(m.group(1))) if m else (None, None)


def first_para(text):
    return (text or '').replace('\r\n', '\n').strip().split('\n\n')[0].strip()

# ---------------------------------------------------------------- locations
DEFAULT_LOCATIONS = [
    {'priority': '1', 'label': 'External drive (videos)', 'path': '/Volumes/TAPES/VDO', 'host': 'mac', 'kind': 'video', 'enabled': '1', 'note': 'example - change it in Settings'},
    {'priority': '1', 'label': 'External drive (covers)', 'path': '/Volumes/TAPES/Covers', 'host': 'mac', 'kind': 'cover', 'enabled': '1', 'note': ''},
    {'priority': '5', 'label': 'Windows D: VDO 2569 (videos)', 'path': r'D:\VDO 2569', 'host': 'windows', 'kind': 'video', 'enabled': '1', 'note': 'example'},
    {'priority': '5', 'label': 'Windows D: covers', 'path': r'D:\VDO 2569\RERUN Cover', 'host': 'windows', 'kind': 'cover', 'enabled': '1', 'note': ''},
]


def host_kind():
    return 'windows' if IS_WIN else ('mac' if IS_MAC else 'linux')


def obs_target_kind():
    """Kind of the machine OBS runs on (active OBS profile path_host), default = this host."""
    try:
        import obsprofiles
        c = obsprofiles.connection(common.load_config().get('obs', {}))
        if c.get('path_host'):
            return c['path_host']
        if not obsprofiles.is_local(c['host']):
            return 'remote'
    except Exception:
        pass
    return host_kind()


def obs_is_remote():
    """True when OBS does not run on this machine (other host/IP, or an OBS profile whose path_host differs from this host)."""
    try:
        import obsprofiles
        c = obsprofiles.connection(common.load_config().get('obs', {}))
        if not obsprofiles.is_local(c['host']):
            return True
    except Exception:
        pass
    return obs_target_kind() != host_kind()


def _norm_prefix(p):
    return (p or '').rstrip('/\\')


def _obs_style(p):
    """'\\\\' for Windows/UNC style OBS paths (drive letter or \\\\server\\share), else '/'."""
    return '\\' if (re.match(r'^[A-Za-z]:', p or '') or (p or '').startswith('\\\\') or (p or '').count('\\') > (p or '').count('/')) else '/'


def obs_map_rules():
    """v3.8 OBS path mapping, longest prefix first: [(app_prefix, obs_prefix, label)].
    Sources: video_locations.csv column obs_path (per location), config obs.cache_obs_path (the SSH cache folder as OBS sees it),
    config obs.drop {app_path, obs_path} (the 'OBS drop folder' that "copy to OBS side" writes into)."""
    rules = []
    for r in load_locations():
        if _truthy(r.get('enabled'), True) and (r.get('obs_path') or '').strip() and (r.get('path') or '') and not (r.get('path') or '').startswith('ssh://'):
            if (r.get('host') or 'any') in ('any', host_kind()):
                rules.append((_norm_prefix(r['path']), _norm_prefix(r['obs_path'].strip()), r.get('label') or r['path']))
    try:
        ocfg = common.load_config().get('obs', {})
        if (ocfg.get('cache_obs_path') or '').strip():
            import sshstore
            rules.append((_norm_prefix(str(sshstore.cache_dir())), _norm_prefix(ocfg['cache_obs_path'].strip()), 'SSH cache'))
        d = ocfg.get('drop') or {}
        if (d.get('app_path') or '').strip() and (d.get('obs_path') or '').strip():
            rules.append((_norm_prefix(d['app_path']), _norm_prefix(d['obs_path']), 'OBS drop folder'))
    except Exception:
        pass
    rules.sort(key=lambda x: -len(x[0]))
    return rules


def _join_obs(obs_prefix, rel):
    sep = _obs_style(obs_prefix)
    rel = rel.lstrip('/\\')
    return obs_prefix + (sep + rel.replace('/', sep).replace('\\', sep) if rel else '')


def _under(path, prefix):
    if not prefix:
        return False
    pl, xl = path.replace('\\', '/'), prefix.replace('\\', '/')
    return pl == xl or pl.startswith(xl + '/')


def drop_dir_name(kind, d=None):
    d = d if d is not None else (common.load_config().get('obs', {}).get('drop') or {})
    return ((d.get('video_dir') or 'video') if kind == 'video' else (d.get('cover_dir') or 'cover')).strip() or kind


def drop_names(path):
    """File names a copy of `path` may have in the drop folder: the same name, or (when another, different file already uses it)
    '<stem> (size <bytes>)<ext>' - the app never overwrites a file."""
    p = Path(path)
    return [p.name, f'{p.stem} (size {p.stat().st_size}){p.suffix}']


def drop_copy_of(path, kind):
    """The copy of `path` inside the OBS drop folder (obs.drop.app_path/<video|cover dir>/<name>) if it exists with the same size, else None."""
    try:
        d = common.load_config().get('obs', {}).get('drop') or {}
        if not ((d.get('app_path') or '').strip() and (d.get('obs_path') or '').strip()):
            return None
        if not Path(path).is_file():
            return None
        for nm in drop_names(path):
            cp = Path(d['app_path']) / drop_dir_name(kind, d) / nm
            if cp.is_file() and cp.stat().st_size == Path(path).stat().st_size:
                return cp
    except Exception:
        pass
    return None


def obs_map_info(path, kind):
    """-> {'obs_path', 'how': local|rule|paired|drive|drop|none, 'label', 'remote'}"""
    remote = obs_is_remote()
    tk = obs_target_kind()
    if not path:
        return {'obs_path': path, 'how': 'local', 'label': 'local', 'remote': remote}
    if not remote:
        return {'obs_path': path, 'how': 'local', 'label': 'local', 'remote': False}
    for pre, obs_pre, label in obs_map_rules():          # 1. explicit mapping rules (longest prefix wins)
        if _under(path, pre):
            return {'obs_path': _join_obs(obs_pre, path.replace('\\', '/')[len(pre.replace('\\', '/')):]), 'how': 'rule', 'label': f'{label}: {pre} -> {obs_pre}', 'remote': True}
    if re.match(r'^[A-Za-z]:[\\/]', path) or path.startswith('\\\\'):
        return {'obs_path': path, 'how': 'drive', 'label': 'already a Windows path', 'remote': True}
    dp = drop_copy_of(path, kind)                         # 2. a copy already placed in the OBS drop folder
    if dp is not None:
        d = common.load_config().get('obs', {})['drop']
        return {'obs_path': _join_obs(_norm_prefix(d['obs_path']), drop_dir_name(kind, d) + '/' + dp.name), 'how': 'drop', 'label': 'copy in the OBS drop folder', 'remote': True}
    locs = [r for r in load_locations() if _truthy(r.get('enabled'), True) and (r.get('kind') or 'any') in ('any', kind)]
    locs.sort(key=lambda r: float(r.get('priority') or 99))
    src = [r for r in locs if (r.get('host') or 'any') in ('any', host_kind()) and path.startswith(_norm_prefix(r['path']))]
    dst = [r for r in locs if (r.get('host') or 'any') == tk]
    if src and dst:                                       # 3. v3.x paired rows (same folder listed once per host)
        rel = path[len(_norm_prefix(src[0]['path'])):].lstrip('/\\')
        sep = '\\' if tk == 'windows' else '/'
        return {'obs_path': _norm_prefix(dst[0]['path']) + (sep + rel.replace('/', sep).replace('\\', sep) if rel else ''), 'how': 'paired',
                'label': f"{src[0]['label']} -> {dst[0]['label']}", 'remote': True}
    if tk == host_kind() or tk == 'remote':
        return {'obs_path': path, 'how': 'none', 'label': 'OBS is on another machine and no mapping covers this path (path left as is)', 'remote': True}
    return {'obs_path': path, 'how': 'none', 'label': f'no {tk} location for {kind} in video_locations.csv (path left as is)', 'remote': True}


def to_obs_path(path, kind):
    """Path to give OBS (see obs_map_info). Returns (obs_path, explanation)."""
    i = obs_map_info(path, kind)
    return i['obs_path'], i['label']


def load_locations():
    p = common.DATA / 'video_locations.csv'
    if not p.is_file():
        return [dict(r) for r in DEFAULT_LOCATIONS]
    return [dict(r) for r in csv.DictReader(open(p, encoding='utf-8-sig', newline=''))]


def locations_csv(rows):
    s = io.StringIO()
    w = csv.DictWriter(s, LOC_FIELDS, extrasaction='ignore', lineterminator='\n')
    w.writeheader()
    for r in rows:
        w.writerow({k: r.get(k, '') for k in LOC_FIELDS})
    return s.getvalue()


def save_locations(rows):
    atomic_write(common.DATA / 'video_locations.csv', locations_csv(rows))


def _truthy(v, default=False):
    if v is None or str(v).strip() == '':
        return default
    return str(v).strip().lower() in ('1', 'true', 'yes', 'y', 'on')


def active_locations(kind):
    hk = host_kind()
    rows = [r for r in load_locations() if _truthy(r.get('enabled'), True)
            and (r.get('host') or 'any') in ('any', hk)
            and (r.get('kind') or 'any') in ('any', kind)]
    rows.sort(key=lambda r: float(r.get('priority') or 99))
    return rows


def location_space():
    out = []
    for r in load_locations():
        p = Path(r.get('path') or '')
        d = dict(r)
        if (r.get('path') or '').startswith('ssh://'):
            d.update(exists=None, free_gb=None, remote=True)
            out.append(d); continue
        try:
            u = shutil.disk_usage(str(p))
            d.update(exists=True, free_gb=round(u.free / 1e9, 1), total_gb=round(u.total / 1e9, 1),
                     used_pct=round(100 * (u.total - u.free) / u.total))
        except Exception:
            d.update(exists=p.exists(), free_gb=None)
        out.append(d)
    return out


def _scan(root, pattern, exts, depth=3):
    hits = []
    root = Path(root)
    if not root.is_dir():
        return hits
    base_depth = len(root.parts)
    for dp, dns, fns in os.walk(str(root)):
        dns[:] = [d for d in dns if not d.startswith('.')]
        if len(Path(dp).parts) - base_depth >= depth:
            dns[:] = []
        for f in fns:
            if f.startswith('.') or not f.lower().endswith(exts):
                continue
            if f.startswith(pattern):
                hits.append(os.path.join(dp, f))
    return hits


def _db_pick(tape_code, kind):
    """The video/cover path saved in the app-edited database record (only when the user set it in the GUI)."""
    try:
        row = load_catalog()[0].get(tape_code) or {}
    except Exception:
        return None
    col = 'Video file path' if kind == 'video' else 'Cover path'
    v = (row.get(col) or '').strip()
    if col not in (row.get('_edited_cols') or []) and row.get('Source') != 'app':
        return None
    if not v or v.upper().startswith('NOT FOUND'):
        return None
    if v.startswith('ssh://'):
        import sshstore
        pid, rp = sshstore.split_ssh_path(v)
        if not pid:
            return None
        cp = sshstore.cache_path(pid, rp)
        if cp.is_file():
            return {'path': str(cp), 'location': 'ฐานข้อมูล (เลือกไว้)', 'priority': '0', 'size': cp.stat().st_size,
                    'remote': True, 'cached': True, 'remote_path': v, 'db_pick': True}
        return {'path': v, 'location': 'ฐานข้อมูล (เลือกไว้)', 'priority': '0', 'size': None, 'remote': True, 'cached': False,
                'remote_path': v, 'db_pick': True}
    if os.path.isfile(v):
        return {'path': v, 'location': 'ฐานข้อมูล (เลือกไว้)', 'priority': '0', 'size': os.path.getsize(v), 'db_pick': True}
    return None


def find_media(tape_code, kind):
    """Search enabled locations in priority order. Returns dict(path, location, candidates, warnings).
    v3.6: a location path 'ssh://<profile>/<remote dir>' is searched over SSH; such a file is only usable
    (returned as `path`) once it has been copied into the local cache (sshstore.fetch)."""
    exts = VIDEO_EXT if kind == 'video' else IMAGE_EXT
    cands, warns = [], []
    for loc in active_locations(kind):
        pid, rroot = (None, None)
        if (loc.get('path') or '').startswith('ssh://'):
            import sshstore
            pid, rroot = sshstore.split_ssh_path(loc['path'])
        if pid:
            try:
                hits = sshstore.find_remote(pid, rroot, f'RERUN{tape_code}', exts)
            except Exception as e:
                warns.append(f"SSH location '{loc.get('label')}' not readable: {getattr(e, 'th', None) or type(e).__name__}")
                continue
            for h in hits:
                lp = sshstore.cached_local(pid, h['path'], h['size'])
                cands.append({'path': lp or f"ssh://{pid}{h['path']}", 'location': loc.get('label'), 'priority': loc.get('priority'),
                              'size': h['size'], 'remote': True, 'cached': bool(lp), 'remote_path': f"ssh://{pid}{h['path']}"})
            continue
        for h in _scan(loc['path'], f'RERUN{tape_code}', exts):
            try:
                size = os.path.getsize(h)
            except OSError:
                size = None
            cands.append({'path': h, 'location': loc.get('label'), 'priority': loc.get('priority'), 'size': size})
    pick = _db_pick(tape_code, kind)           # v3.7: a file chosen in the tape-database editor comes first
    if pick:
        for c in cands:
            if c['path'] == pick['path']:
                c['db_pick'] = True
                break
        else:
            cands.insert(0, pick)
        cands.sort(key=lambda c: 0 if c.get('db_pick') else 1)   # stable: keeps location priority otherwise
    if not cands:
        warns.append(f'{kind} RERUN{tape_code}* not found in any enabled location')
        return {'path': '', 'location': '', 'candidates': [], 'warnings': warns}
    sizes = {c['size'] for c in cands}
    if len(cands) > 1:
        warns.append(f'{kind} found {len(cands)} copies' + (' with DIFFERENT sizes ' + str(sorted(s for s in sizes if s)) if len(sizes) > 1 else ' (same size)'))
    usable = [c for c in cands if not c.get('remote') or c.get('cached')]
    if not usable:
        warns.append(f'{kind} RERUN{tape_code}* exists only on SSH storage and is not copied to this machine yet - fetch it first (GUI: ที่เก็บวิดีโอ -> ดึงไฟล์)')
        return {'path': '', 'location': '', 'candidates': cands, 'warnings': warns}
    best = usable[0]
    return {'path': best['path'], 'location': best['location'], 'candidates': cands, 'warnings': warns}


def media_duration_s(path):
    """Best-effort duration without OBS: ffprobe, then macOS mdls, else None."""
    try:
        r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path],
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0 and r.stdout.strip():
            return float(r.stdout.strip())
    except Exception:
        pass
    if IS_MAC:
        try:
            r = subprocess.run(['mdls', '-raw', '-name', 'kMDItemDurationSeconds', path], capture_output=True, text=True, timeout=20)
            return float(r.stdout.strip())
        except Exception:
            pass
    return None

# ---------------------------------------------------------------- plan
def load_plan():
    p = common.DATA / 'plan.csv'
    if not p.is_file():
        return []
    rows = [dict(r) for r in csv.DictReader(open(p, encoding='utf-8-sig', newline=''))]
    for r in rows:
        for k in PLAN_FIELDS:
            r.setdefault(k, '')
    rows.sort(key=lambda r: (r['date'], r['start'] or '20:55'))
    return rows


def plan_csv(rows):
    s = io.StringIO()
    w = csv.DictWriter(s, PLAN_FIELDS, extrasaction='ignore', lineterminator='\n')
    w.writeheader()
    for r in sorted(rows, key=lambda r: (r.get('date', ''), r.get('start') or '20:55')):
        w.writerow({k: r.get(k, '') for k in PLAN_FIELDS})
    return s.getvalue()


def save_plan(rows):
    atomic_write(common.DATA / 'plan.csv', plan_csv(rows))


def validate_plan_row(r):
    errs = []
    try:
        datetime.date.fromisoformat(r.get('date', ''))
    except Exception:
        errs.append('date must be YYYY-MM-DD')
    st = r.get('start') or '20:55'
    if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?', st):
        errs.append('start must be HH:MM (normally 20:55 or 20:25)')
    tpl = r.get('template') or default_template()
    if tpl == 'rerun' and not re.fullmatch(r'\d{6}', r.get('tape_code') or ''):
        errs.append('tape_code must be 6 digits (BE yymmdd of the recording)')
    if r.get('tape_code') and not re.fullmatch(r'\d{6}', r.get('tape_code') or ''):
        errs.append('tape_code must be 6 digits (BE yymmdd of the recording)')
    if tpl != 'rerun':
        try:
            import flow
            flow.load_template(tpl)
        except Exception as e:
            errs.append(f'template {tpl}: {e}')
        if r.get('code') and not re.fullmatch(r'[A-Za-z0-9_\-]{1,30}', r['code']):
            errs.append('code: letters/digits/_- only')
    return errs


def default_template():
    try:
        return (common.load_config().get('startup') or {}).get('default_template') or 'rerun'
    except Exception:
        return 'rerun'


def run_code(r):
    return r.get('code') or be_code(r['date'])


def load_runs(days=14):
    """All runs the engine may load: plan.csv rows (if startup.auto_schedule_from_plan) with their template
    (empty -> startup.default_template) + expanded schedules. Sorted by start time."""
    st = (common.load_config().get('startup') or {})
    rows = []
    if st.get('auto_schedule_from_plan', True):
        for r in load_plan():
            r = dict(r); r['template'] = r.get('template') or st.get('default_template') or 'rerun'
            rows.append(r)
    try:
        import schedules
        rows += schedules.expand(days)
    except Exception as e:
        common.log('schedules expand failed', type(e).__name__, str(e)[:120])
    rows.sort(key=lambda r: (r['date'], (r.get('start') or '20:55').zfill(5)))
    return rows


def resolve_generic(row, templates=None):
    """Resolve a run that uses a non-rerun template: texts come from the row/values; files from the row or,
    when a tape_code is given, from video_locations.csv. {variables} are allowed in texts."""
    templates = templates or load_templates()
    r = {k: (row.get(k) or '') for k in PLAN_FIELDS}
    r['start'] = r['start'] or '20:55'
    r['code'] = r['code'] or be_code(r['date'])
    r['template'] = row.get('template') or 'generic_live'
    warns = []
    vals = dict(row.get('values') or {})
    vals.update({'code': r['code'], 'date': r['date'], 'start': r['start'], 'tape_code': r['tape_code']})
    for k in ('title', 'description', 'scroll_text'):
        r[k] = fmt(r[k] or str(vals.get(k) or ''), vals) if (r[k] or vals.get(k)) else ''
    video = {'path': r['video'], 'location': 'plan/schedule', 'candidates': [], 'warnings': []}
    cover = {'path': r['cover'], 'location': 'plan/schedule', 'candidates': [], 'warnings': []}
    if not r['video'] and re.fullmatch(r'\d{6}', r['tape_code']):
        video = find_media(r['tape_code'], 'video')
    if not r['cover'] and re.fullmatch(r'\d{6}', r['tape_code']):
        cover = find_media(r['tape_code'], 'cover')
    warns += video['warnings'] + cover['warnings']
    r['video_resolved'] = video.get('path') or ''
    r['video_obs'], r['video_obs_map'] = to_obs_path(r['video_resolved'], 'video')
    r['video_obs_how'] = obs_map_info(r['video_resolved'], 'video')['how']
    r['video_location'] = video.get('location') or ''
    r['video_candidates'] = video.get('candidates') or []
    r['cover_resolved'] = cover.get('path') or ''
    r['cover_obs'], r['cover_obs_map'] = to_obs_path(r['cover_resolved'], 'cover')
    r['cover_obs_how'] = obs_map_info(r['cover_resolved'], 'cover')['how']
    r['cover_location'] = cover.get('location') or ''
    r['cover_candidates'] = cover.get('candidates') or []
    r['obs_target'] = obs_target_kind()
    r['length_hm'] = ''
    share = templates.get('share_generic') or '{title}\n\nFACEBOOK\n{fb_link}\n\nYOUTUBE (ช่องหลัก)\n{yt_main_link}\n\nYOUTUBE (ช่องที่สอง)\n{yt_second_link}\n'
    r['cover_text'] = fmt(r['cover_text'] or str(vals.get('cover_text') or ''), dict(vals, title=r['title']))
    share = r['share_text'] or vals.get('share_text') or share
    r['share_template'] = fmt(share, dict(vals, title=r['title'], description=r['description'], fb_link='{fb_link}',
                                          yt_main_link='{yt_main_link}', yt_second_link='{yt_second_link}'))
    try:
        r['play_limit_s'] = int(float(r.get('play_limit_s') or vals.get('play_limit_s') or 0))
    except ValueError:
        r['play_limit_s'] = 0
    r['restore_obs_b'] = _truthy(r.get('restore_obs') or vals.get('restore_obs'))
    r['enabled_b'] = _truthy(r['enabled'])
    r['dry_run_b'] = _truthy(r['dry_run'], True)
    if not r['title']:
        warns.append('no title')
    r['values'] = vals
    r['warnings'] = warns
    return r


def resolve_any(row):
    tpl = row.get('template') or default_template()
    try:
        import flow
        builtin = flow.load_template(tpl).get('engine') == 'builtin'
    except Exception:
        builtin = tpl == 'rerun'
    res = resolve_night(row) if builtin else resolve_generic(dict(row, template=tpl))
    res['template'] = tpl
    res['engine'] = 'builtin' if builtin else 'flow'
    return res


def tape_values(code, tape_code, cat, video_path='', templates=None):
    """Template variables for one tape (catalog row + video file name). Used by resolve_night and the
    text-template editor so both give the same text."""
    templates = templates or load_templates()

    def fix(s):
        for a, b in templates.get('fixes') or []:
            s = s.replace(a, b)
        return s
    cat = cat or {}
    length_src = cat.get('Length') or os.path.basename(video_path or '')
    h, m = length_hm_from(os.path.basename(video_path or '')) if video_path else (None, None)
    if h is None:
        h, m = length_hm_from(length_src)
    length_hm = f'{h}H{m}M' if h else (f'{m}M' if m is not None else '')
    length_th = (f'{h} ชั่วโมง {m}นาที' if h else f'{m}นาที') if m is not None else ''
    date_th = cat.get('Recording date (Thai)') or ''
    return {
        'code': code, 'tape_code': tape_code, 'tape': tape_code, 'topic': fix(cat.get('Short title') or ''),
        'date_th': date_th, 'day_th': (date_th.split('ที่')[0].strip() if date_th else ''),
        'type_th': fix(cat.get('Type') or ''), 'length_hm': length_hm, 'length_th': length_th,
        'duration': length_hm, 'body': fix((cat.get('Description') or '').strip()),
        'desc_footer': templates.get('desc_footer', ''),
        'fb_link': '{fb_link}', 'yt_main_link': '{yt_main_link}', 'yt_second_link': '{yt_second_link}',
    }


def render_texts(live_code, tape_code, cat, video_path='', templates=None):
    """Title / description / scroll text exactly as resolve_night builds them for a tape row `cat`
    (used by the tape-database editor's live preview; tests assert it equals resolve_night)."""
    templates = templates or load_templates()
    vals = tape_values(live_code, tape_code, cat, video_path, templates)
    title = fmt(templates['title'], vals).strip()
    tpl = templates['description'] if vals['body'] else templates['description_generated']
    desc = (fmt(tpl, vals).strip() + templates.get('desc_extra', '')).strip()
    dfp = first_para(desc)
    vals['desc_first_para'] = dfp
    vals['desc_first_para_nocode'] = re.sub(r'^RERUN\d{6}\s*', '', dfp)
    scroll = fmt(templates['scroll_text'], vals).strip()
    return {'title': title, 'description': desc, 'scroll_text': scroll, 'length_hm': vals['length_hm'], 'length_th': vals['length_th'],
            'first_para': dfp, 'used_generated_description': not vals['body']}


def resolve_night(row, catalog=None, templates=None, search=True):
    """Fill empty fields from catalog + templates + location search. Filled CSV fields win."""
    templates = templates or load_templates()
    if catalog is None:
        catalog, _ = load_catalog()
    r = {k: (row.get(k) or '') for k in PLAN_FIELDS}
    r['start'] = r['start'] or '20:55'
    r['code'] = r['code'] or be_code(r['date'])
    warns = []
    cat = catalog.get(r['tape_code'], {})
    if not cat:
        warns.append(f"tape {r['tape_code']} not in catalog")

    def fix(s):
        for a, b in templates.get('fixes') or []:
            s = s.replace(a, b)
        return s

    video = {'path': r['video'], 'location': 'plan.csv (override)', 'warnings': [], 'candidates': []}
    if r['video'] and not os.path.isfile(r['video']):
        video['warnings'].append('plan video path does not exist on this host: ' + r['video'])
    if not r['video'] and search:
        video = find_media(r['tape_code'], 'video')
    cover = {'path': r['cover'], 'location': 'plan.csv (override)', 'warnings': [], 'candidates': []}
    if r['cover'] and not os.path.isfile(r['cover']):
        cover['warnings'].append('plan cover path does not exist on this host: ' + r['cover'])
    if not r['cover'] and search:
        cover = find_media(r['tape_code'], 'cover')
    warns += video['warnings'] + cover['warnings']

    vals = tape_values(r['code'], r['tape_code'], cat, video.get('path') or '', templates)
    length_hm = vals['length_hm']
    if not r['title']:
        r['title'] = fmt(templates['title'], vals).strip()
    if not r['description']:
        tpl = templates['description'] if vals['body'] else templates['description_generated']
        r['description'] = (fmt(tpl, vals).strip() + templates.get('desc_extra', '')).strip()
    dfp = first_para(r['description'])
    vals['desc_first_para'] = dfp
    vals['desc_first_para_nocode'] = re.sub(r'^RERUN\d{6}\s*', '', dfp)
    if not r['scroll_text']:
        r['scroll_text'] = fmt(templates['scroll_text'], vals).strip()
    vals.update(title=r['title'], description=r['description'], scroll_text=r['scroll_text'])
    r['cover_text'] = fmt(r['cover_text'] or templates.get('cover_text') or '', vals).strip()
    r['video_resolved'] = video.get('path') or ''
    r['video_obs'], r['video_obs_map'] = to_obs_path(r['video_resolved'], 'video')
    r['video_obs_how'] = obs_map_info(r['video_resolved'], 'video')['how']
    r['video_location'] = video.get('location') or ''
    r['video_candidates'] = video.get('candidates') or []
    r['cover_resolved'] = cover.get('path') or ''
    r['cover_obs'], r['cover_obs_map'] = to_obs_path(r['cover_resolved'], 'cover')
    r['cover_obs_how'] = obs_map_info(r['cover_resolved'], 'cover')['how']
    r['obs_target'] = obs_target_kind()
    r['cover_location'] = cover.get('location') or ''
    r['cover_candidates'] = cover.get('candidates') or []
    r['length_hm'] = length_hm
    r['share_template'] = fmt(r['share_text'] or templates['share'], vals)
    if r['share_text'] and not first_para(r['share_template']).startswith('RERUN' + r['code']):
        warns.append('share text does not start with RERUN' + r['code'])
    try:
        r['play_limit_s'] = int(float(r.get('play_limit_s') or 0))
    except ValueError:
        r['play_limit_s'] = 0
        warns.append('play_limit_s is not a number; ignored')
    r['restore_obs_b'] = _truthy(r.get('restore_obs'))
    if r['start'] not in ('20:55', '20:25'):
        warns.append(f"non-standard start {r['start']} (test night?)")
    r['enabled_b'] = _truthy(r['enabled'])
    r['dry_run_b'] = _truthy(r['dry_run'], True)
    # proofreading rules (user prefix rule 23 Nov 2026)
    if not r['title'].startswith('RERUN' + r['code']):
        warns.append('title does not start with RERUN' + r['code'])
    if not r['description'].startswith('RERUN' + r['code']):
        warns.append('description does not start with RERUN' + r['code'])
    if not r['scroll_text'].startswith('เทปบันทึก'):
        warns.append('scroll text must start with เทปบันทึก')
    if 'RERUN' in r['scroll_text']:
        warns.append('scroll text must not contain RERUN code')
    if '  ' in dfp:
        warns.append('double spaces in first paragraph (proofread; kept as in catalog)')
    if '{' in r['title'] + r['description'] + r['scroll_text']:
        warns.append('unfilled {placeholder} in texts')
    r['warnings'] = warns
    return r


def render_share(resolved, links, templates=None, chan=None):
    templates = templates or load_templates()
    miss = templates.get('missing_link', '(ลิงก์ยังไม่มา)')
    chan = chan or {'fb': 10000003, 'yt_main': 10000001, 'yt_second': 10000002}
    g = lambda k: links.get(str(chan[k])) or miss
    return (resolved['share_template'].replace('{fb_link}', g('fb'))
            .replace('{yt_main_link}', g('yt_main')).replace('{yt_second_link}', g('yt_second')))
