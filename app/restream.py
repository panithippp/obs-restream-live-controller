"""Restream REST client + token keeper (stdlib). Never prints or logs tokens/secrets;
only 8-char sha256 fingerprints.

Token policy (one OAuth grant shared by every copy of tokens.json):
  * A refresh revokes every other copy's access token and may rotate the refresh token.
  * Exactly ONE host refreshes: config host_role == 'active' AND token_refresher == True.
  * Everyone else never refreshes, except the end-sequence OFF path after `last_resort_after`
    seconds of 401s (rate-limited 120 s across processes, logged to refresh.log), same as
    ~/GrokOBS/channels_off.py.
  * Refresh = file lock (tokens.json.lock, same lock as channels_off.py) -> re-read ->
    skip if another process already refreshed -> POST /oauth/token -> atomic 0600 write.
"""
import os, json, time, base64, hashlib, urllib.request, urllib.parse, urllib.error
from pathlib import Path
from common import FileLock, atomic_write, read_json, grokobs_dir, log

# Base URLs can be overridden (tests point them at a local fake Restream); defaults are the real endpoints.
API = os.environ.get('RESTREAM_API_BASE', 'https://api.restream.io/v2/user')
OAUTH_TOKEN_URL = os.environ.get('RESTREAM_OAUTH_TOKEN_URL', 'https://api.restream.io/oauth/token')


class AuthStale(Exception):
    pass


def fp(x):
    return hashlib.sha256((x or '').encode()).hexdigest()[:8]


