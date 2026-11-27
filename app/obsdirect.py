"""v3.9 OBS-direct mode (no Restream): destinations registry, OBS-side control (built-in single stream / Aitum Multistream websocket vendor /
obs-multi-rtmp sync-start), per-destination status, and the per-night platform preparation used by the dest_* flow steps.

Never edits any OBS/plugin config file (obs-multi-rtmp.json is only READ, keys are dropped on read). Secrets: secretstore only; this module
never logs or returns a stream key."""
import json, os, re, sys, time, threading
from pathlib import Path
import common, secretstore, ytapi, fbapi, tiktok
from common import log, atomic_write, read_json
from platutil import PlatformError, cfg_direct

PLATFORMS = {'youtube': 'YouTube', 'facebook': 'Facebook (เพจ)', 'tiktok': 'TikTok', 'custom': 'อื่น ๆ (RTMP เอง)'}
MODES = {'builtin': 'OBS สตรีมในตัว (1 ปลายทาง)', 'aitum': 'Aitum Multistream (หลายช่อง, สั่งรายช่อง)',
         'multi_rtmp_sync': 'obs-multi-rtmp แบบ sync-start (หลายช่อง, เริ่ม/หยุดพร้อมสตรีมหลัก)'}
ID_RE = re.compile(r'^[a-z0-9][a-z0-9_\-]{0,30}$')
AITUM = 'aitum-multistream'


class DirectError(Exception):
    def __init__(self, msg, th=None):
        super().__init__(msg); self.th = th or msg


# ------------------------------------------------------------------ registry (no secrets)
def _path():
    return common.DATA / 'destinations.json'


def load():
    return (read_json(_path(), {}) or {}).get('destinations') or []


def save(lst):
    out, seen = [], set()
    for d in lst:
        i = str(d.get('id') or '').strip().lower()
        if not ID_RE.match(i) or i in seen:
            raise DirectError('bad id', f'รหัสปลายทาง “{i}” ไม่ถูกต้องหรือซ้ำ (a-z 0-9 _ - ไม่เกิน 31 ตัว)')
        seen.add(i)
        pl = d.get('platform') or 'custom'
        if pl not in PLATFORMS:
            raise DirectError('bad platform', f'แพลตฟอร์ม {pl} ไม่รู้จัก')
        out.append({'id': i, 'label': str(d.get('label') or i)[:60], 'platform': pl, 'target': str(d.get('target') or '')[:80],
                    'enabled': bool(d.get('enabled', True)), 'link': str(d.get('link') or '')[:300], 'role': str(d.get('role') or '')[:40],
                    'note': str(d.get('note') or '')[:200]})
    atomic_write(_path(), json.dumps({'destinations': out}, ensure_ascii=False, indent=1), 0o600)
    return out


def enabled():
    return [d for d in load() if d.get('enabled')]


def mode():
    m = cfg_direct().get('multi', 'builtin')
    return m if m in MODES else 'builtin'


def is_direct_cfg():
    return cfg_direct().get('provider') == 'obs_direct'


def role_of(d, lst=None):
    if d.get('role'):
        return d['role']
    lst = lst if lst is not None else enabled()
    if d['platform'] == 'facebook':
        return 'fb'
    if d['platform'] == 'youtube':
        ys = [x['id'] for x in lst if x['platform'] == 'youtube']
        return ['yt_main', 'yt_second'][ys.index(d['id'])] if d['id'] in ys[:2] else ''
    return ''


