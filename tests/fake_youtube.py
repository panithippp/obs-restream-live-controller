"""Fake YouTube (Google OAuth token + Data API v3 live subset) for tests. All keys/tokens are generated at runtime.
Admin (test only): POST /_admin {op:...}: code | stream_active | stream_inactive | revoke | quota | no_live | state | counts"""
import json, os, time, threading, secrets, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLIENT = tuple(os.environ['FAKE_YT_CLIENT'].split(':')) if os.environ.get('FAKE_YT_CLIENT') else ('fake-client-' + secrets.token_hex(4), 'fake-secret-' + secrets.token_hex(8))


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.codes, self.access, self.refresh = {}, {}, set()
        self.streams, self.bcasts = {}, {}
        self.counts, self.n = {}, 0
        self.quota = False; self.no_live = False; self.revoked = False
        self.thumbs = {}   # video id -> (bytes len, content type)
        self.stream_active = False
        self.log = []


ST = State()


def _id(p):
    ST.n += 1
    return f'{p}{ST.n}{secrets.token_hex(3)}'


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _j(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def _err(self, code, reason, msg='error'):
        self._j(code, {'error': {'code': code, 'message': msg, 'errors': [{'reason': reason, 'message': msg}]}})

    def _auth(self):
        a = self.headers.get('Authorization') or ''
        t = a[7:] if a.startswith('Bearer ') else ''
        r = ST.access.get(t)
        if not r or r < time.time():
            self._err(401, 'authError', 'Invalid Credentials'); return False
        if ST.quota:
            self._err(403, 'quotaExceeded', 'quota'); return False
        return True

    def _body(self):
        n = int(self.headers.get('Content-Length') or 0)
        return self.rfile.read(n) if n else b''

    def _bc_view(self, b):
        return {'id': b['id'], 'snippet': b['snippet'], 'status': {'lifeCycleStatus': b['life'], 'privacyStatus': b['privacy']},
                'contentDetails': {'boundStreamId': b.get('stream'), 'enableAutoStart': b['auto']}}

    def _st_view(self, s):
        return {'id': s['id'], 'snippet': {'title': s['title']}, 'status': {'streamStatus': 'active' if ST.stream_active else 'inactive',
                'healthStatus': {'status': 'good' if ST.stream_active else 'noData'}},
                'cdn': {'ingestionInfo': {'streamName': s['key'], 'ingestionAddress': 'rtmp://fake.example/live2', 'rtmpsIngestionAddress': 'rtmps://fake.example:443/live2'}}}

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query)); p = u.path
        ST.counts[p] = ST.counts.get(p, 0) + 1
        if p == '/_admin':
            return self._j(200, {'counts': ST.counts})
        if not self._auth():
            return
        if p == '/youtube/v3/channels':
            return self._j(200, {'items': [{'id': 'UCfake1234', 'snippet': {'title': 'ช่องทดสอบ'}}]})
        if p == '/youtube/v3/liveStreams':
            its = [self._st_view(s) for s in ST.streams.values() if s['id'] == q.get('id')]
            return self._j(200, {'items': its})
        if p == '/youtube/v3/liveBroadcasts':
            its = [self._bc_view(b) for b in ST.bcasts.values() if b['id'] == q.get('id')]
            return self._j(200, {'items': its})
        self._err(404, 'notFound')

    def do_POST(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query)); p = u.path
        ST.counts[p] = ST.counts.get(p, 0) + 1
        raw = self._body()
        if p == '/token':
            f = dict(urllib.parse.parse_qsl(raw.decode()))
            if (f.get('client_id'), f.get('client_secret')) != CLIENT:
                return self._j(401, {'error': 'invalid_client'})
            if f.get('grant_type') == 'authorization_code':
                if f.get('code') not in ST.codes:
                    return self._j(400, {'error': 'invalid_grant', 'error_description': 'Bad Request'})
                ST.codes.pop(f['code']); rt = 'fake-rt-' + secrets.token_hex(10); ST.refresh.add(rt); ST.revoked = False
                at = 'fake-at-' + secrets.token_hex(8); ST.access[at] = time.time() + 3600
                return self._j(200, {'access_token': at, 'refresh_token': rt, 'expires_in': 3600, 'token_type': 'Bearer'})
            if f.get('grant_type') == 'refresh_token':
                if ST.revoked or f.get('refresh_token') not in ST.refresh:
                    return self._j(400, {'error': 'invalid_grant', 'error_description': 'Token has been expired or revoked.'})
                at = 'fake-at-' + secrets.token_hex(8); ST.access[at] = time.time() + 3600
                return self._j(200, {'access_token': at, 'expires_in': 3600, 'token_type': 'Bearer'})
            return self._j(400, {'error': 'unsupported_grant_type'})
        if p == '/_admin':
            d = json.loads(raw or b'{}'); op = d.get('op')
            if op == 'code':
                c = 'fake-code-' + secrets.token_hex(6); ST.codes[c] = 1; return self._j(200, {'code': c})
            if op in ('stream_active', 'stream_inactive'):
                ST.stream_active = op == 'stream_active'
                if ST.stream_active:
                    for b in ST.bcasts.values():
                        if b['auto'] and b['life'] == 'ready' and b.get('stream'):
                            b['life'] = 'live'
                return self._j(200, {'ok': True})
            if op == 'revoke':
                ST.revoked = True; ST.access.clear(); return self._j(200, {'ok': True})
            if op == 'quota':
                ST.quota = bool(d.get('on', True)); return self._j(200, {'ok': True})
            if op == 'state':
                return self._j(200, {'streams': len(ST.streams), 'bcasts': [dict(b) for b in ST.bcasts.values()], 'thumbs': ST.thumbs, 'counts': ST.counts})
            return self._j(400, {'error': 'op'})
        if not self._auth():
            return
        body = json.loads(raw) if raw and 'json' in (self.headers.get('Content-Type') or '') else {}
        if p == '/youtube/v3/liveStreams':
            if ST.no_live:
                return self._err(403, 'liveStreamingNotEnabled')
            s = {'id': _id('st'), 'title': (body.get('snippet') or {}).get('title', ''),
                 'key': '-'.join(secrets.token_hex(2) for _ in range(5)), 'reusable': (body.get('contentDetails') or {}).get('isReusable')}
            ST.streams[s['id']] = s
            return self._j(200, self._st_view(s))
        if p == '/youtube/v3/liveBroadcasts':
            sn, stt, cd = body.get('snippet') or {}, body.get('status') or {}, body.get('contentDetails') or {}
            b = {'id': _id('bc'), 'snippet': {'title': sn.get('title'), 'description': sn.get('description'), 'scheduledStartTime': sn.get('scheduledStartTime')},
                 'privacy': stt.get('privacyStatus'), 'life': 'ready', 'auto': bool(cd.get('enableAutoStart')), 'stop': bool(cd.get('enableAutoStop'))}
            ST.bcasts[b['id']] = b
            return self._j(200, self._bc_view(b))
        if p == '/youtube/v3/liveBroadcasts/bind':
            b = ST.bcasts.get(q.get('id'))
            if not b or q.get('streamId') not in ST.streams:
                return self._err(404, 'notFound')
            b['stream'] = q['streamId']
            return self._j(200, self._bc_view(b))
        if p == '/youtube/v3/liveBroadcasts/transition':
            b = ST.bcasts.get(q.get('id')); to = q.get('broadcastStatus')
            if not b:
                return self._err(404, 'notFound')
            if to == 'live' and not ST.stream_active:
                return self._err(403, 'invalidTransition', 'Invalid transition')
            if to == 'live' and b['life'] not in ('ready', 'testing'):
                return self._err(403, 'invalidTransition', 'Invalid transition')
            if to == 'complete' and b['life'] not in ('live', 'liveStarting', 'testing'):
                return self._err(403, 'invalidTransition', 'Invalid transition')
            b['life'] = to
            return self._j(200, self._bc_view(b))
        if p == '/upload/youtube/v3/thumbnails/set':
            ST.thumbs[q.get('videoId')] = [len(raw), self.headers.get('Content-Type')]
            return self._j(200, {'items': [{}]})
        self._err(404, 'notFound')


def start(port):
    s = ThreadingHTTPServer(('127.0.0.1', port), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


if __name__ == '__main__':
    import sys
    start(int(sys.argv[1]) if len(sys.argv) > 1 else 18960)
    while True:
        time.sleep(3600)
