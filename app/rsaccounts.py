"""Restream accounts (v3.5): several Restream accounts, each with its own developer-app credentials and OAuth grant,
a per-account show/channel mapping, one ACTIVE account used by the flows, and a read-only live channel status panel.

Storage (nothing here is ever returned by the API in clear text):
  <data>/restream_accounts.json                 registry: labels, mapping, masked info (no secrets, no tokens)  0600
  <data>/restream_accounts/<id>/                one dir per added account                                        0700
        client_id, client_secret, tokens.json, tokens.json.prev, refresh.log                                    0600
  'current' (the original account) keeps living in its old dir (<GrokOBS>/.restream) and in config.json:
        it is NEVER moved, rewritten or deleted by this module; a copy of its files is kept in
        <data>/restream_backup_v35_<timestamp>/ the first time the registry is created.
"""
import os, re, json, time, base64, shutil, secrets, threading, hashlib, copy
import urllib.request, urllib.parse, urllib.error
from pathlib import Path
import common, restream
from common import atomic_write, write_json, read_json, log, iso
from restream import fp, AuthStale

LEGACY_ID = 'current'
ROLES = {'yt_main': 'YouTube ช่องหลัก', 'yt_second': 'YouTube ช่องที่สอง', 'fb': 'Facebook'}
ROLE_RE = re.compile(r'^[a-z][a-z0-9_]{1,23}$')
LOGIN_URL = os.environ.get('RESTREAM_OAUTH_LOGIN_URL', 'https://api.restream.io/login')
WS_URL = os.environ.get('RESTREAM_WS_URL', 'wss://streaming.api.restream.io/ws')
V2 = restream.API[:-len('/user')] if restream.API.endswith('/user') else restream.API
STATE_TTL = 600
REST_TTL = 4.0          # panel REST cache (seconds): any number of GUI clients share the same 2 calls per TTL
FEED_IDLE_S = 90        # the websocket is closed when nobody asked for the panel for this long
KEEPALIVE_S = 7 * 86400
STALE_S = 150           # a websocket value not refreshed for this long is shown as stale / ignored for the channel state


class AccountError(Exception):
    def __init__(self, msg, th=None, code=400):
        super().__init__(msg)
        self.th, self.code = th or msg, code


def _mask(x):
    x = x or ''
    return (x[:4] + '••••••' + x[-2:]) if len(x) > 10 else ('••••••' if x else '')


def _safe_http_msg(e):
    try:
        j = json.loads(e.read().decode('utf-8', 'replace'))
        er = j.get('error') if isinstance(j, dict) else None
        m = (er.get('message') if isinstance(er, dict) else er) or ''
        return f'HTTP {e.code} {str(m)[:120]}'
    except Exception:
        return f'HTTP {e.code}'


# ================================================================== live feed (websocket) for the status panel
class Feed:
    """Read-only websocket to wss://streaming.api.restream.io/ws (Restream 'Streaming Updates'): ingest bitrate/fps/size,
    per-channel outgoing status+bitrate, viewers. One connection, opened lazily while someone watches the panel."""

    def __init__(self, acc):
        self.acc = acc
        self.lock = threading.Lock()
        self.last_req = 0.0
        self.thread = None
        self.gen = 0
        self.account_id = None
        self.reset()

    def reset(self):
        self.incoming = None
        self.outgoing = {}
        self.statuses = {}
        self.connected = False
        self.connected_at = None
        self.error = None
        self.last_msg_at = None

    def touch(self, account_id):
        with self.lock:
            self.last_req = time.time()
            if self.account_id != account_id:
                self.gen += 1                     # old thread exits by itself
                self.account_id = account_id
                self.reset()
                self.thread = None
            if not (self.thread and self.thread.is_alive()):
                self.thread = threading.Thread(target=self._run, args=(self.gen, account_id), daemon=True, name='rs-feed')
                self.thread.start()

    def snapshot(self):
        with self.lock:
            return {'connected': self.connected, 'connected_at': self.connected_at, 'error': self.error,
                    'last_msg_at': self.last_msg_at, 'incoming': copy.deepcopy(self.incoming),
                    'outgoing': copy.deepcopy(self.outgoing), 'statuses': copy.deepcopy(self.statuses)}

    def _alive(self, gen):
        return gen == self.gen and time.time() - self.last_req < FEED_IDLE_S

    def _token(self, account_id):
        try:
            return json.load(open(self.acc.account_dir(account_id) / 'tokens.json', encoding='utf-8')).get('access_token') or ''
        except Exception:
            return ''

    def _run(self, gen, account_id):
        from wsclient import WSClient, WSError
        import socket
        backoff = 3
        while self._alive(gen):
            ws = None
            try:
                tok = self._token(account_id)
                if not tok:
                    with self.lock:
                        self.error = 'no_token'
                    time.sleep(5); continue
                ws = WSClient(WS_URL + '?accessToken=' + urllib.parse.quote(tok), timeout=15)
                with self.lock:
                    self.connected, self.connected_at, self.error = True, time.time(), None
                backoff = 3
                tok_fp = fp(tok)
                while self._alive(gen):
                    try:
                        m = ws.recv()
                    except socket.timeout:
                        t2 = self._token(account_id)
                        if t2 and fp(t2) != tok_fp:
                            break                  # token was refreshed -> reconnect with the new one
                        continue
                    self._handle(m)
            except Exception as e:
                msg = str(e)
                with self.lock:
                    self.connected = False
                    self.error = ('token_rejected' if ('HTTP 401' in msg or 'HTTP 403' in msg) else
                                  f'{type(e).__name__}: {msg[:80]}')
                if 'HTTP 401' in msg or 'HTTP 403' in msg:
                    backoff = 60
            finally:
                if ws:
                    ws.close()
                with self.lock:
                    self.connected = False
            for _ in range(backoff):
                if not self._alive(gen):
                    break
                time.sleep(1)
            backoff = min(backoff * 2, 60)
        with self.lock:
            if gen == self.gen:
                self.connected = False

    def _handle(self, raw):
        try:
            m = json.loads(raw)
        except Exception:
            return
        if not isinstance(m, dict):
            return
        a, now = m.get('action'), time.time()
        with self.lock:
            self.last_msg_at = now
            cid = m.get('channelId')
            if a == 'updateIncoming':
                s = m.get('streaming') if isinstance(m.get('streaming'), dict) else {}
                br = s.get('bitrate')
                codec = s.get('codec') if isinstance(s.get('codec'), dict) else {}
                self.incoming = {'created_at': m.get('createdAt'), 'event_id': m.get('eventId'), 'fps': s.get('fps'),
                                 'bitrate_total': br.get('total') if isinstance(br, dict) else br,
                                 'bitrate_video': br.get('video') if isinstance(br, dict) else None,
                                 'bitrate_audio': br.get('audio') if isinstance(br, dict) else None,
                                 'width': s.get('width'), 'height': s.get('height'), 'codec_video': codec.get('video'),
                                 'codec_audio': codec.get('audio'), 'loss_rate': s.get('lossRate'),
                                 'keyframe_interval': s.get('keyframeInterval'), 'profile': s.get('profileAndLevel'), 'at': now}
            elif a == 'deleteIncoming':
                self.incoming = None
            elif a == 'updateOutgoing' and cid is not None:
                s = m.get('streaming') if isinstance(m.get('streaming'), dict) else {}
                self.outgoing[str(cid)] = {'status': s.get('status'), 'bitrate': s.get('bitrate'),
                                           'buffered_bytes': s.get('bufferedBytes'), 'created_at': m.get('createdAt'),
                                           'platform_id': m.get('platformId'), 'at': now}
            elif a == 'deleteOutgoing' and cid is not None:
                self.outgoing.pop(str(cid), None)
                self.statuses.pop(str(cid), None)
            elif a == 'updateStatuses' and cid is not None:
                self.statuses[str(cid)] = {'viewers': m.get('viewers'), 'online': m.get('online'),
                                           'stream_views': m.get('streamViews'), 'title': m.get('title'),
                                           'updated_at': m.get('updatedAt'), 'channel_views': m.get('channelViews'),
                                           'followers': m.get('followers'), 'at': now}


