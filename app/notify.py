"""Webhook notifier: persistent outbox + retries + HMAC-SHA256 signature.
POST <webhook_url>  body = JSON (UTF-8, compact, sorted keys)
Headers: Content-Type: application/json; charset=utf-8
         X-Rerun-Event: share_ready|share_partial|ended|error|preflight|armed|test
         X-Rerun-Code: <live code>      X-Rerun-Host: <host_name>
         X-Rerun-Delivery: <uuid>       X-Rerun-Timestamp: <unix seconds>
         X-Signature: sha256=<hex HMAC-SHA256(secret, X-Rerun-Timestamp + "." + body)>  (only if webhook_secret exists)
"""
import json, time, uuid, hmac, hashlib, threading, urllib.request
from pathlib import Path
import common
from common import write_json, read_json, read_text, log, iso


class Notifier:
    def __init__(self, host_name):
        self.host = host_name
        self.dir = common.DATA / 'outbox'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.wake = threading.Event()
        self.last = read_json(common.DATA / 'notify_last.json', {}) or {}
        import tg
        self.tg = tg.Telegram()

    def tg_send(self, event, code, **payload):
        """Telegram only (live-status events / problem alerts); never raises."""
        try:
            if self.tg.enqueue(event, code, payload):
                self.wake.set()
        except Exception as e:
            log('telegram enqueue error', type(e).__name__)

    def url(self):
        u = read_text(common.DATA / 'webhook_url').strip()
        return u if u.startswith('http') else ''

    def secret(self):
        return read_text(common.DATA / 'webhook_secret').strip()

    def send(self, event, code, **payload):
        body = {'event': event, 'code': code, 'host': self.host, 'ts': iso(), 'delivery_id': str(uuid.uuid4())}
        body.update(payload)
        p = self.dir / f"{int(time.time()*1000)}_{event}_{code}.json"
        write_json(p, {'body': body, 'attempts': 0, 'next_try': 0}, 0o600)
        log('notify queued', event, code)
        self.tg_send(event, code, **payload)
        self.wake.set()
        return body['delivery_id']

    def _post(self, body):
        url = self.url()
        if not url:
            return False, 'no webhook_url configured'
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
        ts = str(int(time.time()))
        h = {'Content-Type': 'application/json; charset=utf-8', 'X-Rerun-Event': body['event'],
             'X-Rerun-Code': str(body.get('code', '')), 'X-Rerun-Host': self.host,
             'X-Rerun-Delivery': body['delivery_id'], 'X-Rerun-Timestamp': ts,
             'User-Agent': 'rerun-app/1'}
        sec = self.secret()
        if sec:
            h['X-Signature'] = 'sha256=' + hmac.new(sec.encode(), ts.encode() + b'.' + raw, hashlib.sha256).hexdigest()
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, data=raw, headers=h, method='POST'), timeout=15)
            return 200 <= r.status < 300, f'HTTP {r.status}'
        except Exception as e:
            return False, f'{type(e).__name__} {getattr(e, "code", "")}'

    def pending(self):
        return sorted(self.dir.glob('*.json'))

    def run(self, stop):
        while not stop.is_set():
            try:
                self.tg.flush()
            except Exception as e:
                log('telegram flush error', type(e).__name__)
            for p in self.pending():
                item = read_json(p)
                if not item or item.get('next_try', 0) > time.time():
                    continue
                ok, msg = self._post(item['body'])
                item['attempts'] += 1
                item['last_result'] = msg
                if ok:
                    sent = common.DATA / 'outbox_sent'
                    sent.mkdir(exist_ok=True)
                    write_json(sent / p.name, item, 0o600); p.unlink()
                    self.last = {'event': item['body']['event'], 'code': item['body'].get('code'), 'at': iso(), 'result': msg}
                    write_json(common.DATA / 'notify_last.json', self.last)
                    log('notify sent', item['body']['event'], msg)
                else:
                    delay = min(600, 10 * (2 ** min(item['attempts'], 6)))
                    item['next_try'] = time.time() + delay
                    if item['attempts'] > 40:     # ~6 h of retries; keep the file for inspection
                        p.rename(p.with_suffix('.failed'))
                    else:
                        write_json(p, item, 0o600)
                    if item['attempts'] in (1, 5, 20):
                        log('notify failed', item['body']['event'], msg, 'retry in', int(delay), 's')
            self.wake.wait(5); self.wake.clear()
