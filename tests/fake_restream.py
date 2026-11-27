"""Fake Restream for tests (stdlib): OAuth login/token endpoints, REST v2 (profile, channels, events, platforms) and the
streaming WebSocket. Several 'users' - each developer app (client_id) maps to one user.
Admin (test only): POST /_admin {op:...}  -> live on/off, expire access tokens, count requests."""
import json, time, threading, base64, hashlib, struct, secrets, urllib.parse, socketserver, os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
CLIENTS = {'client-id-AAAA1111': ('secret-AAAA-1111-xxxxxxxx', 'u1'), 'client-id-BBBB2222': ('secret-BBBB-2222-xxxxxxxx', 'u2')}
USERS = {
    'u1': {'id': 7001, 'username': 'alice_stream', 'show': 'show-u1-0000aaaa-0000',
           'channels': [(1001, 5, 'ช่อง A YouTube', True), (1002, 5, 'ช่อง B YouTube', True), (1003, 25, 'Facebook เพจ', True), (1004, 1, 'Twitch เก่า', False)]},
    'u2': {'id': 7002, 'username': 'bob_live', 'show': 'show-u2-0000bbbb-0000',
           'channels': [(2001, 5, 'Bob YouTube', True), (2002, 25, 'Bob Facebook', False), (2003, 5, 'Bob YouTube 2', False)]},
}


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.codes, self.access, self.refresh = {}, {}, {}
        self.live = {'u1': False, 'u2': False}
        self.enabled = {u: {c[0]: c[3] for c in d['channels']} for u, d in USERS.items()}
        self.counts = {}
        self.n = 0
        self.rate_limit = False
        self.ws_msgs = 0

    def tok(self, kind):
        self.n += 1
        return f'{kind}-{self.n}-{secrets.token_hex(6)}'