# ================================================================== accounts
class Accounts:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.engine = None
        self.path = common.DATA / 'restream_accounts.json'
        self.root = common.DATA / 'restream_accounts'
        self.pending = {}                  # oauth state -> {id, redirect_uri, at}
        self._clients = {}
        self._rest = {}                    # panel REST cache per account
        self._platforms = (0, {})
        self._profile = {}
        self._profile_tried = set()
        self.feed = Feed(self)
        self.reg = self._load()

    # ---------------------------------------------------------------- registry
    def _disk_restream_cfg(self):
        return common.load_config()['restream']

    def legacy_dir(self):
        d = self._disk_restream_cfg().get('cred_dir')
        return Path(os.path.expanduser(d)) if d else common.grokobs_dir() / '.restream'

    def _load(self):
        reg = read_json(self.path)
        if isinstance(reg, dict) and isinstance(reg.get('accounts'), dict):
            if LEGACY_ID not in reg['accounts']:
                reg['accounts'][LEGACY_ID] = self._legacy_record()
            return reg
        reg = {'version': 1, 'active': LEGACY_ID, 'accounts': {LEGACY_ID: self._legacy_record()}}
        self._backup_legacy()
        self._save(reg)
        log('restream accounts: registry created, original account kept as', LEGACY_ID)
        return reg

    @staticmethod
    def _legacy_record():
        return {'label': 'บัญชีเดิม (ที่ใช้อยู่ตอนนี้)', 'kind': 'legacy', 'created_at': int(time.time())}

    def _backup_legacy(self):
        """Copy the original credential files (never move). Dir 0700, files 0600. Failures are logged, never raised."""
        src = self.legacy_dir()
        try:
            if not src.is_dir():
                return
            dst = common.DATA / ('restream_backup_v35_' + time.strftime('%Y%m%d%H%M%S'))
            dst.mkdir(parents=True, exist_ok=True)
            os.chmod(dst, 0o700)
            n = 0
            for f in src.iterdir():
                if f.is_file() and not f.name.endswith('.lock'):
                    shutil.copy2(f, dst / f.name)
                    os.chmod(dst / f.name, 0o600)
                    n += 1
            log('restream accounts: backed up', n, 'original credential files to', dst.name)
        except Exception as e:
            log('restream accounts: backup failed', type(e).__name__)

    def _save(self, reg=None):
        write_json(self.path, reg if reg is not None else self.reg, 0o600)

    def rec(self, aid):
        r = self.reg['accounts'].get(aid)
        if not r:
            raise AccountError('unknown account', 'ไม่พบบัญชีนี้', 404)
        return r

    @property
    def active(self):
        return self.reg.get('active') or LEGACY_ID

    def account_dir(self, aid):
        return self.legacy_dir() if aid == LEGACY_ID else self.root / aid

    def _read_file(self, aid, name):
        p = self.account_dir(aid) / name
        try:
            return p.read_text(encoding='utf-8').strip()
        except Exception:
            return ''

    def has_tokens(self, aid):
        return (self.account_dir(aid) / 'tokens.json').is_file()

    def mapping(self, aid):
        """(show_id, channels{role:id}) - the original account always comes from config.json on disk."""
        if aid == LEGACY_ID:
            r = self._disk_restream_cfg()
            return r.get('show_id') or '', dict(r.get('channels') or {})
        r = self.rec(aid)
        return r.get('show_id') or '', dict(r.get('channels') or {})

    def mapping_ok(self, aid):
        s, ch = self.mapping(aid)
        return bool(s) and bool(ch)

    # ---------------------------------------------------------------- views (no secrets)
    def view(self, aid, probe=False):
        r = self.rec(aid)
        d = self.account_dir(aid)
        cid, sec = self._read_file(aid, 'client_id'), (self._read_file(aid, 'client_secret') or self._read_file(aid, 'sk'))
        show, ch = self.mapping(aid)
        v = {'id': aid, 'label': r.get('label') or aid, 'kind': r.get('kind', 'oauth'), 'active': aid == self.active,
             'client_id_masked': _mask(cid), 'client_id_fp': fp(cid) if cid else None,
             'client_secret_set': bool(sec), 'client_secret_fp': fp(sec) if sec else None,
             'redirect_uri': r.get('redirect_uri') or '', 'connected': self.has_tokens(aid),
             'username': r.get('username') or (self._profile.get(aid) or {}).get('username') or '',
             'user_id': r.get('user_id') or (self._profile.get(aid) or {}).get('id'),
             'connected_at': r.get('connected_at'), 'show_id': show, 'show_title': r.get('show_title') or '',
             'channels': ch, 'mapping_ok': bool(show and ch), 'dir': str(d) if aid == LEGACY_ID else ('restream_accounts/' + aid),
             'token': None}
        if v['connected']:
            try:
                t = json.load(open(d / 'tokens.json', encoding='utf-8'))
                saved = t.get('_saved_at') or int(os.path.getmtime(d / 'tokens.json'))
                exp = int(t.get('expires_in') or t.get('accessTokenExpiresIn') or 3600)
                v['token'] = {'access_fp': fp(t.get('access_token')), 'refresh_fp': fp(t.get('refresh_token')),
                              'saved_at': saved, 'access_remaining_s': int(saved + exp - time.time()),
                              'saved_by': t.get('_saved_by', '?'), 'scope': t.get('scope')}
            except Exception:
                v['token'] = {'error': 'unreadable'}
        return v

    def settings(self, host=None):
        return {'active': self.active, 'accounts': [self.view(a) for a in self.reg['accounts']],
                'redirect_uri_suggested': self.default_redirect(host), 'roles': ROLES,
                'storage': {'registry': str(self.path.name), 'dir': 'restream_accounts/<id>/ (0700, files 0600)',
                            'original': 'ยังอยู่ที่เดิม (ไม่ย้าย/ไม่แก้)'}}

    def default_redirect(self, host=None):
        port = (self.cfg.get('api') or {}).get('port', 8765)
        return f"http://{host or ('127.0.0.1:%s' % port)}/oauth/restream/callback"

    # ---------------------------------------------------------------- add / update / remove
    def add(self, label, client_id, client_secret, redirect_uri='', copy_from=''):
        label = (label or '').strip()[:60] or 'บัญชี Restream ใหม่'
        if copy_from:
            client_id = client_id or self._read_file(copy_from, 'client_id')
            client_secret = client_secret or self._read_file(copy_from, 'client_secret') or self._read_file(copy_from, 'sk')
        client_id, client_secret = (client_id or '').strip(), (client_secret or '').strip()
        for n, x in (('Client ID', client_id), ('Client Secret', client_secret)):
            if not x or len(x) < 8 or len(x) > 256 or re.search(r'\s', x):
                raise AccountError(f'{n} invalid', f'{n} ไม่ถูกต้อง (ต้องไม่ว่าง ไม่มีช่องว่าง และยาวอย่างน้อย 8 ตัว)')
        redirect_uri = self._check_redirect(redirect_uri)
        with self.lock:
            aid = 'acc-' + secrets.token_hex(4)
            d = self.root / aid
            d.mkdir(parents=True, exist_ok=True)
            os.chmod(d, 0o700)
            atomic_write(d / 'client_id', client_id + '\n', 0o600)
            atomic_write(d / 'client_secret', client_secret + '\n', 0o600)
            self.reg['accounts'][aid] = {'label': label, 'kind': 'oauth', 'created_at': int(time.time()),
                                         'redirect_uri': redirect_uri, 'show_id': '', 'channels': {}}
            self._save()
        log('restream accounts: added', aid, 'client_id_fp', fp(client_id))
        return self.view(aid)

    @staticmethod
    def _check_redirect(u):
        u = (u or '').strip()
        if not u:
            return ''
        p = urllib.parse.urlparse(u)
        if p.scheme not in ('http', 'https') or not p.netloc or len(u) > 300:
            raise AccountError('bad redirect uri', 'Redirect URI ไม่ถูกต้อง (ต้องขึ้นต้น http:// หรือ https://)')
        return u

    def update(self, aid, label=None, client_id=None, client_secret=None, redirect_uri=None):
        with self.lock:
            r = self.rec(aid)
            if label is not None and label.strip():
                r['label'] = label.strip()[:60]
            if aid != LEGACY_ID:
                d = self.account_dir(aid)
                changed = False
                if client_id and client_id.strip():
                    if client_id.strip() != self._read_file(aid, 'client_id'):
                        changed = True
                    atomic_write(d / 'client_id', client_id.strip() + '\n', 0o600)
                if client_secret and client_secret.strip():
                    atomic_write(d / 'client_secret', client_secret.strip() + '\n', 0o600)
                if redirect_uri is not None:
                    r['redirect_uri'] = self._check_redirect(redirect_uri)
                if changed and self.has_tokens(aid):
                    # tokens belong to the old Client ID: keep them as .prev, ask to reconnect
                    shutil.move(str(d / 'tokens.json'), str(d / 'tokens.json.prev'))
                    r.pop('connected_at', None)
            elif client_id or client_secret or redirect_uri:
                raise AccountError('legacy credentials are read-only', 'บัญชีเดิมแก้ Client ID/Secret ที่นี่ไม่ได้ (ใช้ค่าเดิมต่อไป)', 409)
            self._save()
        return self.view(aid)

    def disconnect(self, aid):
        with self.lock:
            if aid == LEGACY_ID:
                raise AccountError('cannot disconnect the original account', 'ถอดบัญชีเดิมไม่ได้ — ระบบเดิมและไลฟ์คืนนี้ยังใช้อยู่', 409)
            if aid == self.active:
                raise AccountError('active account', 'บัญชีนี้กำลังใช้งานอยู่ — สลับไปบัญชีอื่นก่อน', 409)
            d = self.account_dir(aid)
            for n in ('tokens.json', 'tokens.json.prev', 'tokens.json.lock'):
                try:
                    (d / n).unlink()
                except FileNotFoundError:
                    pass
            r = self.rec(aid)
            for k in ('connected_at', 'username', 'user_id'):
                r.pop(k, None)
            self._clients.pop(aid, None); self._profile.pop(aid, None); self._rest.pop(aid, None)
            self._save()
        log('restream accounts: disconnected (tokens removed)', aid)
        return {'ok': True}

    def remove(self, aid):
        with self.lock:
            if aid == LEGACY_ID:
                raise AccountError('cannot remove the original account', 'ลบบัญชีเดิมไม่ได้', 409)
            if aid == self.active:
                raise AccountError('active account', 'บัญชีนี้กำลังใช้งานอยู่ — สลับไปบัญชีอื่นก่อน', 409)
            self.rec(aid)
            d = self.account_dir(aid)
            if d.is_dir() and d.parent == self.root:
                shutil.rmtree(d, ignore_errors=True)
            self.reg['accounts'].pop(aid, None)
            self._clients.pop(aid, None); self._profile.pop(aid, None); self._rest.pop(aid, None)
            self._save()
        log('restream accounts: removed', aid)
        return {'ok': True}

    # ---------------------------------------------------------------- OAuth
    def connect_url(self, aid, redirect_uri=None):
        with self.lock:
            r = self.rec(aid)
            if aid == LEGACY_ID:
                raise AccountError('legacy', 'บัญชีเดิมเชื่อมต่อไว้แล้ว — ถ้าจะเพิ่มบัญชีใหม่ให้กด "เพิ่มบัญชี"', 409)
            cid = self._read_file(aid, 'client_id')
            if not cid or not self._read_file(aid, 'client_secret'):
                raise AccountError('credentials missing', 'ยังไม่มี Client ID / Client Secret ของบัญชีนี้')
            ru = self._check_redirect(redirect_uri) or r.get('redirect_uri') or self.default_redirect()
            now = time.time()
            for s in [s for s, v in self.pending.items() if now - v['at'] > STATE_TTL]:
                self.pending.pop(s, None)
            state = secrets.token_urlsafe(24)
            self.pending[state] = {'id': aid, 'redirect_uri': ru, 'at': now}
            r['redirect_uri'] = ru
            self._save()
            q = urllib.parse.urlencode({'response_type': 'code', 'client_id': cid, 'redirect_uri': ru, 'state': state})
            return {'url': LOGIN_URL + '?' + q, 'redirect_uri': ru, 'expires_in_s': STATE_TTL}

    def _token_request(self, aid, form):
        cid, sec = self._read_file(aid, 'client_id'), self._read_file(aid, 'client_secret')
        auth = base64.b64encode(f'{cid}:{sec}'.encode()).decode()
        req = urllib.request.Request(restream.OAUTH_TOKEN_URL, data=urllib.parse.urlencode(form).encode(),
                                     headers={'Authorization': 'Basic ' + auth,
                                              'Content-Type': 'application/x-www-form-urlencoded'})
        return json.load(urllib.request.urlopen(req, timeout=20))

    def handle_callback(self, params):
        """Browser redirect from Restream. Returns (ok, message_th, account_id). Never echoes code/tokens."""
        state = params.get('state') or ''
        with self.lock:
            p = self.pending.pop(state, None) if state else None
        if not p or time.time() - p['at'] > STATE_TTL:
            return False, 'ลิงก์เชื่อมต่อหมดอายุหรือไม่ถูกต้อง (state) — กลับไปกด "เชื่อมต่อบัญชี Restream" ใหม่', None
        aid = p['id']
        if params.get('error') or not params.get('code'):
            return False, 'ไม่ได้รับอนุญาตจาก Restream (ผู้ใช้ปฏิเสธหรือเกิดข้อผิดพลาด) — ลองใหม่อีกครั้ง', aid
        try:
            r = self._token_request(aid, {'grant_type': 'authorization_code', 'redirect_uri': p['redirect_uri'],
                                          'code': params['code']})
        except urllib.error.HTTPError as e:
            return False, 'Restream ปฏิเสธการแลกโทเคน: ' + _safe_http_msg(e) + ' — ตรวจ Client ID/Secret และ Redirect URI', aid
        except Exception as e:
            return False, f'เชื่อมต่อ Restream ไม่ได้ ({type(e).__name__})', aid
        if not r.get('access_token') or not r.get('refresh_token'):
            return False, 'Restream ไม่ได้ส่งโทเคนกลับมา', aid
        d = self.account_dir(aid)
        with self.lock:
            tp = d / 'tokens.json'
            if tp.is_file():
                try:
                    shutil.copy2(tp, d / 'tokens.json.prev'); os.chmod(d / 'tokens.json.prev', 0o600)
                except Exception:
                    pass
            r['_saved_at'] = int(time.time())
            r['_saved_by'] = 'oauth-connect'
            atomic_write(tp, json.dumps(r), 0o600)
            rc = self.rec(aid)
            rc['connected_at'] = int(time.time())
            self._clients.pop(aid, None); self._rest.pop(aid, None)
            self._save()
        log('restream accounts: connected', aid, 'access_fp', fp(r['access_token']))
        try:
            prof = self.client(aid).call('GET', restream.API + '/profile', allow_refresh=False) or {}
            with self.lock:
                self._profile[aid] = {'username': prof.get('username'), 'id': prof.get('id')}
                rc = self.rec(aid)
                rc['username'], rc['user_id'] = prof.get('username'), prof.get('id')
                self._save()
        except Exception as e:
            log('restream accounts: profile read failed', type(e).__name__)
        return True, 'เชื่อมต่อบัญชี Restream สำเร็จ', aid

    # ---------------------------------------------------------------- Restream client per account
    def client(self, aid):
        with self.lock:
            c = self._clients.get(aid)
            if c is None:
                show, ch = self.mapping(aid)
                cfgc = {'host_role': self.cfg.get('host_role'), 'token_refresher': self.cfg.get('token_refresher'),
                        'restream': {'show_id': show, 'channels': ch, 'cred_dir': str(self.account_dir(aid))}}
                c = restream.Restream(cfgc, (self.cfg.get('host_name') or 'host') + '-acct')
                c.local_grant = aid != LEGACY_ID
                c.use_env_secret = aid == LEGACY_ID
                self._clients[aid] = c
            return c

    def _get(self, aid, path, allow_refresh=None):
        """GET with the account's token. The original account NEVER refreshes from here (the engine owns that)."""
        if not self.has_tokens(aid):
            raise AccountError('not connected', 'บัญชีนี้ยังไม่ได้เชื่อมต่อ (ไม่มีโทเคน)', 409)
        if allow_refresh is None:
            allow_refresh = aid != LEGACY_ID
        url = path if path.startswith('http') else restream.API + path
        return self.client(aid).call('GET', url, allow_refresh=allow_refresh)

    def refresh(self, aid, force=True):
        if aid == LEGACY_ID:
            raise AccountError('legacy', 'บัญชีเดิมต่ออายุผ่านปุ่ม "ต่ออายุโทเคน" ของระบบเดิม', 409)
        if not self.has_tokens(aid):
            raise AccountError('not connected', 'บัญชีนี้ยังไม่ได้เชื่อมต่อ', 409)
        c = self.client(aid)
        try:
            res = c.refresh(reason='manual (settings)' if force else 'keepalive', force=force)
        except AuthStale as e:
            raise AccountError(str(e), 'ต่ออายุโทเคนไม่สำเร็จ: ' + str(e), 409)
        except urllib.error.HTTPError as e:
            raise AccountError('refresh failed', 'Restream ปฏิเสธการต่ออายุ: ' + _safe_http_msg(e) + ' — ลองเชื่อมต่อบัญชีใหม่', 409)
        self._rest.pop(aid, None)
        return {'ok': True, 'result': res, 'token': self.view(aid)['token']}

    def keepalive_loop(self, stop):
        """Hourly: refresh connected non-active accounts whose token is older than KEEPALIVE_S (refresh tokens live 1 year);
        the ACTIVE account is refreshed by the engine (preflight / 401), exactly like the original."""
        while not stop.wait(3600):
            for aid, r in list(self.reg['accounts'].items()):
                if aid == LEGACY_ID or aid == self.active or not self.has_tokens(aid):
                    continue
                try:
                    v = self.view(aid)
                    if v['token'] and time.time() - (v['token'].get('saved_at') or 0) > KEEPALIVE_S:
                        self.refresh(aid, force=False)
                except Exception as e:
                    log('restream keepalive', aid, type(e).__name__)

    # ---------------------------------------------------------------- dropdown data from the Restream API
    def platforms(self):
        t, d = self._platforms
        if time.time() - t < 3600 and d:
            return d
        try:
            req = urllib.request.Request(V2 + '/platform/all')
            arr = json.load(urllib.request.urlopen(req, timeout=10))
            d = {int(p['id']): p.get('name') for p in arr if isinstance(p, dict) and 'id' in p}
            self._platforms = (time.time(), d)
        except Exception:
            pass
        return d

    def options(self, aid):
        """Channels + shows of an account, straight from the Restream API (errors reported per part)."""
        out = {'account': aid, 'channels': [], 'shows': [], 'errors': {}}
        pl = self.platforms()
        try:
            for c in (self._get(aid, '/channel/all') or []):
                if isinstance(c, dict):
                    out['channels'].append({'id': c.get('id'), 'name': c.get('displayName'), 'identifier': c.get('identifier'),
                                            'platform_id': c.get('streamingPlatformId'),
                                            'platform': pl.get(c.get('streamingPlatformId')), 'url': c.get('url'),
                                            'enabled': c.get('enabled', c.get('active'))})
        except AccountError as e:
            out['errors']['channels'] = e.th
        except Exception as e:
            out['errors']['channels'] = self._err_text(e)
        shows = {}
        def add(ev):
            sid = ev.get('showId')
            if not sid or not isinstance(ev, dict):
                return
            s = shows.setdefault(sid, {'show_id': sid, 'title': ev.get('title'), 'status': ev.get('status'), 'events': 0,
                                       'last_at': 0, 'upcoming': []})
            s['events'] += 1
            ts = ev.get('startedAt') or ev.get('scheduledFor') or 0
            if ts >= s['last_at']:
                s['last_at'], s['title'], s['status'] = ts, ev.get('title'), ev.get('status')
            if ev.get('status') == 'upcoming':
                s['upcoming'].append({'id': ev.get('id'), 'title': ev.get('title'), 'scheduled_for': ev.get('scheduledFor')})
        for name, path, key in (('in-progress', '/events/in-progress', None), ('upcoming', '/events/upcoming', None),
                                ('history', '/events/history?page=1&limit=50', 'items')):
            try:
                r = self._get(aid, path)
                for ev in ((r.get(key) if key and isinstance(r, dict) else r) or []):
                    if isinstance(ev, dict):
                        add(ev)
            except AccountError as e:
                out['errors'][name] = e.th
            except Exception as e:
                out['errors'][name] = self._err_text(e)
        cur_show = self.mapping(aid)[0]
        if cur_show and cur_show not in shows:
            shows[cur_show] = {'show_id': cur_show, 'title': '(ค่าที่ตั้งไว้ — ยังไม่พบในรายการล่าสุด)', 'status': None,
                               'events': 0, 'last_at': 0, 'upcoming': []}
        out['shows'] = sorted(shows.values(), key=lambda s: -(s['last_at'] or 0))
        out['current'] = {'show_id': cur_show, 'channels': self.mapping(aid)[1]}
        return out

    @staticmethod
    def _err_text(e):
        if isinstance(e, urllib.error.HTTPError):
            return {401: 'โทเคนใช้ไม่ได้ (401)', 403: 'สิทธิ์ (scope) ไม่พอ (403) — เปิด scope ในแอป Restream แล้วเชื่อมต่อใหม่',
                    429: 'เรียก Restream ถี่เกินไป (429) — รอสักครู่'}.get(e.code, f'HTTP {e.code}')
        if isinstance(e, AuthStale):
            return 'โทเคนใช้ไม่ได้ (401) — ' + str(e)[:80]
        return type(e).__name__

    def set_mapping(self, aid, show_id, channels):
        with self.lock:
            r = self.rec(aid)
            if aid == LEGACY_ID:
                raise AccountError('legacy', 'บัญชีเดิมใช้ show/ช่องจาก config.json — ไม่แก้ที่นี่ (ค่าที่ใช้อยู่ไม่ถูกแตะ)', 409)
            show_id = (show_id or '').strip()
            if not re.match(r'^[A-Za-z0-9._-]{8,64}$', show_id):
                raise AccountError('bad show id', 'รหัส show ไม่ถูกต้อง')
            if not isinstance(channels, dict) or not channels:
                raise AccountError('no channels', 'ต้องจับคู่อย่างน้อย 1 ช่อง')
            clean = {}
            for role, cid in channels.items():
                if cid in (None, '', 0):
                    continue
                if not ROLE_RE.match(str(role)):
                    raise AccountError('bad role', f'ชื่อบทบาท "{role}" ไม่ถูกต้อง (a-z 0-9 _ , 2-24 ตัว)')
                try:
                    clean[str(role)] = int(cid)
                except Exception:
                    raise AccountError('bad channel id', f'รหัสช่องของ {role} ไม่ถูกต้อง')
            if not clean:
                raise AccountError('no channels', 'ต้องจับคู่อย่างน้อย 1 ช่อง')
            if len(set(clean.values())) != len(clean):
                raise AccountError('duplicate channel', 'เลือกช่องเดียวกันซ้ำกับหลายบทบาทไม่ได้')
            if aid == self.active and self._busy():
                raise AccountError('live', 'กำลังไลฟ์/จบรายการอยู่ — แก้การจับคู่ช่องตอนนี้ไม่ได้', 409)
            r['show_id'], r['channels'] = show_id, clean
            try:
                r['show_title'] = next((s['title'] for s in (self.options(aid)['shows']) if s['show_id'] == show_id), r.get('show_title') or '')
            except Exception:
                pass
            self._save()
            if aid == self.active:
                self._apply_active_runtime()
        log('restream accounts: mapping saved', aid, 'channels', len(clean))
        return self.view(aid)

    # ---------------------------------------------------------------- active account
    def _busy(self):
        E = self.engine
        n = getattr(E, 'night', None) if E else None
        if not n:
            return False
        return n.get('status') in ('live', 'live(dry)', 'ending') or (E.started(n) and n.get('status') != 'done')

    def _armed(self):
        E = self.engine
        n = getattr(E, 'night', None) if E else None
        return bool(n and n.get('armed') and n.get('status') not in ('done', 'cancelled', 'missed', 'disarmed'))

    def apply(self, cfg):
        """Startup overlay BEFORE the engine/Restream objects are built. config.json on disk is never touched."""
        aid = self.active
        try:
            if aid != LEGACY_ID:
                if aid not in self.reg['accounts'] or not self.has_tokens(aid) or not self.mapping_ok(aid):
                    raise AccountError('x', 'x')
        except AccountError:
            log('restream accounts: active account', aid, 'unusable -> falling back to the original account')
            self.reg['active'] = LEGACY_ID
            self._save()
            aid = LEGACY_ID
        if aid != LEGACY_ID:        # the original account: cfg is already exactly config.json - leave it untouched
            self._overlay(cfg, aid)
        return aid

    def _overlay(self, cfg, aid):
        show, ch = self.mapping(aid)
        rc = cfg['restream']
        rc['show_id'], rc['channels'] = show, ch
        rc['cred_dir'] = str(self.account_dir(aid)) if aid != LEGACY_ID else self._disk_restream_cfg().get('cred_dir', '')

    def bind(self, engine):
        self.engine = engine
        self.cfg = engine.cfg
        self._apply_runtime_flags()

    def _apply_runtime_flags(self):
        rs = getattr(self.engine, 'rs', None)
        if rs is not None and hasattr(rs, 'use_account'):
            aid = self.active
            rs.local_grant = aid != LEGACY_ID
            rs.use_env_secret = aid == LEGACY_ID

    def _apply_active_runtime(self):
        """Point the running engine's Restream client + cfg at the active account (caller holds no engine lock)."""
        E = self.engine
        aid = self.active
        self._overlay(self.cfg, aid)
        if E is not None:
            with E.lock:
                rs = E.rs
                if hasattr(rs, 'use_account'):
                    rs.use_account(self.account_dir(aid), self.cfg['restream']['show_id'], self.cfg['restream']['channels'],
                                   local_grant=aid != LEGACY_ID)
                E.chan, E.chan_at, E.chan_err = {}, 0, None

    def activate(self, aid, confirm=None):
        with self.lock:
            r = self.rec(aid)
            if aid == self.active:
                return {'ok': True, 'active': aid, 'note': 'already active'}
            if not self.has_tokens(aid):
                raise AccountError('not connected', 'บัญชีนี้ยังไม่ได้เชื่อมต่อ — กด "เชื่อมต่อบัญชี Restream" ก่อน', 409)
            if not self.mapping_ok(aid):
                raise AccountError('mapping incomplete', 'ยังไม่ได้เลือก show และจับคู่ช่อง — ตั้งค่าให้ครบก่อนสลับใช้งาน', 409)
            if self._busy():
                raise AccountError('live', 'กำลังไลฟ์/จบรายการอยู่ — สลับบัญชีตอนนี้ไม่ได้ (รอให้จบก่อน)', 409)
            if self._armed() and confirm != 'SWITCH':
                raise AccountError('armed', 'มีรายการที่ arm ไว้แล้ว — การสลับบัญชีจะเปลี่ยน show/ช่องของรายการนั้น ถ้าแน่ใจให้ยืนยันอีกครั้ง', 409)
            # the target token must really work before it becomes the account used by flows
            try:
                self._get(aid, '/channel/all')
            except Exception as e:
                raise AccountError('token check failed', 'ตรวจโทเคนของบัญชีปลายทางไม่ผ่าน: ' + self._err_text(e), 409)
            prev = self.active
            self.reg['active'] = aid
            self._save()
            self._apply_active_runtime()
            self._rest.clear()
        log('restream accounts: active account', prev, '->', aid)
        return {'ok': True, 'active': aid, 'previous': prev}

    # ---------------------------------------------------------------- config.json protection
    def cfg_for_save(self, cfg):
        """What gets written to config.json: if an added account is active, its show/channels/cred_dir are an
        in-memory overlay - the original values are kept exactly as they are on disk."""
        if self.active == LEGACY_ID:
            return cfg
        out = copy.deepcopy(cfg)
        disk = self._disk_restream_cfg()
        for k in ('show_id', 'channels', 'cred_dir'):
            out['restream'][k] = disk.get(k)
        return out

    def filter_config_body(self, body):
        if self.active != LEGACY_ID and isinstance(body.get('restream'), dict):
            body = dict(body)
            body['restream'] = {k: v for k, v in body['restream'].items() if k not in ('show_id', 'channels', 'cred_dir')}
        return body

    # ---------------------------------------------------------------- live status panel
    def _rest_snapshot(self, aid):
        c = self._rest.get(aid)
        now = time.time()
        if c and now - c['at'] < c.get('ttl', REST_TTL):
            return c
        out = {'at': now, 'ttl': REST_TTL, 'channels': None, 'events': None, 'errors': {}}
        for key, path in (('channels', '/channel/all'), ('events', '/events/in-progress')):
            try:
                r = self._get(aid, path, allow_refresh=False if aid == LEGACY_ID else None)
                out[key] = r if isinstance(r, list) else []
            except Exception as e:
                out['errors'][key] = self._err_text(e) if not isinstance(e, AccountError) else e.th
                if isinstance(e, urllib.error.HTTPError) and e.code == 429:
                    out['ttl'] = 30.0
                if c and c.get(key) is not None:
                    out[key] = c[key]; out.setdefault('stale', []).append(key)
        self._rest[aid] = out
        return out

    def _ensure_profile(self, aid):
        if aid in self._profile or aid in self._profile_tried or not self.has_tokens(aid):
            return
        self._profile_tried.add(aid)
        try:
            p = self._get(aid, '/profile', allow_refresh=False) or {}
            self._profile[aid] = {'username': p.get('username'), 'id': p.get('id')}
        except Exception:
            pass

    def panel(self):
        aid = self.active
        now = time.time()
        self._ensure_profile(aid)
        rs_ = self._rest_snapshot(aid)
        self.feed.touch(aid)
        snap = self.feed.snapshot()
        show, mapped = self.mapping(aid)
        role_of = {str(v): k for k, v in mapped.items()}
        pl = self.platforms()
        events = [e for e in (rs_['events'] or []) if isinstance(e, dict)]
        ev_main = next((e for e in events if e.get('showId') == show), events[0] if events else None)
        dest = {}
        for e in events:
            for d in (e.get('destinations') or []):
                if isinstance(d, dict) and d.get('channelId') is not None:
                    dest[str(d['channelId'])] = d.get('externalUrl')
        ws_ok = snap['connected']

        def kb(x):
            return round(x / 1000.0, 1) if isinstance(x, (int, float)) else None
        inc = snap['incoming']
        ingest = {'state': None, 'bitrate_kbps': None, 'video_kbps': None, 'audio_kbps': None, 'fps': None, 'width': None,
                  'height': None, 'resolution': None, 'codec_video': None, 'codec_audio': None, 'loss_rate': None,
                  'keyframe_interval': None, 'uptime_s': None, 'updated_ago_s': None}
        if inc:
            fresh = now - inc['at'] < STALE_S
            ingest.update({'state': 'receiving' if fresh else 'stale', 'bitrate_kbps': kb(inc['bitrate_total']),
                           'video_kbps': kb(inc['bitrate_video']), 'audio_kbps': kb(inc['bitrate_audio']), 'fps': inc['fps'],
                           'width': inc['width'], 'height': inc['height'], 'codec_video': inc['codec_video'],
                           'codec_audio': inc['codec_audio'], 'loss_rate': inc['loss_rate'],
                           'keyframe_interval': inc['keyframe_interval'], 'updated_ago_s': int(now - inc['at']),
                           'uptime_s': int(now - inc['created_at']) if isinstance(inc.get('created_at'), (int, float)) else None})
            if inc['width'] and inc['height']:
                ingest['resolution'] = f"{inc['width']}x{inc['height']}"
        elif ws_ok:
            ingest['state'] = 'none'
        rows, seen = [], set()
        for c in (rs_['channels'] or []):
            if not isinstance(c, dict) or c.get('id') is None:
                continue
            seen.add(str(c['id']))
            rows.append(self._row(c, str(c['id']), role_of, pl, snap, dest, ws_ok, now))
        for cid, role in role_of.items():
            if cid not in seen and rs_['channels'] is not None:
                rows.append({'id': int(cid), 'name': None, 'role': role, 'role_th': ROLES.get(role, role), 'mapped': True,
                             'missing': True, 'enabled': None, 'state': None, 'state_th': 'ไม่พบช่องนี้ในบัญชี'})
        order = list(ROLES)
        rows.sort(key=lambda r: (not r.get('mapped'), order.index(r['role']) if r.get('role') in order else 99, str(r.get('role') or ''), str(r.get('name') or '')))
        ev = None
        if ev_main:
            st = ev_main.get('startedAt')
            ev = {'id': ev_main.get('id'), 'title': ev_main.get('title'), 'status': ev_main.get('status'), 'show_id': ev_main.get('showId'),
                  'started_at': st, 'uptime_s': int(now - st) if isinstance(st, (int, float)) else None,
                  'is_mapped_show': ev_main.get('showId') == show}
        return {'ok': rs_['channels'] is not None, 'at': iso(now), 'now': now, 'refresh_s': 5,
                'account': {'id': aid, 'label': self.rec(aid).get('label'), 'username': self.view(aid)['username']},
                'show_id': show, 'ingest': ingest, 'event': ev, 'events_in_progress': len(events), 'channels': rows,
                'sources': {'rest': 'ok' if not rs_['errors'] else 'error', 'rest_errors': rs_['errors'], 'rest_age_s': round(now - rs_['at'], 1),
                            'ws': 'connected' if ws_ok else ('error' if snap['error'] else 'connecting'), 'ws_error': snap['error'],
                            'ws_last_msg_ago_s': int(now - snap['last_msg_at']) if snap['last_msg_at'] else None}}

    def _row(self, c, cid, role_of, pl, snap, dest, ws_ok, now):
        role = role_of.get(cid)
        enabled = c.get('enabled', c.get('active'))
        og, stt = snap['outgoing'].get(cid), snap['statuses'].get(cid)
        if og and now - og['at'] > STALE_S:
            og = None
        if stt and now - stt['at'] > STALE_S:
            stt = None
        status = (og or {}).get('status')
        if enabled is False:
            state, th = 'off', 'ปิด'
        elif status == 'CONNECTED':
            state, th = 'streaming', 'กำลังสตรีม'
        elif status == 'CONNECTING':
            state, th = 'connecting', 'กำลังเชื่อมต่อ'
        elif status == 'DISCONNECTED':
            state, th = 'disconnected', 'หลุด/ไม่เชื่อมต่อ'
        elif enabled is True and ws_ok:
            state, th = 'waiting', 'เปิดอยู่ · ยังไม่มีสัญญาณออก'
        else:
            state, th = None, None
        return {'id': c.get('id'), 'name': c.get('displayName'), 'platform_id': c.get('streamingPlatformId'),
                'platform': pl.get(c.get('streamingPlatformId')), 'role': role, 'role_th': ROLES.get(role) if role else None,
                'mapped': bool(role), 'enabled': enabled, 'state': state, 'state_th': th,
                'out_status': status, 'out_bitrate_kbps': round(og['bitrate'] / 1000.0, 1) if og and isinstance(og.get('bitrate'), (int, float)) else None,
                'buffered_bytes': (og or {}).get('buffered_bytes'),
                'viewers': (stt or {}).get('viewers'), 'online': (stt or {}).get('online'),
                'platform_title': (stt or {}).get('title'), 'watch_url': dest.get(cid), 'channel_url': c.get('url'),
                'updated_ago_s': int(now - og['at']) if og else None}


# ---------------------------------------------------------------- module singleton
_ACC = None


def init(cfg):
    global _ACC
    _ACC = Accounts(cfg)
    return _ACC


def get(cfg=None):
    global _ACC
    if _ACC is None:
        _ACC = Accounts(cfg or common.load_config())
    return _ACC
