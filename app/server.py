"""Local HTTP API + GUI (stdlib http.server). Auth: X-API-Key header (or Authorization: Bearer).
The GUI page itself is public; the key is injected only for loopback clients."""
import os, re, threading, json, hmac, secrets, time, urllib.parse, csv, io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import common, catalog, secretstore, ytapi, fbapi, tiktok, obsdirect, platutil, obsprofiles, flow, scenes, schedules, texttpl, rsaccounts, fsbrowse, sshstore, tapedb, factoryreset, obscopy, html as _html
from common import read_text, atomic_write, log, iso

ACTIONS = ('channels_on', 'channels_off', 'collect_links', 'stop', 'preflight', 'obs_setup', 'screenshot',
           'screenshot_image', 'obs_restore', 'token_refresh', 'notify_test', 'start_now')
CONFIG_EDITABLE = ('host_name', 'host_role', 'token_refresher', 'global_dry_run', 'obs', 'restream', 'timing', 'api', 'startup', 'ssh')


def api_key():
    p = common.DATA / 'api_key'
    k = read_text(p).strip()
    if not k:
        k = secrets.token_urlsafe(24)
        atomic_write(p, k + '\n', 0o600)
    return k


class H(BaseHTTPRequestHandler):
    engine = None
    server_version = 'rerun-app/1'

    def log_message(self, fmt, *a):
        pass

    # ---------- helpers
    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body, ensure_ascii=False, indent=1, default=str)
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _loopback(self):
        return self.client_address[0] in ('127.0.0.1', '::1')

    def _authed(self):
        k = self.headers.get('X-API-Key') or ''
        a = self.headers.get('Authorization') or ''
        if a.startswith('Bearer '):
            k = k or a[7:]
        return bool(k) and hmac.compare_digest(k.strip(), api_key())

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(n) if n else b''
        ct = self.headers.get('Content-Type') or ''
        if 'json' in ct or raw[:1] in (b'{', b'['):
            return json.loads(raw.decode('utf-8') or '{}')
        return raw.decode('utf-8-sig')

    def _route(self):
        u = urllib.parse.urlparse(self.path)
        return u.path.rstrip('/') or '/', dict(urllib.parse.parse_qsl(u.query))

    # ---------- GET
    def do_GET(self):
        path, q = self._route()
        E = self.engine
        if path == '/health':
            return self._send(200, {'ok': True, 'at': iso()})
        if path in ('/', '/index.html'):
            html = (common.APP_DIR / 'gui.html').read_text(encoding='utf-8')
            html = html.replace('__API_KEY__', api_key() if self._loopback() else '')
            return self._send(200, html, 'text/html; charset=utf-8')
        if path == '/oauth/restream/callback':        # browser redirect from Restream: no API key; protected by the one-time `state`
            ok, msg, aid = rsaccounts.get().handle_callback(q)
            return self._send(200, self._oauth_page(ok, msg), 'text/html; charset=utf-8')
        if path == '/oauth/youtube/callback':          # v3.9 browser redirect from Google: no API key; one-time `state`
            ok, msg = ytapi.handle_callback(q)
            return self._send(200, self._oauth_page(ok, msg, 'YouTube'), 'text/html; charset=utf-8')
        if not self._authed():
            return self._send(401, {'error': 'missing/invalid X-API-Key'})
        try:
            if path.startswith('/direct/') or path.startswith('/platform/'):
                return self._direct_get(path, q)
            if path.startswith('/restream/'):
                return self._restream_get(path, q)
            if path.startswith('/fs/') or path.startswith('/ssh/'):
                return self._storage(path, q, None, 'GET')
            if path.startswith('/tapedb/'):
                return self._tapedb(path, q, None, 'GET')
            if path == '/factory-reset/plan':
                return self._factory_plan(q)
            if path == '/obs/mapping':
                return self._obs_mapping(q.get('tape', ''))
            if path == '/copies':
                import copylog
                return self._send(200, {'items': copylog.recent(int(q.get('limit') or 100), float(q.get('since') or 0)), 'now': time.time()})
            if path == '/obs/copy/status':
                return self._send(200, obscopy.status())
            if path == '/action-queue':
                n = E.night
                name = q.get('name') or ((n or {}).get('template') or 'rerun')
                with E.lock:
                    nn = json.loads(json.dumps(n)) if n else None
                try:
                    return self._send(200, flow.queue_view(name, nn))
                except (KeyError, ValueError):
                    return self._send(404, {'error': 'template not found', 'error_th': 'ไม่พบเทมเพลตนี้'})
            if path == '/obs/lock':
                return self._send(200, E.obs_lock_status() or {})
            if path == '/status':
                st = E.public_status()
                st['token'] = E.rs.info()
                st['restream_account'] = {'active': rsaccounts.get().active}
                st['notify'] = {'webhook_configured': bool(E.nt.url()), 'secret_configured': bool(E.nt.secret()),
                                'pending': len(E.nt.pending()), 'last': E.nt.last}
                st['plan'] = [self._plan_brief(r) for r in catalog.load_plan()]
                return self._send(200, st)
            if path == '/share':
                code = q.get('code') or (E.night or {}).get('code')
                txt = read_text(common.DATA / f'share_{code}.txt')
                if q.get('format') == 'json':
                    return self._send(200, {'code': code, 'share_text': txt, 'links': (E.night or {}).get('links')})
                return self._send(200 if txt else 404, txt or 'no share text yet', 'text/plain; charset=utf-8')
            if path == '/night':
                return self._send(200, E.night or {})
            if path == '/plan':
                return self._send(200, catalog.load_plan())
            if path == '/plan.csv':
                return self._send(200, catalog.plan_csv(catalog.load_plan()), 'text/csv; charset=utf-8')
            if path == '/plan/preview':
                rows = [r for r in catalog.load_runs() if self._code(r) == q.get('code')]
                if not rows:
                    return self._send(404, {'error': 'code not in plan/schedules'})
                return self._send(200, catalog.resolve_any(rows[0]))
            if path == '/runs':
                return self._send(200, [dict(self._plan_brief(r), template=r.get('template'), schedule_id=r.get('schedule_id'))
                                        for r in catalog.load_runs(int(q.get('days', 14)))])
            if path == '/stream-templates':
                return self._send(200, flow.list_templates())
            if path.startswith('/stream-templates/'):
                t = flow.load_template(path.split('/', 2)[2])
                t['validation'] = flow.validate(t)
                return self._send(200, t)
            if path == '/text-templates':
                return self._send(200, texttpl.list_templates(q.get('field')))
            if path == '/text-templates/variables':
                return self._send(200, texttpl.variables_doc(q.get('date', ''), q.get('tape', '')))
            if path == '/form-options':
                return self._send(200, texttpl.form_options())
            if path == '/action-options':
                return self._send(200, flow.action_options(E.cfg))
            if path.startswith('/text-templates/') and path != '/text-templates/render':
                return self._send(200, texttpl.get_template(path.split('/', 2)[2]))
            if path == '/textdb/search':
                return self._send(200, texttpl.search(q.get('q', ''), int(q.get('limit', 30))))
            if path == '/textdb/tape':
                return self._send(200, texttpl.tape(q.get('code', '')))
            if path == '/textdb/videos':
                return self._send(200, texttpl.videos(q.get('tape', ''), q.get('q', '')))
            if path == '/textdb/local':
                return self._send(200, catalog.load_local_tapes())
            if path == '/step-types':
                return self._send(200, flow.STEP_TYPES)
            if path == '/scenes':
                return self._send(200, scenes.load_all())
            if path == '/schedules':
                return self._send(200, schedules.load())
            if path == '/api-docs':
                return self._send(200, read_text(Path(__file__).parent / 'API.md') or 'see API.md', 'text/markdown; charset=utf-8')
            if path == '/templates':
                return self._send(200, catalog.load_templates())
            if path == '/locations':
                return self._send(200, catalog.location_space())
            if path == '/locations.csv':
                return self._send(200, catalog.locations_csv(catalog.load_locations()), 'text/csv; charset=utf-8')
            if path == '/locations/find':
                t = q.get('tape', '')
                return self._send(200, {'video': catalog.find_media(t, 'video'), 'cover': catalog.find_media(t, 'cover')})
            if path == '/token':
                return self._send(200, dict(E.rs.info(probe=q.get('probe') == '1'), account=rsaccounts.get().active))
            if path == '/config':
                return self._send(200, E.cfg)
            if path == '/obs/profiles':
                return self._send(200, obsprofiles.masked())
            if path == '/log':
                lines = read_text(common.DATA / 'engine.log').splitlines()[-int(q.get('n', 200)):]
                return self._send(200, '\n'.join(lines), 'text/plain; charset=utf-8')
            return self._send(404, {'error': 'not found'})
        except Exception as e:
            return self._send(500, {'error': f'{type(e).__name__}: {str(e)[:300]}'})

    @staticmethod
    def _oauth_page(ok, msg, what='Restream'):
        col = '#0a7d33' if ok else '#b3261e'
        return ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
                '<title>เชื่อมต่อ ' + what + '</title><body style="font-family:system-ui,sans-serif;max-width:560px;margin:60px auto;padding:0 16px">'
                f'<h2 style="color:{col}">{"✓ " if ok else "✗ "}{_html.escape(msg)}</h2>'
                '<p><a href="/#set" style="font-size:18px">← กลับไปหน้าตั้งค่า RERUN</a></p>'
                '<p style="color:#666;font-size:13px">หน้านี้ไม่แสดงรหัสหรือโทเคนใด ๆ</p></body>')

    # ---------- v3.9 OBS direct (no Restream) + platform accounts. Nothing here returns a token / key / secret.
    def _direct_cfg_view(self):
        c = common.load_config().get('direct') or {}
        keep = {k: c.get(k) for k in ('provider', 'multi', 'wait_start_s', 'use_keychain')}
        keep['youtube'] = {k: (c.get('youtube') or {}).get(k) for k in ('privacy', 'auto_start', 'auto_stop', 'made_for_kids', 'latency')}
        keep['facebook'] = {k: (c.get('facebook') or {}).get(k) for k in ('key_mode', 'privacy')}
        keep['tiktok'] = {k: (c.get('tiktok') or {}).get(k) for k in ('approved', 'key_ttl_s')}
        return keep

    def _direct_plat_status(self):
        return {'youtube': ytapi.public_status(), 'facebook': fbapi.public_status(), 'tiktok': {'eligibility': tiktok.eligibility(), 'key': tiktok.key_state()},
                'secrets': {'backend': 'keychain' if (secretstore.keychain_available() and (common.load_config().get('direct') or {}).get('use_keychain')) else 'file',
                            'keychain_available': secretstore.keychain_available()}}

    def _direct_get(self, path, q):
        E = self.engine
        if path == '/direct/config':
            return self._send(200, {'config': self._direct_cfg_view(), 'modes': obsdirect.MODES, 'platforms': obsdirect.PLATFORMS,
                                    'issues': obsdirect.plan_issues(), 'destinations': obsdirect.load(), 'default_template': catalog.default_template()})
        if path == '/direct/destinations':
            return self._send(200, {'destinations': obsdirect.load()})
        if path == '/direct/status':
            return self._send(200, E.submit(lambda: E.direct.status(E.night), timeout=30))
        if path == '/platform/status':
            return self._send(200, self._direct_plat_status())
        if path == '/platform/tiktok/prep':
            res = None
            code = q.get('code') or ''
            if code and re.fullmatch(r'[0-9A-Za-z_\-]{1,40}', code):
                res = (common.read_json(common.DATA / 'nights' / code / 'state.json') or {}).get('resolved')
            elif E.night:
                res = E.night.get('resolved')
            if not res:
                return self._send(404, {'error': 'no night', 'error_th': 'ยังไม่มีรอบไลฟ์ — ตั้งแผนก่อน หรือระบุ ?code='})
            return self._send(200, tiktok.prep_sheet(res))
        return self._send(404, {'error': 'not found'})

    def _direct_post(self, path, b):
        E = self.engine
        secret_paths = ('/platform/youtube/client', '/platform/youtube/connect', '/platform/facebook/connect', '/platform/tiktok/key')
        if path in secret_paths and not self._loopback():
            return self._send(403, {'error': 'loopback only', 'error_th': 'ใส่รหัส/คีย์ได้เฉพาะจากหน้าเว็บบนเครื่องที่รันโปรแกรม (127.0.0.1) — กันรหัสวิ่งผ่าน LAN แบบไม่เข้ารหัส'})
        try:
            if path == '/direct/config':
                cfg = common.load_config(); d = cfg.setdefault('direct', {})
                if b.get('provider') in ('restream', 'obs_direct'):
                    st = cfg.setdefault('startup', {})
                    if b['provider'] == 'obs_direct' and d.get('provider') != 'obs_direct':
                        d['prev_template'] = st.get('default_template') or 'rerun'; st['default_template'] = 'rerun_direct'
                    elif b['provider'] == 'restream' and d.get('provider') == 'obs_direct':
                        st['default_template'] = d.get('prev_template') or 'rerun'
                    d['provider'] = b['provider']
                if b.get('multi') in obsdirect.MODES:
                    d['multi'] = b['multi']
                if 'wait_start_s' in b:
                    d['wait_start_s'] = max(10, min(600, int(b['wait_start_s'])))
                if 'use_keychain' in b:
                    d['use_keychain'] = bool(b['use_keychain'])
                for sec, keys in (('youtube', ('privacy', 'auto_start', 'auto_stop', 'made_for_kids', 'latency')), ('facebook', ('key_mode', 'privacy')), ('tiktok', ('approved',))):
                    for k in keys:
                        if k in (b.get(sec) or {}):
                            v = b[sec][k]
                            if k == 'privacy' and sec == 'youtube' and v not in ('public', 'unlisted', 'private'):
                                continue
                            if k == 'key_mode' and v not in ('api', 'persistent'):
                                continue
                            d.setdefault(sec, {})[k] = v
                common.save_config(cfg)
                return self._send(200, {'ok': True, 'config': self._direct_cfg_view(), 'issues': obsdirect.plan_issues(), 'default_template': catalog.default_template()})
            if path == '/direct/destinations':
                try:
                    lst = obsdirect.save(b.get('destinations') or [])
                except obsdirect.DirectError as x:
                    return self._send(400, {'error': str(x), 'error_th': x.th})
                return self._send(200, {'ok': True, 'destinations': lst, 'issues': obsdirect.plan_issues()})
            if path == '/direct/probe':
                return self._send(200, E.submit(E.direct.probe, timeout=40))
            if path == '/direct/ready':
                r = E.submit(lambda: E.direct.ready(E.night), timeout=90)
                return self._send(200, dict(r, ok=not r['fails']))
            if path == '/platform/youtube/client':
                ytapi.set_client(b.get('client_id', ''), b.get('client_secret', ''))
                return self._send(200, {'ok': True, 'youtube': ytapi.public_status()})
            if path == '/platform/youtube/connect':
                return self._send(200, dict(ytapi.connect_url(b.get('redirect_uri') or None), ok=True))
            if path == '/platform/youtube/disconnect':
                ytapi.forget_client() if b.get('forget_client') else ytapi.disconnect()
                return self._send(200, {'ok': True, 'youtube': ytapi.public_status()})
            if path == '/platform/youtube/test':
                ch = ytapi.channel_info(); platutil.meta_set('youtube', channel_title=ch.get('title'), channel_id=ch.get('id'))
                return self._send(200, {'ok': True, 'channel': ch.get('title')})
            if path == '/platform/facebook/connect':
                r = fbapi.connect(b.get('page_id', ''), b.get('token', ''), b.get('app_id', ''), b.get('app_secret', ''))
                return self._send(200, {'ok': True, 'page': r, 'facebook': fbapi.public_status()})
            if path == '/platform/facebook/disconnect':
                fbapi.disconnect()
                return self._send(200, {'ok': True, 'facebook': fbapi.public_status()})
            if path == '/platform/facebook/test':
                r = fbapi.graph('GET', '/' + fbapi.page_id(), {'fields': 'name'})
                return self._send(200, {'ok': True, 'page': r.get('name')})
            if path == '/platform/tiktok/key':
                if b.get('clear'):
                    tiktok.clear_key()
                else:
                    tiktok.set_key(b.get('server', ''), b.get('key', ''))
                return self._send(200, {'ok': True, 'key': tiktok.key_state()})
            if path == '/platform/tiktok/approved':
                cfg = common.load_config(); cfg.setdefault('direct', {}).setdefault('tiktok', {})['approved'] = bool(b.get('approved'))
                common.save_config(cfg)
                return self._send(200, {'ok': True, 'eligibility': tiktok.eligibility()})
            return self._send(404, {'error': 'not found'})
        except platutil.PlatformError as x:
            return self._send(400, {'error': x.th, 'error_th': x.th, 'auth': bool(x.auth)})
        except secretstore.SecretError as x:
            return self._send(400, {'error': str(x), 'error_th': 'เก็บรหัสลับไม่ได้: ' + str(x)[:120]})

    def _storage(self, path, q, body, method):
        """v3.6: local folder picker (/fs/*) and SSH storage (/ssh/*)."""
        b = body if isinstance(body, dict) else {}
        try:
            if method == 'GET' and path == '/fs/roots':
                return self._send(200, {'roots': fsbrowse.roots()})
            if method == 'GET' and path == '/fs/list':
                return self._send(200, fsbrowse.list_dir(q.get('path', ''), q.get('files') == '1', min(int(q.get('fmax') or 60), 500)))
            if method == 'GET' and path == '/ssh/profiles':
                return self._send(200, {'profiles': sshstore.list_profiles(), 'keychain_available': sshstore.keychain_available(),
                                        'cache': {'dir': str(sshstore.cache_dir()), 'max_gb': sshstore.cache_max_gb()}})
            if method == 'GET' and path == '/ssh/list':
                return self._send(200, sshstore.list_remote(q.get('id'), q.get('path', ''), q.get('files') == '1', min(int(q.get('fmax') or 60), 500)))
            if method == 'GET' and path == '/ssh/fetch':
                return self._send(200, sshstore.job(q['job']) if q.get('job') else {'jobs': sshstore.jobs()})
            if method == 'GET' and path == '/ssh/cache':
                return self._send(200, sshstore.cache_list())
            if method == 'POST' and path == '/ssh/hostkey':
                return self._send(200, sshstore.hostkey_scan((b.get('host') or '').strip(), b.get('port') or 22))
            if method == 'POST' and path == '/ssh/profiles':
                if not self._loopback():       # the password would cross the LAN in clear text (http)
                    return self._send(403, {'error': 'password only from loopback',
                                            'error_th': 'ใส่รหัสผ่านได้เฉพาะจากเครื่องที่รันโปรแกรมนี้ (เปิดหน้าเว็บที่ 127.0.0.1) เพราะ LAN ใช้ http ที่ไม่เข้ารหัส'})
                return self._send(200, sshstore.add_profile(b.get('label'), b.get('host'), b.get('port') or 22, b.get('user'), b.get('password'),
                                                            b.get('mode') or 'key', b.get('hostkey_token'), b.get('accepted_fp')))
            if method == 'POST' and path == '/ssh/test':
                return self._send(200, sshstore.test(b.get('id')))
            if method == 'POST' and path == '/ssh/fetch':
                return self._send(200, sshstore.fetch(b.get('id'), b.get('path') or ''))
            if method == 'DELETE' and path == '/ssh/profiles':
                return self._send(200, sshstore.delete_profile(q.get('id')))
            if method == 'DELETE' and path == '/ssh/cache':
                return self._send(200, sshstore.cache_delete(q.get('path', '')))
        except sshstore.SSHError as e:
            return self._send(e.code, {'error': str(e), 'error_th': e.th})
        except (ValueError, FileNotFoundError, NotADirectoryError) as e:
            return self._send(400, {'error': str(e), 'error_th': 'เปิดโฟลเดอร์นี้ไม่ได้ (ไม่มีโฟลเดอร์หรือพาธไม่ถูกต้อง)'})
        except PermissionError:
            return self._send(403, {'error': 'permission', 'error_th': 'ไม่มีสิทธิ์เปิดโฟลเดอร์นี้'})
        return self._send(404, {'error': 'not found'})

    def _tapedb(self, path, q, body, method):
        """v3.7: tape database editor (/tapedb/*) - see tapedb.py."""
        b = body if isinstance(body, dict) else {}
        try:
            if method == 'GET' and path == '/tapedb/list':
                return self._send(200, tapedb.listing(q.get('q', ''), q.get('source', 'all'), q.get('year', ''), int(q.get('offset') or 0),
                                                      min(int(q.get('limit') or 30), 200), q.get('sort', 'code_desc')))
            if method == 'GET' and path == '/tapedb/entry':
                if q.get('new') == '1':
                    return self._send(200, tapedb.new_entry(q.get('code', ''), q.get('date', '')))
                return self._send(200, tapedb.entry(q.get('code', '')))
            if method == 'GET' and path == '/tapedb/date':
                return self._send(200, tapedb.date_info(q.get('code', ''), q.get('date', '')))
            if method == 'GET' and path == '/tapedb/backups':
                return self._send(200, tapedb.backups())
            if method == 'GET' and path == '/tapedb/thumb':
                data, ct = tapedb.thumb(q.get('path', ''))
                return self._send(200, data, ct)
            if method == 'POST' and path == '/tapedb/diff':
                return self._send(200, tapedb.diff(str(b.get('code') or ''), b.get('fields') or {}))
            if method == 'POST' and path == '/tapedb/preview':
                return self._send(200, tapedb.preview(str(b.get('code') or ''), b.get('fields') or {}, str(b.get('live_code') or '')))
            if method == 'POST' and path == '/tapedb/save':
                return self._send(200, tapedb.save(str(b.get('code') or ''), b.get('fields') or {}, b.get('proposal_hash') or '', b.get('base_hash'), b.get('confirm') is True))
            if method == 'POST' and path == '/tapedb/restore':
                return self._send(200, tapedb.restore(b.get('name') or '', b.get('confirm') or ''))
            if method == 'DELETE' and path == '/tapedb/entry':
                return self._send(200, tapedb.delete(q.get('code', ''), q.get('confirm', '')))
        except tapedb.TapeError as e:
            return self._send(e.code, dict({'error': str(e), 'error_th': e.th}, **e.extra))
        except ValueError as e:
            return self._send(400, {'error': str(e), 'error_th': 'ข้อมูลวันที่/รหัสไม่ถูกต้อง'})
        return self._send(404, {'error': 'not found'})

    def _obs_mapping(self, tape):
        rules = [{'app': a, 'obs': o, 'label': l} for a, o, l in catalog.obs_map_rules()]
        out = {'remote': catalog.obs_is_remote(), 'obs_target': catalog.obs_target_kind(), 'host_kind': catalog.host_kind(), 'rules': rules,
               'locations': [{'label': r.get('label'), 'path': r.get('path'), 'obs_path': r.get('obs_path') or ''} for r in catalog.load_locations()],
               'drop': obscopy.drop_cfg(), 'cache_obs_path': (self.engine.cfg.get('obs') or {}).get('cache_obs_path', ''),
               'ssh_cache': {'dir': str(sshstore.cache_dir()), 'max_gb': sshstore.cache_max_gb(), 'configured': (self.engine.cfg.get('ssh') or {}).get('cache_dir') or '',
                             'default_dir': str(common.DATA / 'ssh_cache')},
               'defaults': {'ssh_cache_dir': str(common.DATA / 'ssh_cache'), 'ssh_cache_layout': '<cache>/<ssh-profile-id>/<path on the server>/<file>',
                            'drop_video_dir': 'video', 'drop_cover_dir': 'cover', 'drop_layout': '<drop app_path>/video/<file> and <drop app_path>/cover/<file>'}}
        d = out['drop']
        out['drop']['app_path_exists'] = bool(d['app_path']) and Path(d['app_path']).is_dir()
        if re.fullmatch(r'\d{6}', tape or ''):
            out['tape'] = {}
            for k in ('video', 'cover'):
                p = catalog.find_media(tape, k).get('path') or ''
                out['tape'][k] = dict(catalog.obs_map_info(p, k), app_path=p)
        return self._send(200, out)

    def _obs_mapping_set(self, b):
        E = self.engine
        obs = E.cfg.setdefault('obs', {})
        if 'drop' in b:
            d = b['drop'] or {}
            ap, op = (d.get('app_path') or '').strip(), (d.get('obs_path') or '').strip()
            if bool(ap) != bool(op):
                return self._send(400, {'error': 'both app_path and obs_path are needed', 'error_th': 'ต้องใส่ทั้งพาธฝั่งเครื่องนี้และพาธฝั่ง OBS'})
            if ap and not Path(ap).is_dir():
                return self._send(400, {'error': 'app_path is not a folder here', 'error_th': 'ไม่พบโฟลเดอร์ปลายทางบนเครื่องนี้ (เมานต์/แชร์ไว้ก่อน)'})
            def _seg(x, dflt):
                x = (x or '').strip() or dflt
                if not re.fullmatch(r'[^/\\:*?"<>|]{1,60}', x) or x in ('.', '..'):
                    raise ValueError(x)
                return x
            try:
                obs['drop'] = {'app_path': ap, 'obs_path': op, 'video_dir': _seg(d.get('video_dir'), 'video'), 'cover_dir': _seg(d.get('cover_dir'), 'cover')}
            except ValueError:
                return self._send(400, {'error': 'bad sub-folder name', 'error_th': 'ชื่อโฟลเดอร์ย่อยใช้ไม่ได้ (ห้ามมี / \\ : * ? " < > |)'})
        if 'ssh_cache' in b:
            sc = b['ssh_cache'] or {}
            sshc = E.cfg.setdefault('ssh', {})
            if 'dir' in sc:
                dd = (sc['dir'] or '').strip()
                if dd:
                    try:
                        pd = Path(os.path.expanduser(dd))
                        if not pd.is_absolute():
                            raise ValueError('relative')
                        pd.mkdir(parents=True, exist_ok=True)
                    except Exception:
                        return self._send(400, {'error': 'cache dir invalid', 'error_th': 'โฟลเดอร์แคชใช้ไม่ได้ (ต้องเป็นพาธเต็มและสร้าง/เขียนได้)'})
                sshc['cache_dir'] = dd      # existing cached files stay where they are (nothing is moved or deleted)
            if sc.get('max_gb'):
                sshc['cache_max_gb'] = max(1.0, float(sc['max_gb']))
        if 'cache_obs_path' in b:
            obs['cache_obs_path'] = (b.get('cache_obs_path') or '').strip()
        common.save_config(rsaccounts.get().cfg_for_save(E.cfg))
        return self._obs_mapping('')

    def _factory_live(self):
        E = self.engine
        n = E.night
        return bool(n and (n.get('status') in ('live', 'live(dry)', 'ending') or (E.started() and n.get('status') != 'done')))

    def _factory_plan(self, q):
        inv = factoryreset.inventory(common.DATA, q.get('restream', '1') != '0')
        return self._send(200, {'data_dir': inv['data_dir'], 'bytes': inv['bytes'], 'categories': factoryreset.by_category(inv['remove']),
                                'remove': [dict(x, path=x['path']) for x in inv['remove'] if not Path(x['path']).name.startswith('tapes_local.json.bak-')],
                                'backups_of_tapedb': sum(1 for x in inv['remove'] if Path(x['path']).name.startswith('tapes_local.json.bak-')),
                                'keep': inv['keep'], 'live_now': self._factory_live(), 'phrase': factoryreset.PHRASE,
                                'backup_dir': str(Path(common.DATA).parent)})

    def _factory_run(self, b):
        """Destructive. Typed phrase + loopback only + refused while a night is live. Full backup first (factoryreset.run)."""
        if not self._loopback():
            return self._send(403, {'error': 'loopback only', 'error_th': 'คืนค่าโรงงานทำได้เฉพาะจากหน้าเว็บที่เปิดบนเครื่องที่รันโปรแกรม (127.0.0.1)'})
        if self._factory_live():
            return self._send(409, {'error': 'a night is live', 'error_th': 'กำลังไลฟ์อยู่ — คืนค่าโรงงานไม่ได้'})
        try:
            with self.engine.lock:
                rep = factoryreset.run(common.DATA, b.get('confirm') or '', b.get('include_restream') is not False, in_process=True)
        except factoryreset.ResetError as e:
            return self._send(e.code, {'error': str(e), 'error_th': e.th})
        rep['restarting'] = True
        rep['note_th'] = 'ล้างข้อมูลแล้ว โปรแกรมจะปิดตัวเองใน 2 วินาที แล้วบริการ (launchd/supervise) เปิดใหม่เป็นเครื่องใหม่ — รหัสเข้าใช้หน้าเว็บจะถูกสร้างใหม่'

        def _bye():
            time.sleep(2.0)
            factoryreset.sweep(common.DATA)
            os._exit(0)
        threading.Thread(target=_bye, daemon=True).start()
        return self._send(200, rep)

    def _restream_get(self, path, q):
        A = rsaccounts.get()
        try:
            if path == '/restream/settings':
                return self._send(200, A.settings(self.headers.get('Host')))
            if path == '/restream/status':
                return self._send(200, A.panel())
            if path == '/restream/options':
                return self._send(200, A.options(q.get('id') or A.active))
        except rsaccounts.AccountError as e:
            return self._send(e.code, {'error': str(e), 'error_th': e.th})
        return self._send(404, {'error': 'not found'})

    def _restream_post(self, path, body):
        A = rsaccounts.get()
        b = body if isinstance(body, dict) else {}
        try:
            if path == '/restream/accounts':
                return self._send(200, A.add(b.get('label'), b.get('client_id'), b.get('client_secret'),
                                             b.get('redirect_uri', ''), b.get('copy_from', '')))
            if path == '/restream/accounts/update':
                return self._send(200, A.update(b.get('id'), b.get('label'), b.get('client_id'), b.get('client_secret'),
                                                b.get('redirect_uri')))
            if path == '/restream/accounts/connect':
                ru = b.get('redirect_uri') or None
                if not ru and not A.rec(b.get('id')).get('redirect_uri'):
                    ru = A.default_redirect(self.headers.get('Host'))
                return self._send(200, A.connect_url(b.get('id'), ru))
            if path == '/restream/accounts/activate':
                return self._send(200, A.activate(b.get('id'), b.get('confirm')))
            if path == '/restream/accounts/disconnect':
                return self._send(200, A.disconnect(b.get('id')))
            if path == '/restream/accounts/refresh':
                return self._send(200, A.refresh(b.get('id')))
            if path == '/restream/accounts/mapping':
                return self._send(200, A.set_mapping(b.get('id'), b.get('show_id'), b.get('channels')))
        except rsaccounts.AccountError as e:
            return self._send(e.code, {'error': str(e), 'error_th': e.th})
        return self._send(404, {'error': 'not found'})

    @staticmethod
    def _code(r):
        return r.get('code') or catalog.be_code(r['date'])

    def _plan_brief(self, r):
        code = self._code(r)
        st = common.read_json(common.DATA / 'nights' / code / 'state.json') or {}
        return {'date': r['date'], 'start': r.get('start') or '20:55', 'code': code, 'tape_code': r.get('tape_code'),
                'enabled': r.get('enabled'), 'dry_run': r.get('dry_run'), 'title': r.get('title'),
                'state': st.get('status'), 'armed': st.get('armed'), 'template': r.get('template') or catalog.default_template()}

    # ---------- POST / DELETE
    def do_POST(self):
        path, q = self._route()
        E = self.engine
        if not self._authed():
            return self._send(401, {'error': 'missing/invalid X-API-Key'})
        try:
            body = self._body()
            if path.startswith('/direct/') or path.startswith('/platform/'):
                return self._direct_post(path, body if isinstance(body, dict) else {})
            if path.startswith('/restream/'):
                return self._restream_post(path, body)
            if path.startswith('/ssh/'):
                return self._storage(path, q, body, 'POST')
            if path.startswith('/tapedb/'):
                return self._tapedb(path, q, body, 'POST')
            if path == '/factory-reset':
                return self._factory_run(body if isinstance(body, dict) else {})
            if path == '/obs/mapping':
                return self._obs_mapping_set(body if isinstance(body, dict) else {})
            if path == '/obs/reach':
                t = (body or {}).get('tape', '')
                if not re.fullmatch(r'\d{6}', str(t)):
                    return self._send(400, {'error': 'tape must be 6 digits (yymmdd)', 'error_th': 'รหัสเทปต้องเป็นเลข 6 หลัก'})
                return self._send(200, E.submit(E.reach_api, t, timeout=90))
            if path == '/obs/copy':
                t = (body or {}).get('tape', '')
                if not re.fullmatch(r'\d{6}', str(t)):
                    return self._send(400, {'error': 'tape must be 6 digits (yymmdd)', 'error_th': 'รหัสเทปต้องเป็นเลข 6 หลัก'})
                kinds = [k for k in ((body or {}).get('kinds') or ['video', 'cover']) if k in ('video', 'cover')]
                r = obscopy.start(t, kinds or ['video', 'cover'])
                return self._send(200 if r.get('ok') else 409, r)
            if path == '/night' or path == '/plan':
                rows = catalog.load_plan()
                items = body.get('rows') if isinstance(body, dict) and 'rows' in body else [body]
                done = []
                for it in items:
                    it = {k: ('' if v is None else str(v) if not isinstance(v, bool) else ('1' if v else '0'))
                          for k, v in it.items() if k in catalog.PLAN_FIELDS}
                    it.setdefault('start', '20:55')
                    errs = catalog.validate_plan_row(it)
                    if errs:
                        return self._send(400, {'error': errs, 'row': it})
                    it['code'] = it.get('code') or catalog.be_code(it['date'])
                    rows = [r for r in rows if self._code(r) != it['code']]
                    base = {k: '' for k in catalog.PLAN_FIELDS}
                    base.update(it)
                    rows.append(base)
                    done.append(it['code'])
                catalog.save_plan(rows)
                with E.lock:
                    if E.night and E.night['code'] in done:
                        E.refresh_resolved()
                    elif not E.night:
                        E.load_next(auto_arm=False)
                return self._send(200, {'ok': True, 'saved': done,
                                        'preview': [catalog.resolve_any(r) for r in catalog.load_plan() if self._code(r) in done]})
            if path == '/plan.csv':
                rows = [dict(r) for r in csv.DictReader(io.StringIO(body))]
                bad = [(r.get('date'), catalog.validate_plan_row(r)) for r in rows if catalog.validate_plan_row(r)]
                if bad:
                    return self._send(400, {'error': 'invalid rows', 'rows': bad})
                atomic_write(common.DATA / f'plan.csv.bak-{int(time.time())}', catalog.plan_csv(catalog.load_plan()))
                catalog.save_plan(rows)
                return self._send(200, {'ok': True, 'rows': len(rows)})
            if path == '/arm':
                body = body if isinstance(body, dict) else {}
                E.arm(body.get('code'), body.get('dry_run'))
                return self._send(200, {'ok': True, 'night': E.public_status(brief=True)['night']})
            if path == '/disarm':
                E.disarm()
                return self._send(200, {'ok': True})
            if path.startswith('/action/'):
                name = path.split('/', 2)[2]
                if name not in ACTIONS:
                    return self._send(404, {'error': 'unknown action', 'actions': ACTIONS})
                real = bool(isinstance(body, dict) and body.get('real'))
                if real and not E.cfg.get('global_dry_run', True) and name in E.OBS_WRITE_ACTIONS:
                    ref = E.obs_write_refusal(name)
                    if ref:
                        return self._send(409, ref)
                if name == 'start_now':
                    return self._send(200, E.submit(E.start_now, real, int((body or {}).get('lead_s') or 90)))
                return self._send(200, E.submit(E.manual, name, real))
            if path == '/templates':
                t = catalog.load_templates(); t.update(body)
                catalog.save_templates(t)
                return self._send(200, {'ok': True})
            if path == '/locations' or path == '/locations.csv':
                rows = body if isinstance(body, list) else [dict(r) for r in csv.DictReader(io.StringIO(body))]
                atomic_write(common.DATA / f'video_locations.csv.bak-{int(time.time())}', catalog.locations_csv(catalog.load_locations()))
                catalog.save_locations(rows)
                return self._send(200, {'ok': True, 'rows': len(rows)})
            if path == '/text-templates/render':
                b = body if isinstance(body, dict) else {}
                text = b.get('text')
                if text is None and b.get('id'):
                    text = texttpl.get_template(b['id'])['text']
                return self._send(200, texttpl.render(text or '', b.get('field', 'title'), b.get('params') or {}, b.get('tape_code', ''),
                                                      b.get('code', ''), b.get('video', ''), b.get('date', ''), b.get('scope', 'rerun')))
            if path == '/text-templates/duplicate':
                b = body if isinstance(body, dict) else {}
                r = texttpl.duplicate_template(b.get('id', ''), b.get('name', ''))
                return self._send(200 if r.get('ok') else 400, r)
            if path == '/text-templates/rename':
                b = body if isinstance(body, dict) else {}
                r = texttpl.rename_template(b.get('id', ''), b.get('name', ''))
                return self._send(200 if r.get('ok') else 400, r)
            if path == '/text-templates':
                r = texttpl.save_template(body if isinstance(body, dict) else {})
                return self._send(200 if r.get('ok') else 400, r)
            if path == '/textdb/records':
                b = body if isinstance(body, dict) else {}
                r = texttpl.add_record(b, replace=bool(b.get('replace')))
                return self._send(200 if r.get('ok') else (409 if r.get('duplicate') else 400), r)
            if path == '/stream-templates/validate':
                return self._send(200, flow.validate(body if isinstance(body, dict) else {}))
            if path == '/stream-templates':
                b = body if isinstance(body, dict) else {}
                if b.get('name') == 'rerun':
                    return self._send(400, {'errors': ['rerun runs on the proven builtin engine and is read-only here; duplicate it to get an editable copy'], 'warnings': []})
                co = b.pop('create_only', None)
                if co and (flow.tdir() / f"{b.get('name', '')}.json").exists():
                    return self._send(409, {'errors': [f"มีแม่แบบชื่อ {b.get('name')} อยู่แล้ว (create_only) ใช้ชื่ออื่น"], 'warnings': []})
                r = flow.save_template(b)
                return self._send(200 if r.get('saved') else 400, r)
            if path == '/stream-templates/duplicate':
                if (flow.tdir() / f"{body.get('new_name', '')}.json").exists() or body.get('new_name') == 'rerun':
                    return self._send(409, {'errors': [f"มีแม่แบบชื่อ {body.get('new_name')} อยู่แล้ว — ใช้ชื่ออื่น (ไม่ทับของเดิม)"], 'warnings': []})
                t = flow.load_template(body['name']); t['name'] = body['new_name']
                if t.get('engine') == 'builtin':
                    t['engine'] = 'flow'; t['title'] = t.get('title', '') + ' (แก้ไขได้)'
                r = flow.save_template(t)
                return self._send(200 if r.get('saved') else 400, r)
            if path == '/scenes':
                b = body if isinstance(body, dict) else {}
                r = scenes.upsert(b.get('scene') or b, b.get('old_name'))
                return self._send(200 if r.get('ok') else 400, r)
            if path == '/scenes/duplicate':
                return self._send(200, scenes.duplicate(body['name'], body['new_name']))
            if path == '/scenes/apply':
                b = body if isinstance(body, dict) else {}
                real = bool(b.get('real')) and not E.cfg.get('global_dry_run', True)
                if real and E.night and E.night.get('status') in ('live', 'live(dry)', 'ending'):
                    return self._send(409, {'error': 'a run is live; apply scenes after it ends'})
                if real:
                    ref = E.obs_write_refusal('scene_apply')
                    if ref:
                        return self._send(409, ref)
                vals = E.flow.vals() if E.night else {}
                def _do():
                    return scenes.apply(E.obs, b.get('name'), dry=not real, log=E.ev, obs_kind=E.obs_kind(), vals=vals)
                return self._send(200, E.submit(_do))
            if path == '/schedules':
                r = schedules.upsert(body if isinstance(body, dict) else {})
                return self._send(200 if r.get('ok') else 400, r)
            if path == '/obs/profiles':
                b = body if isinstance(body, dict) else {}
                if not b.get('name') or not b.get('host') or not b.get('port'):
                    return self._send(400, {'error': 'name, host, port required'})
                if b.get('path_host') and b['path_host'] not in ('mac', 'windows', 'linux'):
                    return self._send(400, {'error': 'path_host must be mac|windows|linux'})
                return self._send(200, obsprofiles.upsert(b['name'], b['host'], b['port'], b.get('password'), b.get('path_host', ''), b.get('note', '')))
            if path == '/obs/profiles/active':
                if E.night and E.started() and E.night['status'] not in ('done', 'cancelled'):
                    return self._send(409, {'error': 'a night is live; cannot switch OBS now'})
                r = obsprofiles.set_active((body or {}).get('name', ''))
                E.submit(E.obs.close)
                with E.lock:
                    E.refresh_resolved()
                return self._send(200, r)
            if path == '/obs/lock/release':
                b = body if isinstance(body, dict) else {}
                if b.get('confirm') not in ('RELEASE', 'FORCE'):
                    return self._send(400, {'error': 'confirm must be "RELEASE" (stale lock) or "FORCE" (live holder that is stuck)'})
                import obslock
                host, port = E.obs.target()
                r = obslock.force_release(host, port, b['confirm'], by=f"api({self.client_address[0]})")
                if r.get('ok'):
                    if (r.get('released') or {}).get('owner') == getattr(E.obs, 'owner', None):
                        E.obs.session = None
                    E.ev(f"OBS LOCK force-release {obslock.host_key(host, port)} confirm={b['confirm']}: {r.get('was') or r.get('note')}")
                r['obs_lock'] = E.obs_lock_status()
                return self._send(200 if r.get('ok') else 409, r)
            if path == '/obs/test':
                try:
                    return self._send(200, E.obs.test((body or {}).get('name')))
                except Exception as e:
                    return self._send(200, {'ok': False, 'error': f'{type(e).__name__}: {str(e)[:200]}'})
            if path == '/config':
                if 'host_role' in body and body['host_role'] != E.cfg.get('host_role') and body.get('confirm') != 'SWAP':
                    return self._send(400, {'error': 'changing host_role needs "confirm": "SWAP" (see DESIGN.md swap procedure)'})
                body = rsaccounts.get().filter_config_body(body)
                for k in CONFIG_EDITABLE:
                    if k in body:
                        E.cfg[k] = common.deep_merge(E.cfg[k], body[k]) if isinstance(E.cfg.get(k), dict) else body[k]
                common.save_config(rsaccounts.get().cfg_for_save(E.cfg))
                return self._send(200, {'ok': True, 'note': 'api changes need a restart'})
            return self._send(404, {'error': 'not found'})
        except ValueError as e:
            return self._send(400, {'error': str(e)})
        except Exception as e:
            return self._send(500, {'error': f'{type(e).__name__}: {str(e)[:300]}'})

    def do_DELETE(self):
        path, q = self._route()
        if not self._authed():
            return self._send(401, {'error': 'missing/invalid X-API-Key'})
        if path == '/obs/profiles' and q.get('name'):
            return self._send(200, obsprofiles.delete(q['name']))
        try:
            if path == '/text-templates' and q.get('id'):
                return self._send(200, texttpl.delete_template(q['id']))
            if path == '/textdb/records' and q.get('code'):
                return self._send(200, texttpl.delete_record(q['code']))
            if path == '/stream-templates' and q.get('name'):
                flow.delete_template(q['name']); return self._send(200, {'ok': True})
            if path == '/scenes' and q.get('name'):
                return self._send(200, scenes.delete(q['name']))
            if path == '/schedules' and q.get('id'):
                return self._send(200, schedules.delete(q['id']))
            if path.startswith('/ssh/'):
                return self._storage(path, q, None, 'DELETE')
            if path.startswith('/tapedb/'):
                return self._tapedb(path, q, None, 'DELETE')
            if path == '/restream/accounts' and q.get('id'):
                try:
                    return self._send(200, rsaccounts.get().remove(q['id']))
                except rsaccounts.AccountError as e:
                    return self._send(e.code, {'error': str(e), 'error_th': e.th})
        except Exception as e:
            return self._send(400, {'error': f'{type(e).__name__}: {e}'})
        code = q.get('code') or (path.split('/')[2] if path.startswith('/plan/') else '')
        if path.startswith('/plan') and code:
            E = self.engine
            if E.night and E.night['code'] == code and E.started() and E.night['status'] != 'done':
                return self._send(409, {'error': 'night is live; cannot delete'})
            rows = catalog.load_plan()
            keep = [r for r in rows if self._code(r) != code]
            catalog.save_plan(keep)
            if E.night and E.night['code'] == code:
                with E.lock:
                    E.night['status'] = 'cancelled'; E.save(); E.load_next(auto_arm=False)
            return self._send(200, {'ok': True, 'deleted': len(rows) - len(keep)})
        return self._send(404, {'error': 'not found'})


def serve(engine, cfg):
    H.engine = engine
    host = '0.0.0.0' if cfg['api'].get('lan') else cfg['api'].get('bind', '127.0.0.1')
    srv = ThreadingHTTPServer((host, int(cfg['api']['port'])), H)
    srv.daemon_threads = True
    api_key()
    log(f"API/GUI on http://{host}:{cfg['api']['port']}/ (lan={cfg['api'].get('lan')})")
    return srv