# ------------------------------------------------------------------ static plan issues (shown in settings + dest_ready)
def plan_issues():
    errs, warns = [], []
    cfg = cfg_direct(); md = mode(); ds = enabled(); fbm = (cfg.get('facebook') or {}).get('key_mode', 'api')
    if not ds:
        errs.append('ยังไม่มีปลายทางที่เปิดใช้ (เพิ่มในหน้าตั้งค่า → โหมดสตรีม)')
    if md == 'builtin' and len(ds) > 1:
        errs.append('โหมด “OBS สตรีมในตัว” ส่งได้ 1 ปลายทางเท่านั้น — เหลือ 1 ปลายทางหรือเปลี่ยนเป็น Aitum / obs-multi-rtmp')
    if md == 'aitum':
        for d in ds:
            if not d['target'] and d['platform'] != 'tiktok':
                errs.append(f'ปลายทาง {d["label"]}: ต้องใส่ “ชื่อเอาต์พุตใน Aitum” ให้ตรงกับที่ตั้งในปลั๊กอิน')
    for d in ds:
        if d['platform'] == 'facebook' and fbm == 'api' and md != 'builtin':
            errs.append(f'Facebook ({d["label"]}) แบบ api สร้างคีย์ใหม่ทุกไลฟ์ — ผลักเข้า OBS ได้เฉพาะโหมด “OBS สตรีมในตัว”. '
                        'โหมดปลั๊กอินให้ใช้ key_mode = persistent (คีย์ถาวรของเพจที่ใส่ในปลั๊กอินเอง)')
        if d['platform'] == 'tiktok' and not (cfg.get('tiktok') or {}).get('approved'):
            warns.append(f'TikTok ({d["label"]}): ยังไม่ได้รับอนุมัติให้สตรีมจากซอฟต์แวร์ — แอปจะข้ามปลายทางนี้')
        if d['platform'] == 'tiktok' and md != 'builtin':
            warns.append(f'TikTok ({d["label"]}): คีย์ใช้ได้ไม่กี่ชั่วโมง ต้องวางคีย์ในปลั๊กอินด้วยมือก่อนไลฟ์ทุกครั้ง')
    if md == 'multi_rtmp_sync':
        warns.append('obs-multi-rtmp แบบ sync-start: สั่งเริ่ม/หยุดรายช่องไม่ได้ (ทุกช่องเริ่ม-หยุดพร้อมสตรีมหลัก) และอ่านสถานะรายช่องไม่ได้ผ่าน websocket')
    return {'errors': errs, 'warnings': warns}


# ------------------------------------------------------------------ OBS-side helpers
def obs_config_root():
    e = os.environ.get('RERUN_OBS_CONFIG_DIR')
    if e:
        return Path(e)
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/obs-studio'
    if os.name == 'nt':
        return Path(os.environ.get('APPDATA', '')) / 'obs-studio'
    return Path.home() / '.config/obs-studio'


def multi_rtmp_read(obs):
    """READ-ONLY: [{name, protocol, sync_start}] from the active profile's obs-multi-rtmp.json (keys dropped), or None if unreadable
    (OBS on another machine / plugin absent)."""
    import catalog
    if catalog.obs_is_remote():
        return None
    try:
        prof = (obs.call('GetProfileList') or {}).get('currentProfileName')
    except Exception:
        prof = None
    if not prof:
        return None
    p = obs_config_root() / 'basic' / 'profiles' / prof / 'obs-multi-rtmp.json'
    j = read_json(p, None)
    if not isinstance(j, dict):
        return None
    return [{'name': t.get('name'), 'protocol': t.get('protocol', 'RTMP'), 'sync_start': bool(t.get('sync-start')), 'sync_stop': bool(t.get('sync-stop', t.get('sync-start')))}
            for t in j.get('targets') or [] if isinstance(t, dict)]


