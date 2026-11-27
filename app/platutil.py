"""v3.9 shared helpers for the platform APIs (YouTube / Facebook): HTTP with safe errors, multipart, non-secret meta files."""
import json, os, time, urllib.request, urllib.error, urllib.parse, uuid
import common
from common import atomic_write, read_json


class PlatformError(Exception):
    def __init__(self, msg, th=None, code=None, auth=False):
        super().__init__(msg)
        self.th = th or msg
        self.code = code
        self.auth = auth      # True = needs the user to reconnect (token revoked/expired)


def http(method, url, headers=None, data=None, timeout=25):
    """Returns (status, parsed_json_or_text). Never raises on HTTP errors (status >= 400 is returned)."""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
        raw, st = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, st = e.read(), e.code
    except Exception as e:
        raise PlatformError(f'network {type(e).__name__}', f'เชื่อมต่อแพลตฟอร์มไม่ได้ ({type(e).__name__})')
    txt = raw.decode('utf-8', 'replace')
    try:
        return st, json.loads(txt) if txt.strip()[:1] in '{[' else txt
    except Exception:
        return st, txt


def form(d):
    return urllib.parse.urlencode({k: ('true' if v is True else 'false' if v is False else v) for k, v in d.items() if v is not None}).encode()


def multipart(fields, files):
    """fields {name: str}, files {name: (filename, bytes, content_type)} -> (body, content_type)."""
    b = uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for k, (fn, data, ct) in files.items():
        out.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode() + data + b'\r\n')
    out.append(f'--{b}--\r\n'.encode())
    return b''.join(out), f'multipart/form-data; boundary={b}'


def safe_msg(body, n=160):
    """Error text from an API reply WITHOUT anything token-like."""
    m = ''
    if isinstance(body, dict):
        e = body.get('error')
        if isinstance(e, dict):
            m = e.get('message') or e.get('status') or ''
            errs = e.get('errors')
            if not m and isinstance(errs, list) and errs:
                m = errs[0].get('reason', '')
        elif isinstance(e, str):
            m = e + ' ' + str(body.get('error_description') or '')
    elif isinstance(body, str):
        m = body
    return str(m)[:n]


def meta_path(name):
    d = common.DATA / 'platform'
    d.mkdir(parents=True, exist_ok=True)
    return d / (name + '.json')


def meta_get(name):
    return read_json(meta_path(name), {}) or {}


def meta_set(name, **kw):
    m = meta_get(name); m.update(kw)
    atomic_write(meta_path(name), json.dumps(m, ensure_ascii=False), 0o600)
    return m


def meta_del(name):
    try:
        meta_path(name).unlink()
    except FileNotFoundError:
        pass


def cfg_direct():
    return common.load_config().get('direct') or {}


def clip(s, n):
    s = (s or '').replace('\r', ' ')
    return s if len(s) <= n else s[:n - 1].rstrip() + '…'
