"""Fake Facebook Graph API (Page live_videos subset) for tests. Tokens/keys generated at runtime.
Admin (test only): POST /_admin {op: state | token_expire | perm_deny | set_status ...}"""
import json, os, time, threading, secrets, urllib.parse, email, email.policy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

if os.environ.get('FAKE_FB'):
    PAGE_ID, USER_TOKEN, PAGE_TOKEN = os.environ['FAKE_FB'].split(':')
else:
    PAGE_ID = '1000' + secrets.token_hex(4).translate(str.maketrans('abcdef', '123456'))
    USER_TOKEN = 'EAAfake' + secrets.token_hex(12)
    PAGE_TOKEN = 'EAAfakepage' + secrets.token_hex(12)


class State:
    def __init__(self):
        self.videos, self.counts, self.thumbs, self.n = {}, {}, {}, 0
        self.expired = False; self.deny = False


ST = State()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _j(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def _err(self, code, fcode, msg):
        self._j(code, {'error': {'message': msg, 'type': 'OAuthException', 'code': fcode}})

    def _tok_ok(self, tok):
        if ST.expired:
            self._err(400, 190, 'Error validating access token: Session has expired'); return False
        if tok not in (USER_TOKEN, PAGE_TOKEN):
            self._err(400, 190, 'Invalid OAuth access token'); return False
        return True

    def _parse(self, raw):
        ct = self.headers.get('Content-Type') or ''
        if ct.startswith('multipart/'):
            msg = email.message_from_bytes(b'Content-Type: ' + ct.encode() + b'\r\n\r\n' + raw, policy=email.policy.HTTP)
            f, files = {}, {}
            for part in msg.iter_parts():
                name = part.get_param('name', header='content-disposition')
                if part.get_filename():
                    files[name] = len(part.get_payload(decode=True) or b'')
                else:
                    f[name] = part.get_content()
            return f, files
        return dict(urllib.parse.parse_qsl(raw.decode())), {}

    def _video(self, v):
        return {'id': v['id'], 'status': v['status'], 'title': v['title'], 'permalink_url': '/' + PAGE_ID + '/videos/' + v['id'] + '/',
                'secure_stream_url': 'rtmps://fake.example:443/rtmp/' + v['key'], 'stream_url': 'rtmp://fake.example:80/rtmp/' + v['key'], 'video': {'id': v['id'] + '9'}}

    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = dict(urllib.parse.parse_qsl(u.query)); p = u.path
        ST.counts[p] = ST.counts.get(p, 0) + 1
        if p == '/_admin':
            return self._j(200, {'counts': ST.counts})
        if not self._tok_ok(q.get('access_token')):
            return
        segs = [s for s in p.split('/') if s]
        if segs and segs[0].startswith('v'):
            segs = segs[1:]
        if segs == [PAGE_ID]:
            r = {'id': PAGE_ID, 'name': 'เพจทดสอบ'}
            if q.get('access_token') == USER_TOKEN:
                r['access_token'] = PAGE_TOKEN
            return self._j(200, r)
        if segs == [PAGE_ID, 'live_videos']:
            return self._j(200, {'data': [self._video(v) for v in ST.videos.values() if v['status'] in ('LIVE', 'LIVE_NOW', 'UNPUBLISHED', 'SCHEDULED_UNPUBLISHED')]})
        if len(segs) == 1 and segs[0] in ST.videos:
            return self._j(200, self._video(ST.videos[segs[0]]))
        self._err(404, 100, 'Unsupported get request')

    def do_POST(self):
        u = urllib.parse.urlparse(self.path); p = u.path
        ST.counts[p] = ST.counts.get(p, 0) + 1
        raw = self.rfile.read(int(self.headers.get('Content-Length') or 0))
        if p == '/_admin':
            d = json.loads(raw or b'{}'); op = d.get('op')
            if op == 'state':
                return self._j(200, {'videos': [dict(v) for v in ST.videos.values()], 'thumbs': ST.thumbs, 'counts': ST.counts})
            if op == 'token_expire':
                ST.expired = bool(d.get('on', True)); return self._j(200, {'ok': True})
            if op == 'perm_deny':
                ST.deny = bool(d.get('on', True)); return self._j(200, {'ok': True})
            if op == 'external_live':   # a live created outside (persistent key) becomes LIVE
                ST.n += 1; vid = '77' + str(ST.n)
                ST.videos[vid] = {'id': vid, 'status': 'LIVE', 'title': d.get('title', ''), 'key': secrets.token_hex(6)}
                return self._j(200, {'id': vid})
            return self._j(400, {'error': 'op'})
        f, files = self._parse(raw)
        if not self._tok_ok(f.get('access_token')):
            return
        segs = [s for s in p.split('/') if s]
        if segs and segs[0].startswith('v'):
            segs = segs[1:]
        if ST.deny:
            return self._err(403, 200, '(#200) Requires pages_manage_posts permission')
        if segs == [PAGE_ID, 'live_videos']:
            ST.n += 1; vid = '55' + str(ST.n)
            ST.videos[vid] = {'id': vid, 'status': f.get('status', 'LIVE_NOW'), 'title': f.get('title', ''), 'description': f.get('description', ''), 'key': secrets.token_hex(8)}
            return self._j(200, self._video(ST.videos[vid]))
        if len(segs) == 2 and segs[1] == 'thumbnails' and segs[0] in [v['id'] + '9' for v in ST.videos.values()] + list(ST.videos):
            ST.thumbs[segs[0]] = files.get('source', 0)
            return self._j(200, {'success': True})
        if len(segs) == 1 and segs[0] in ST.videos:
            v = ST.videos[segs[0]]
            if f.get('end_live_video') == 'true':
                v['status'] = 'VOD'
            if f.get('status'):
                v['status'] = f['status']
            for k in ('title', 'description'):
                if f.get(k) is not None:
                    v[k] = f[k]
            return self._j(200, {'success': True})
        self._err(404, 100, 'Unsupported post request')


def start(port):
    s = ThreadingHTTPServer(('127.0.0.1', port), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


if __name__ == '__main__':
    import sys
    start(int(sys.argv[1]) if len(sys.argv) > 1 else 18961)
    while True:
        time.sleep(3600)