class Direct:
    def __init__(self, engine):
        self.e = engine
        self._prev = {}            # key -> (ts, bytes) for bitrate
        self.dstat = {}
        self.dstat_at = 0

    @property
    def obs(self):
        return self.e.obs

    # ---- vendor requests
    def vendor(self, vendor, req, data=None):
        r = self.obs.call('CallVendorRequest', {'vendorName': vendor, 'requestType': req, 'requestData': data or {}})
        r = r or {}
        return r.get('responseData', r) if isinstance(r, dict) else {}

    def aitum_outputs(self):
        """[{'name','active'(bool|None)}] from get_outputs. The reply shape is not documented -> parsed leniently; active None = not reported."""
        r = self.vendor(AITUM, 'get_outputs')
        items = r.get('outputs') if isinstance(r, dict) else r
        if items is None and isinstance(r, dict):
            items = [v if isinstance(v, dict) else {'name': k} for k, v in r.items() if k not in ('success', 'error')]
        out = []
        for it in items or []:
            if isinstance(it, str):
                out.append({'name': it, 'active': None}); continue
            if not isinstance(it, dict):
                continue
            a = None
            for k in ('active', 'running', 'streaming', 'started'):
                if isinstance(it.get(k), bool):
                    a = it[k]; break
            out.append({'name': it.get('name'), 'active': a})
        return out

    def probe(self):
        md = mode(); res = {'mode': md, 'ok': True, 'th': '', 'targets': [], 'notes': []}
        try:
            if md == 'aitum':
                v = self.vendor(AITUM, 'version')
                res['version'] = (v or {}).get('version') if isinstance(v, dict) else None
                res['targets'] = [o['name'] for o in self.aitum_outputs()]
                res['th'] = f'พบปลั๊กอิน Aitum Multistream ({len(res["targets"])} เอาต์พุต)'
            elif md == 'multi_rtmp_sync':
                t = multi_rtmp_read(self.obs)
                if t is None:
                    res['notes'].append('อ่านไฟล์ตั้งค่า obs-multi-rtmp ไม่ได้ (OBS อยู่คนละเครื่อง/ยังไม่มีปลั๊กอิน) — ตรวจเองว่าเปิด sync-start ทุกเป้าหมาย')
                    res['th'] = 'ไม่สามารถตรวจปลั๊กอิน obs-multi-rtmp ได้ (ไม่มี websocket)'
                else:
                    res['targets'] = [x['name'] for x in t]
                    bad = [x['name'] for x in t if not x['sync_start']]
                    if bad:
                        res['ok'] = False
                    res['th'] = f'obs-multi-rtmp: {len(t)} เป้าหมาย' + (f' · ยังไม่เปิด sync-start: {", ".join(bad)}' if bad else ' · sync-start เปิดครบ')
            else:
                self.obs.call('GetStreamServiceSettings')
                res['th'] = 'OBS สตรีมในตัวพร้อม'
        except Exception as x:
            res['ok'] = False
            res['th'] = f'คุยกับปลั๊กอิน/OBS ไม่ได้ ({type(x).__name__}: {str(x)[:80]}) — ติดตั้ง/เปิดปลั๊กอินและ WebSocket แล้วหรือยัง?'
        return res

    def set_service(self, server, key):
        self.obs.call('SetStreamServiceSettings', {'streamServiceType': 'rtmp_custom', 'streamServiceSettings': {'server': server, 'key': key, 'use_auth': False}})

    # ---- status
    def main_status(self):
        r = self.obs.call('GetStreamStatus') or {}
        now = time.time(); b = r.get('outputBytes')
        kbps = None
        if isinstance(b, (int, float)):
            pv = self._prev.get('main')
            if pv and now > pv[0] and b >= pv[1]:
                kbps = round((b - pv[1]) * 8 / 1000 / (now - pv[0]))
            self._prev['main'] = (now, b)
        tot = r.get('outputTotalFrames') or 0; sk = r.get('outputSkippedFrames') or 0
        return {'active': bool(r.get('outputActive')), 'reconnecting': bool(r.get('outputReconnecting')), 'duration_s': round((r.get('outputDuration') or 0) / 1000),
                'congestion': r.get('outputCongestion'), 'bitrate_kbps': kbps, 'dropped': sk, 'total': tot,
                'dropped_pct': round(100.0 * sk / tot, 2) if tot else 0.0}

    def _target_status(self, name):
        """GetOutputStatus(outputName) for a plugin output - works only if OBS exposes the plugin's outputs (UNVERIFIED on real OBS)."""
        try:
            r = self.obs.call('GetOutputStatus', {'outputName': name}) or {}
        except Exception:
            return None
        if 'outputActive' not in r:
            return None
        now = time.time(); b = r.get('outputBytes'); kbps = None
        pv = self._prev.get(name)
        if isinstance(b, (int, float)):
            if pv and now > pv[0] and b >= pv[1]:
                kbps = round((b - pv[1]) * 8 / 1000 / (now - pv[0]))
            self._prev[name] = (now, b)
        tot = r.get('outputTotalFrames') or 0; sk = r.get('outputSkippedFrames') or 0
        return {'active': bool(r['outputActive']), 'reconnecting': bool(r.get('outputReconnecting')), 'bitrate_kbps': kbps, 'dropped': sk,
                'dropped_pct': round(100.0 * sk / tot, 2) if tot else 0.0}

    def status(self, night=None):
        """Unified, secret-free status: {provider, mode, main, destinations[...]}. Never raises."""
        md = mode(); out = {'provider': 'obs_direct' if (is_direct_cfg() or (night or {}).get('direct') is not None) else 'restream', 'mode': md,
                            'mode_th': MODES[md], 'destinations': [], 'at': common.iso()}
        try:
            main = self.main_status()
        except Exception as x:
            out['main'] = {'error': f'{type(x).__name__}'}
            out['error_th'] = 'อ่านสถานะจาก OBS ไม่ได้ (OBS/WebSocket ไม่พร้อม)'
            return out
        out['main'] = main
        ds = enabled()
        plug = {}
        aitum_err = None
        if md == 'aitum':
            try:
                plug = {o['name']: o for o in self.aitum_outputs()}
            except Exception as x:
                aitum_err = type(x).__name__
        prog = (night or {}).get('direct') or {}
        for d in ds:
            row = {'id': d['id'], 'label': d['label'], 'platform': d['platform'], 'platform_th': PLATFORMS[d['platform']], 'state': 'unknown', 'state_th': '',
                   'bitrate_kbps': None, 'dropped': None, 'dropped_pct': None, 'reconnecting': False, 'link': (prog.get(d['id']) or {}).get('watch') or
                   (prog.get(d['id']) or {}).get('permalink') or d.get('link') or '', 'note': ''}
            if d['platform'] == 'tiktok' and not (cfg_direct().get('tiktok') or {}).get('approved'):
                row.update(state='skipped', state_th='ข้าม (TikTok ยังไม่อนุมัติ)')
            elif md in ('builtin', 'multi_rtmp_sync'):
                if main['reconnecting']:
                    row.update(state='reconnecting', state_th='กำลังเชื่อมต่อใหม่', reconnecting=True)
                elif main['active']:
                    row.update(state='live', state_th='กำลังส่ง', bitrate_kbps=main['bitrate_kbps'], dropped=main['dropped'], dropped_pct=main['dropped_pct'])
                else:
                    row.update(state='stopped', state_th='หยุด')
                if md == 'multi_rtmp_sync':
                    row['note'] = 'ตามสตรีมหลัก (อ่านรายช่องไม่ได้)'
            else:   # aitum
                o = plug.get(d['target'])
                ts = self._target_status(d['target']) if o is not None else None
                if aitum_err:
                    row.update(state='unknown', state_th='อ่านจาก Aitum ไม่ได้', note=aitum_err)
                elif o is None:
                    row.update(state='missing', state_th='ไม่พบเอาต์พุตชื่อนี้ใน Aitum')
                elif ts is not None:
                    row.update(state='reconnecting' if ts['reconnecting'] else ('live' if ts['active'] else 'stopped'),
                               state_th='กำลังเชื่อมต่อใหม่' if ts['reconnecting'] else ('กำลังส่ง' if ts['active'] else 'หยุด'),
                               bitrate_kbps=ts['bitrate_kbps'], dropped=ts['dropped'], dropped_pct=ts['dropped_pct'], reconnecting=ts['reconnecting'])
                elif o.get('active') is not None:
                    row.update(state='live' if o['active'] else 'stopped', state_th='กำลังส่ง' if o['active'] else 'หยุด', note='จาก get_outputs (ไม่มีบิตเรตรายช่อง)')
                else:
                    sent = (prog.get(d['id']) or {}).get('sent')
                    row.update(state='sent' if sent else 'unknown', state_th='สั่งเริ่มแล้ว (ยืนยันไม่ได้)' if sent else 'ไม่ทราบสถานะ',
                               note='ปลั๊กอินไม่ส่งสถานะรายช่อง')
            pp = prog.get(d['id']) or {}
            if (night or {}).get('direct') is not None and ((d['platform'] == 'youtube' and not pp.get('broadcast_id')) or
                                                           (d['platform'] == 'facebook' and (cfg_direct().get('facebook') or {}).get('key_mode', 'api') == 'api' and not pp.get('live_id'))):
                row['note'] = ((row['note'] + ' · ') if row['note'] else '') + 'ยังไม่ได้สร้างไลฟ์บนแพลตฟอร์ม (เตรียมไม่สำเร็จ — ดูคำเตือนของคืนนี้)'
            out['destinations'].append(row)
        self.dstat, self.dstat_at = out, time.time()
        return out

    # ---- plugin start/stop (aitum only)
    def _aitum_cmd(self, req, target):
        r = self.vendor(AITUM, req, {'name': target})
        if isinstance(r, dict) and (r.get('success') is False or r.get('error')):
            raise DirectError(f'{req} {target}: {r.get("error")}', f'Aitum ตอบ error สำหรับ “{target}”: {str(r.get("error"))[:80]}')

    # ---- readiness (preflight)
    def ready(self, n=None):
        checks, warns, fails = {}, [], []
        pi = plan_issues()
        for x in pi['errors']:
            fails.append('plan'); warns.append(x)
        warns += pi['warnings']
        pr = self.probe(); checks['plugin'] = pr['ok']
        if not pr['ok']:
            fails.append('plugin')
        if not pr['ok']:
            warns.append(pr['th'])
        for d in enabled():
            ok = None
            try:
                if d['platform'] == 'youtube':
                    if not ytapi.connected():
                        raise PlatformError('x', 'YouTube ยังไม่ได้เชื่อมบัญชี')
                    ytapi.channel_info(); ok = True
                elif d['platform'] == 'facebook':
                    if not fbapi.connected():
                        raise PlatformError('x', 'Facebook ยังไม่ได้เชื่อมเพจ')
                    fbapi.graph('GET', '/' + fbapi.page_id(), {'fields': 'id'}); ok = True
                elif d['platform'] == 'tiktok':
                    if (cfg_direct().get('tiktok') or {}).get('approved'):
                        ks = tiktok.key_state()
                        ok = bool(ks.get('present') and not ks.get('expired'))
                        if not ok:
                            warns.append('TikTok: ' + ks['th'])
                    else:
                        ok = None
            except PlatformError as e:
                ok = False; warns.append(f'{d["label"]}: {e.th}')
            if mode() == 'aitum' and pr['ok'] and pr.get('targets') is not None and d['target'] and ok is not False \
                    and not (d['platform'] == 'tiktok' and not (cfg_direct().get('tiktok') or {}).get('approved')) and d['target'] not in pr['targets']:
                ok = False
                warns.append(f'{d["label"]}: ไม่พบเอาต์พุตชื่อ “{d["target"]}” ใน Aitum (มี: {", ".join(pr["targets"]) or "ไม่มี"})')
            checks['dest_' + d['id']] = ok
            if ok is False:
                fails.append('dest_' + d['id'])
        return {'checks': checks, 'fails': sorted(set(fails)), 'warnings': warns, 'plugin_th': pr['th']}

    # ------------------------------------------------------------------ per-night actions (flow steps)
    def _res(self, n):
        return n.get('resolved') or {}

    def prepare(self, n, dry):
        """dest_prepare: platform side (broadcast/live video, texts, cover, key) + push the key to OBS in builtin mode."""
        res = self._res(n); md = mode(); cfg = cfg_direct()
        prog = n.setdefault('direct', {}); out = {}
        title, desc = res.get('title', ''), res.get('description', '')
        cover = res.get('cover_resolved') or ''
        for d in enabled():
            p = prog.setdefault(d['id'], {}); r = 'ok'
            try:
                if d['platform'] == 'youtube':
                    if dry:
                        r = 'DRY would create broadcast + bind reusable key + thumbnail'
                    else:
                        ytapi.prepare(title, desc, n['T'], cover, p)
                        if md == 'builtin':
                            s = ytapi.ensure_stream(); self.set_service(s['server'], s['key']); p['pushed'] = True
                        r = 'ok' + (f' (cover: {p.get("thumb")})' if p.get('thumb') not in (None, 'ok') else '')
                elif d['platform'] == 'facebook':
                    if (cfg.get('facebook') or {}).get('key_mode', 'api') == 'persistent':
                        r = 'รอหลังเริ่มสตรีม (คีย์ถาวร: ตั้งชื่อ/อ่านลิงก์หลังขึ้นไลฟ์)'
                    elif md != 'builtin':
                        raise DirectError('fb api needs builtin', 'Facebook แบบ api ใช้ได้เฉพาะโหมด OBS สตรีมในตัว')
                    elif dry:
                        r = 'DRY would create live video (UNPUBLISHED) + push key to OBS'
                    else:
                        _, creds = fbapi.create_live(title, desc, p)
                        if not creds and not p.get('pushed'):       # retry after a partial failure: the key is read again from the live video
                            creds = fbapi.stream_creds(p['live_id'])
                        if creds:
                            self.set_service(creds['server'], creds['key']); p['pushed'] = True
                        if cover and p.get('video_id') and not p.get('thumb'):
                            try:
                                p['thumb'] = fbapi.set_thumbnail(p['video_id'], cover)
                            except PlatformError as e:
                                p['thumb'] = 'best-effort failed: ' + e.th[:80]
                        r = 'ok' + (f' (cover: {p.get("thumb")})' if p.get('thumb') not in (None, 'ok') else '')
                elif d['platform'] == 'tiktok':
                    if not cfg.get('tiktok', {}).get('approved'):
                        r = 'skipped: TikTok not approved for software streaming'
                    else:
                        srv, key = tiktok.creds()
                        if md == 'builtin' and srv and not dry:
                            self.set_service(srv, key); p['pushed'] = True; r = 'ok (key pushed to OBS)'
                        elif not srv:
                            r = 'manual: no valid TikTok key pasted yet'
                        else:
                            r = 'manual: paste the key in the plugin by hand' if md != 'builtin' else 'DRY would push key'
                else:
                    r = 'nothing to prepare (custom RTMP: key lives in OBS/plugin)'
            except (PlatformError, DirectError) as e:
                r = 'ERROR: ' + (getattr(e, 'th', None) or str(e))[:140]
            p['prepare'] = r; out[d['id']] = r
        return out

    def start(self, n, dry, started_ts, wait_s=0):
        """dest_start: start plugin outputs (Aitum) once, wait until every destination reports running (or give a clear warning).
        Returns ('done'|'retry', info)."""
        md = mode(); prog = n.setdefault('direct', {}); res = self._res(n)
        if dry:
            return 'done', {'dry': True}
        try:
            main = self.main_status()
        except Exception:
            return 'retry', {'why': 'obs'}
        if not main['active']:
            return 'retry', {'why': 'main stream not active yet'}
        ds = [d for d in enabled() if not (d['platform'] == 'tiktok' and not (cfg_direct().get('tiktok') or {}).get('approved'))]
        if md == 'aitum':
            for d in ds:
                p = prog.setdefault(d['id'], {})
                if d['target'] and not p.get('sent'):
                    try:
                        self._aitum_cmd('start_output', d['target']); p['sent'] = common.iso()
                    except Exception as x:
                        p['sent_error'] = str(x)[:100]
        self._golive(n, ds)
        st = self.status(n)
        rows = [r for r in st['destinations'] if r['state'] != 'skipped']
        waited = time.time() - started_ts
        pending = [r for r in rows if r['state'] not in ('live', 'sent', 'unknown')]
        if not pending or waited > float(wait_s or cfg_direct().get('wait_start_s') or 90):
            return 'done', {'rows': {r['id']: r['state'] for r in rows}, 'late': bool(pending)}
        return 'retry', {'rows': {r['id']: r['state'] for r in rows}}

    def _golive(self, n, ds=None):
        """Platform go-live (best effort, idempotent; called from dest_start and again from dest_links until each platform shows live)."""
        prog = n.setdefault('direct', {}); res = self._res(n)
        ds = ds if ds is not None else [d for d in enabled() if not (d['platform'] == 'tiktok' and not (cfg_direct().get('tiktok') or {}).get('approved'))]
        for d in ds:
            p = prog.setdefault(d['id'], {})
            if p.get('live') or d['platform'] not in ('youtube', 'facebook') or time.time() - p.get('_try', 0) < 8:
                continue                      # throttle: at most one platform poll per destination every 8 s
            p['_try'] = time.time()
            try:
                if d['platform'] == 'youtube' and p.get('broadcast_id') and not p.get('live'):
                    lc = ytapi.go_live(p['broadcast_id']); p['life'] = lc
                    if lc in ('live', 'liveStarting'):
                        p['live'] = lc
                elif d['platform'] == 'facebook' and not p.get('live'):
                    if (cfg_direct().get('facebook') or {}).get('key_mode', 'api') == 'persistent':
                        a = fbapi.adopt_live(res.get('title', ''), res.get('description', ''), p)
                        if a:
                            p['live'] = 'adopted'
                    elif p.get('live_id'):
                        p['live'] = fbapi.go_live(p['live_id']) or 'ok'
                        p.update({k: v for k, v in fbapi.live_info(p['live_id']).items() if k == 'permalink'})
            except PlatformError as e:
                p['live_error'] = e.th[:100]

    def stop(self, n, dry):
        """dest_stop: stop plugin outputs (Aitum, each target) and confirm. builtin/sync have nothing per-target (the main stream stops later)."""
        md = mode(); prog = n.setdefault('direct', {})
        if dry or md != 'aitum':
            return 'done', {}
        todo = []
        for d in enabled():
            if d['target']:
                try:
                    st = {r['id']: r for r in self.status(n)['destinations']}.get(d['id'], {})
                    if st.get('state') in ('live', 'reconnecting', 'sent', 'unknown'):
                        self._aitum_cmd('stop_output', d['target']); prog.setdefault(d['id'], {})['stopped_sent'] = common.iso()
                except Exception as x:
                    todo.append(d['id'])
        time.sleep(1)
        rows = self.status(n)['destinations']
        bad = [r['id'] for r in rows if r['state'] in ('live', 'reconnecting')]
        if bad:
            return 'retry', {'still_on': bad}
        return 'done', {'unconfirmed': [r['id'] for r in rows if r['state'] in ('sent', 'unknown')]}

    def recheck(self, n, dry, tries):
        """dest_recheck: main + plugin outputs really stopped, then finish the platform side (YouTube complete / Facebook end)."""
        if dry:
            return 'done', {}
        prog = n.setdefault('direct', {}); info = {}
        main = self.main_status()
        if main['active']:
            self.obs.stop_stream(); info['main'] = 'stopped again'
            return ('retry' if tries <= 12 else 'failed'), info
        st = self.status(n)
        on = [r['id'] for r in st['destinations'] if r['state'] in ('live', 'reconnecting')]
        if on and mode() == 'aitum':
            for d in enabled():
                if d['id'] in on and d['target']:
                    try:
                        self._aitum_cmd('stop_output', d['target'])
                    except Exception:
                        pass
            return ('retry' if tries <= 12 else 'failed'), {'still_on': on}
        for d in enabled():
            p = prog.get(d['id']) or {}
            try:
                if d['platform'] == 'youtube' and p.get('broadcast_id') and not p.get('finished'):
                    p['finished'] = ytapi.finish(p['broadcast_id'])
                elif d['platform'] == 'facebook' and p.get('live_id') and not p.get('finished'):
                    p['finished'] = fbapi.end_live(p['live_id'])
            except PlatformError as e:
                p['finish_error'] = e.th[:100]; info.setdefault('finish_errors', []).append(d['id'])
        try:
            if secretstore.meta('tiktok_key').get('present'):
                tiktok.clear_key(); info['tiktok_key'] = 'cleared'      # the short-lived TikTok key is wiped after every live
        except Exception:
            pass
        return 'done', info

    def links(self, n):
        """dest_links: {dest_id: url} for destinations that have a link; refreshes Facebook permalink."""
        prog = n.setdefault('direct', {}); links = {}
        try:
            main_on = self.main_status()['active']
        except Exception:
            main_on = False
        if main_on:
            self._golive(n)
        for d in enabled():
            p = prog.setdefault(d['id'], {})
            if d['platform'] == 'facebook' and p.get('live_id') and not p.get('permalink'):
                try:
                    p['permalink'] = fbapi.live_info(p['live_id']).get('permalink')
                except PlatformError:
                    pass
            u = p.get('watch') or p.get('permalink') or d.get('link') or ''
            if u:
                links[d['id']] = u
        return links

    def share_text(self, n, links):
        """Share text from the plan's share_template; {fb_link}/{yt_*_link} placeholders map through each destination's role."""
        import catalog
        res = self._res(n); tpl = res.get('share_template') or ''
        miss = catalog.load_templates().get('missing_link', '(ลิงก์ยังไม่มา)')
        ds = enabled(); used = set()
        roles = {'{%s_link}' % role_of(d, ds) for d in ds if role_of(d, ds)}
        keep = []                    # drop whole paragraphs of channels this install does not use (e.g. the Facebook block when only YouTube is enabled)
        for para in tpl.split('\n\n'):
            ph = set(re.findall(r'\{(?:fb|yt_[a-z0-9_]+)_link\}', para))
            if ph and not (ph & roles):
                continue
            keep.append(para)
        tpl = '\n\n'.join(keep).strip('\n')
        for d in ds:
            ph = '{%s_link}' % role_of(d, ds) if role_of(d, ds) else ''
            if ph and ph in tpl:
                tpl = tpl.replace(ph, links.get(d['id']) or miss); used.add(d['id'])
        tpl = re.sub(r'\{(?:fb|yt_[a-z0-9_]+)_link\}', miss, tpl)
        extra = [f'{d["label"]}: {links[d["id"]]}' for d in ds if d['id'] in links and d['id'] not in used]
        return tpl + (('\n' + '\n'.join(extra)) if extra else '')