class Restream:
    def __init__(self, cfg, host_name='mac'):
        self.cfg = cfg
        rc = cfg['restream']
        self.dir = Path(rc.get('cred_dir') or (grokobs_dir() / '.restream'))
        self.tok_path = self.dir / 'tokens.json'
        self.show = rc['show_id']
        self.ch = rc['channels']
        self.host_name = host_name
        self.allow_last_resort = False
        self._last_refresh = 0.0
        self.last_error = None
        self.auth_ok = None
        self.local_grant = False       # True for accounts connected through this app's own OAuth flow (v3.5)
        self.use_env_secret = True     # RESTREAM_CLIENT_SECRET env applies to the original (legacy) account only

    # ---- credentials ----
    def _read(self, name):
        p = self.dir / name
        return p.read_text(encoding='utf-8').strip() if p.is_file() else ''

    def tok(self):
        return json.load(open(self.tok_path, encoding='utf-8'))

    def is_refresher(self):
        if self.local_grant:     # grant lives only in this app's data dir -> this app must keep it alive
            return True
        return self.cfg.get('host_role') == 'active' and bool(self.cfg.get('token_refresher'))

    def probe_channel_id(self):
        return self.ch.get('yt_main') or next(iter(self.ch.values()), None)

    def use_account(self, cred_dir, show_id, channels, local_grant=False):
        """v3.5: point this client at another account's credential dir / show / channels (in place)."""
        self.dir = Path(cred_dir)
        self.tok_path = self.dir / 'tokens.json'
        self.show = show_id
        self.ch = channels
        self.local_grant = bool(local_grant)
        self.use_env_secret = not local_grant
        self._last_refresh = 0.0
        self.last_error = None
        self.auth_ok = None

    def info(self, probe=False):
        try:
            t = self.tok()
        except Exception as e:
            return {'ok': False, 'error': f'no tokens.json ({type(e).__name__})', 'path': str(self.tok_path)}
        saved = t.get('_saved_at') or int(os.path.getmtime(self.tok_path))
        exp_in = int(t.get('expires_in') or t.get('accessTokenExpiresIn') or 3600)
        out = {'path': str(self.tok_path), 'saved_at': saved, 'saved_by': t.get('_saved_by', '?'),
               'access_fp': fp(t.get('access_token')), 'refresh_fp': fp(t.get('refresh_token')),
               'access_expires_at': saved + exp_in, 'access_remaining_s': int(saved + exp_in - time.time()),
               'refresher_here': self.is_refresher(),
               'secret_present': bool(self._read('client_secret') or self._read('sk')),
               'client_id_present': bool(self._read('client_id'))}
        if probe:
            try:
                self.call('GET', f"{API}/channel/{self.probe_channel_id()}", allow_refresh=False)
                out['access_works'] = True
            except AuthStale:
                out['access_works'] = 'HTTP401'
            except Exception as e:
                out['access_works'] = type(e).__name__
        return out

    def refresh(self, stale_access=None, reason='', force=False, min_remaining_s=None):
        """Locked refresh (same tokens.json.lock as channels_off.py / box channels.py, fcntl.flock).
        Rotation-safe: re-read under the lock, skip if another process already rotated it, keep the old
        refresh_token if the server does not return a new one, backup -> tokens.json.prev, atomic write 0600."""
        with FileLock(str(self.tok_path) + '.lock'):
            t = self.tok()
            if stale_access and t.get('access_token') != stale_access:
                return 'skipped (already refreshed/synced by another process)'
            if min_remaining_s is not None:
                saved = t.get('_saved_at') or int(os.path.getmtime(self.tok_path))
                if saved + int(t.get('expires_in') or 3600) - time.time() >= min_remaining_s:
                    return 'skipped (a fresh copy is already on disk)'
            if time.time() - self._last_refresh < (20 if force else 120) or (
                    not force and t.get('_saved_at') and time.time() - t['_saved_at'] < 60 and not self.is_refresher()):
                raise AuthStale('refresh rate-limited')
            cid, sec = self._read('client_id'), ((os.environ.get('RESTREAM_CLIENT_SECRET') if self.use_env_secret else '') or self._read('client_secret') or self._read('sk'))
            if not cid or not sec:
                raise AuthStale('client_id/client_secret missing in ' + str(self.dir))
            self._last_refresh = time.time()
            auth = base64.b64encode(f'{cid}:{sec}'.encode()).decode()
            data = urllib.parse.urlencode({'grant_type': 'refresh_token', 'refresh_token': t['refresh_token']}).encode()
            req = urllib.request.Request(OAUTH_TOKEN_URL, data=data,
                                         headers={'Authorization': 'Basic ' + auth,
                                                  'Content-Type': 'application/x-www-form-urlencoded'})
            r = json.load(urllib.request.urlopen(req, timeout=20))
            if not r.get('access_token'):
                raise AuthStale('refresh returned no access_token')
            prev_fp = fp(t.get('access_token'))
            try:
                atomic_write(self.dir / 'tokens.json.prev', json.dumps(t), 0o600)
            except Exception:
                pass
            for k in ('access_token', 'refresh_token', 'expires_in'):
                if k in r:
                    t[k] = r[k]
            if 'access_token' in r:
                t['accessToken'] = r['access_token']
            if 'refresh_token' in r:
                t['refreshToken'] = r['refresh_token']
            t['_saved_at'] = int(time.time())
            t['_saved_by'] = f'{self.host_name}-engine' + ('' if self.is_refresher() else ('-manual' if force else '-last-resort'))
            t['_prev_access_fp'] = prev_fp
            atomic_write(self.tok_path, json.dumps(t), 0o600)
            line = time.strftime('%Y-%m-%d %H:%M:%S ') + f"REFRESH by {t['_saved_by']} reason={reason} new access_fp={fp(t.get('access_token'))}\n"
            try:
                with open(self.dir / 'refresh.log', 'a', encoding='utf-8') as f:
                    f.write(line)
            except Exception:
                pass
            log('token refreshed', t['_saved_by'], 'fp', fp(t.get('access_token')), reason)
            return 'refreshed'

    def refresh_if_due(self, min_remaining_s, reason='scheduled'):
        """Active refresher only: refresh when the access token has < min_remaining_s left."""
        if not self.is_refresher():
            return 'not refresher'
        i = self.info()
        if i.get('access_remaining_s', 0) >= min_remaining_s:
            return 'fresh enough'
        return self.refresh(reason=reason, min_remaining_s=min_remaining_s)

    def call(self, method, url, body=None, allow_refresh=True, _retry=True):
        at = self.tok()['access_token']
        req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                     headers={'Authorization': 'Bearer ' + at, 'Content-Type': 'application/json'})
        try:
            raw = urllib.request.urlopen(req, timeout=15).read()
            self.auth_ok = True
            return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 401 and _retry:
                if self.tok().get('access_token') != at:
                    return self.call(method, url, body, allow_refresh, False)
                if allow_refresh and (self.is_refresher() or self.allow_last_resort):
                    self.refresh(at, reason='401 ' + ('refresher' if self.is_refresher() else 'last-resort'))
                    return self.call(method, url, body, allow_refresh, False)
                self.auth_ok = False
                raise AuthStale('access token rejected (401); this host may not refresh')
            raise

    def ensure_token(self):
        """Probe before a Restream write. On 401: re-read tokens.json from disk (a newer synced copy wins);
        then, if allowed (refresher, or last-resort enabled), one locked refresh. Raises AuthStale otherwise."""
        self.call('GET', f"{API}/channel/{self.probe_channel_id()}")
        return True

    # ---- endpoints ----
    def channel(self, cid):
        return self.call('GET', f'{API}/channel/{cid}') or {}

    def set_active(self, cid, active):
        return self.call('PATCH', f'{API}/channel/{cid}', {'active': bool(active)})

    def channels_status(self):
        rb = {}
        for name, cid in self.ch.items():
            d = self.channel(cid)
            rb[str(cid)] = {'name': name, 'display': d.get('displayName'), 'active': d.get('active'),
                            'event_url': d.get('event_url')}
        return rb

    def channel_meta(self, cid):
        return self.call('GET', f'{API}/channel-meta/{cid}') or {}

    def set_channel_meta(self, cid, title, description):
        return self.call('PATCH', f'{API}/channel-meta/{cid}', {'title': title, 'description': description})

    def in_progress_event(self):
        r = self.call('GET', f'{API}/events/in-progress')
        for e in (r if isinstance(r, list) else []):
            if e.get('showId') == self.show:
                return e
        return None

    def upcoming_show_events(self):
        r = self.call('GET', f'{API}/events/upcoming')
        return [e for e in (r if isinstance(r, list) else []) if e.get('showId') == self.show]

    def event(self, eid):
        return self.call('GET', f'{API}/events/{eid}') or {}

    def patch_event(self, eid, title, description):
        # never creates events; edits exactly one existing event by id
        return self.call('PATCH', f'{API}/events/{eid}', {'title': title, 'description': description})
