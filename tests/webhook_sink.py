"""Test receiver: verifies X-Signature and records payloads to sink.jsonl."""
import sys, json, hmac, hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
SECRET = open(sys.argv[2]).read().strip()
OUT = sys.argv[3]
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        raw = self.rfile.read(int(self.headers['Content-Length']))
        ts = self.headers.get('X-Rerun-Timestamp', '')
        want = 'sha256=' + hmac.new(SECRET.encode(), ts.encode() + b'.' + raw, hashlib.sha256).hexdigest()
        ok = hmac.compare_digest(want, self.headers.get('X-Signature', ''))
        b = json.loads(raw)
        with open(OUT, 'a') as f:
            f.write(json.dumps({'sig_ok': ok, 'event': b['event'], 'code': b['code'], 'hdr_event': self.headers.get('X-Rerun-Event'),
                                'share_head': (b.get('share_text') or '')[:60], 'links': b.get('links')}, ensure_ascii=False) + '\n')
        self.send_response(200 if ok else 401); self.end_headers()
HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()