ST = State()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _j(self, code, obj, headers=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def _user(self):
        a = self.headers.get('Authorization') or ''
        t = a[7:] if a.startswith('Bearer ') else ''
        r = ST.access.get(t)
        if not r or r['exp'] < time.time():
            self._j(401, {'error': {'statusCode': 401, 'status': 401, 'code': 401, 'message': 'Invalid token: access token is invalid', 'name': 'invalid_token'}})
            return None
        return r['user']

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query)); p = u.path
        ST.counts[p] = ST.counts.get(p, 0) + 1
        if p == '/login':
            cid = q.get('client_id')
            if cid not in CLIENTS:
                return self._j(400, {'error': 'unknown client'})
            code = 'code-' + secrets.token_hex(8)
            ST.codes[code] = {'client': cid, 'redirect_uri': q.get('redirect_uri')}
            loc = q['redirect_uri'] + ('&' if '?' in q['redirect_uri'] else '?') + urllib.parse.urlencode({'code': code, 'scope': 'profile.read channels.read stream.read', 'state': q.get('state', '')})
            self.send_response(302); self.send_header('Location', loc); self.send_header('Content-Length', '0'); self.end_headers(); return
        if p == '/ws':
            return self._ws(q)
        if p == '/v2/platform/all':
            return self._j(200, [{'id': 1, 'name': 'Twitch'}, {'id': 5, 'name': 'Youtube'}, {'id': 25, 'name': 'Facebook'}])
        if not p.startswith('/v2/user/'):
            return self._j(404, {})
        user = self._user()
        if not user:
            return
        if ST.rate_limit and p != '/v2/user/profile':
            return self._j(429, {'error': {'message': 'Too many requests'}})
        d = USERS[user]
        r = p[len('/v2/user/'):]
        if r == 'profile':
            return self._j(200, {'id': d['id'], 'username': d['username'], 'email': 'x@example.com', 'organizationId': None})
        if r == 'channel/all':
            return self._j(200, [{'id': c[0], 'streamingPlatformId': c[1], 'embedUrl': 'https://e/%d' % c[0], 'url': 'https://ch/%d' % c[0],
                                  'identifier': 'id%d' % c[0], 'displayName': c[2], 'enabled': ST.enabled[user][c[0]]} for c in d['channels']])
        if r.startswith('channel/'):
            cid = int(r.split('/')[1])
            c = next((c for c in d['channels'] if c[0] == cid), None)
            if not c:
                return self._j(404, {})
            return self._j(200, {'id': cid, 'user_id': d['id'], 'service_id': c[1], 'event_url': 'https://watch/%d' % cid, 'active': ST.enabled[user][cid], 'display_name': c[2]})
        if r == 'events/in-progress':
            if not ST.live[user]:
                return self._j(200, [])
            return self._j(200, [self._ev(user, 'in-progress', started=int(time.time()) - 125)])
        if r == 'events/upcoming':
            e = self._ev(user, 'upcoming'); e['id'] = 'ev-up-' + user; e['title'] = 'RERUN ถัดไป'
            return self._j(200, [e])
        if r == 'events/history':
            e = self._ev(user, 'finished', started=int(time.time()) - 90000); e['id'] = 'ev-hist-' + user; e['title'] = 'RERUN ครั้งก่อน'
            e2 = self._ev(user, 'finished', started=int(time.time()) - 190000); e2['showId'] = 'show-other-0000zzzz'; e2['id'] = 'ev-h2'; e2['title'] = 'งานอื่น'
            return self._j(200, {'items': [e, e2], 'pagination': {'pages_total': 1, 'page': 1, 'limit': 50}})
        return self._j(404, {})

    def _ev(self, user, status, started=None):
        d = USERS[user]
        dest = [{'id': 'd%d' % c[0], 'channelId': c[0], 'streamingPlatformId': c[1], 'externalUrl': 'https://watch.example/%d' % c[0]}
                for c in d['channels'] if ST.enabled[user][c[0]]] if status == 'in-progress' else []
        return {'id': 'ev-live-' + user, 'showId': d['show'], 'status': status, 'title': 'RERUN live', 'description': 'd', 'isInstant': False,
                'isRecordOnly': False, 'coverUrl': None, 'scheduledFor': started, 'startedAt': started, 'finishedAt': None, 'destinations': dest}

    def do_POST(self):
        u = urllib.parse.urlparse(self.path); p = u.path
        ST.counts[p] = ST.counts.get(p, 0) + 1
        n = int(self.headers.get('Content-Length') or 0); raw = self.rfile.read(n).decode()
        if p == '/_admin':
            b = json.loads(raw or '{}'); op = b.get('op')
            if op == 'live':
                ST.live[b['user']] = bool(b['on'])
            elif op == 'enable':
                ST.enabled[b['user']][int(b['channel'])] = bool(b['on'])
            elif op == 'expire':
                for v in ST.access.values():
                    if not b.get('user') or v['user'] == b['user']:
                        v['exp'] = 0
            elif op == 'counts':
                return self._j(200, ST.counts)
            elif op == 'reset_counts':
                ST.counts.clear()
            elif op == 'rate_limit':
                ST.rate_limit = bool(b['on'])
            elif op == 'ws_msgs':
                return self._j(200, {'n': ST.ws_msgs})
            return self._j(200, {'ok': True})
        if p == '/oauth/token':
            a = self.headers.get('Authorization') or ''
            try:
                cid, sec = base64.b64decode(a[6:]).decode().split(':', 1)
            except Exception:
                return self._j(401, {'error': {'message': 'bad basic auth'}})
            if cid not in CLIENTS or CLIENTS[cid][0] != sec:
                return self._j(401, {'error': {'message': 'Invalid client', 'name': 'invalid_client'}})
            f = dict(urllib.parse.parse_qsl(raw))
            if f.get('grant_type') == 'authorization_code':
                c = ST.codes.pop(f.get('code'), None)
                if not c or c['client'] != cid or c['redirect_uri'] != f.get('redirect_uri'):
                    return self._j(400, {'error': {'message': 'Invalid grant: authorization code is invalid', 'name': 'invalid_grant'}})
                user = CLIENTS[cid][1]
            elif f.get('grant_type') == 'refresh_token':
                r = ST.refresh.pop(f.get('refresh_token'), None)
                if not r or r['client'] != cid:
                    return self._j(400, {'error': {'message': 'Invalid grant: refresh token is invalid', 'name': 'invalid_grant'}})
                user = r['user']
            else:
                return self._j(400, {})
            at, rt = ST.tok('AT'), ST.tok('RT')
            ST.access[at] = {'user': user, 'exp': time.time() + 3600}
            ST.refresh[rt] = {'user': user, 'client': cid}
            return self._j(200, {'access_token': at, 'expires_in': 3600, 'refresh_token': rt, 'scope': 'profile.read channels.read stream.read',
                                 'token_type': 'Bearer', 'accessToken': at, 'refreshToken': rt})
        return self._j(404, {})

    # ---- websocket
    def _ws(self, q):
        r = ST.access.get(q.get('accessToken'))
        if not r or r['exp'] < time.time():
            self.send_response(401); self.send_header('Content-Length', '0'); self.end_headers(); return
        key = self.headers.get('Sec-WebSocket-Key')
        acc = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        self.send_response(101); self.send_header('Upgrade', 'websocket'); self.send_header('Connection', 'Upgrade')
        self.send_header('Sec-WebSocket-Accept', acc); self.end_headers()
        user = r['user']; d = USERS[user]
        def send(obj):
            b = json.dumps(obj).encode()
            h = bytes([0x81]) + (bytes([len(b)]) if len(b) < 126 else bytes([126]) + struct.pack('>H', len(b)))
            self.wfile.write(h + b); self.wfile.flush(); ST.ws_msgs += 1
        sent_in, sent_out = [False], set()
        try:
            for i in range(600):
                if not ST.live[user] and sent_in[0]:
                    send({'action': 'deleteIncoming', 'userId': d['id'], 'eventId': 'ev-live-' + user, 'createdAt': 1, 'suid': 's'}); sent_in[0] = False
                for c in d['channels']:
                    if c[0] in sent_out and not (ST.live[user] and ST.enabled[user][c[0]]):
                        send({'action': 'deleteOutgoing', 'userId': d['id'], 'eventId': 'e', 'platformId': c[1], 'channelId': c[0], 'createdAt': 1}); sent_out.discard(c[0])
                if ST.live[user]:
                    sent_in[0] = True
                    sent_out |= {c[0] for c in d['channels'] if ST.enabled[user][c[0]]}
                    send({'action': 'updateIncoming', 'userId': d['id'], 'eventId': 'ev-live-' + user, 'createdAt': int(time.time()) - 125, 'suid': 's',
                          'streaming': {'fps': 29.97, 'keyframeInterval': 2, 'lossRate': 0, 'bitrate': {'total': 2512000, 'audio': 128000, 'video': 2384000},
                                        'codec': {'audio': 'aac', 'video': 'h264'}, 'profileAndLevel': 'high', 'height': 720, 'width': 1280}})
                    for c in d['channels']:
                        if ST.enabled[user][c[0]]:
                            send({'action': 'updateOutgoing', 'userId': d['id'], 'eventId': 'ev-live-' + user, 'platformId': c[1], 'channelId': c[0],
                                  'createdAt': int(time.time()) - 120, 'channelIdentifier': 'x', 'eventIdentifier': 'y',
                                  'streaming': {'status': 'CONNECTED' if c[0] % 2 else 'CONNECTING', 'bitrate': 2400000, 'bufferedBytes': 1024}})
                            send({'action': 'updateStatuses', 'userId': d['id'], 'eventId': 'ev-live-' + user, 'platformId': c[1], 'channelId': c[0],
                                  'createdAt': 1, 'updatedAt': int(time.time()), 'channelIdentifier': 'x', 'eventIdentifier': 'y', 'channelViews': None,
                                  'followers': None, 'gameTitle': None, 'online': True, 'streamViews': None, 'title': 'T', 'viewers': 7 if c[1] == 5 else None})
                time.sleep(1)
        except Exception:
            pass
        self.close_connection = True


class TS(ThreadingHTTPServer):
    daemon_threads = True


def start(port):
    s = TS(('127.0.0.1', port), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


if __name__ == '__main__':
    import sys
    start(int(sys.argv[1]) if len(sys.argv) > 1 else 18950)
    while True:
        time.sleep(3600)
