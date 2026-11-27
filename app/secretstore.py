"""v3.9 write-only secret store for the OBS-direct mode (OAuth refresh tokens, client secrets, Facebook Page token, TikTok key).

* One file per secret: <data>/secrets/<name> (mode 0600, folder 0700), content never returned by any API/GUI/log.
* Optional macOS Keychain backend (config direct.use_keychain, uses `security -i` so the value never appears in argv);
  the file then only holds a marker + metadata.
* meta(name) -> {'present', 'saved_at', 'age_s', 'backend'} is all the rest of the app may show.
"""
import json, os, re, subprocess, sys, time
import common
from common import atomic_write, read_json

NAME_RE = re.compile(r'^[a-z0-9_\-]{1,60}$')


class SecretError(Exception):
    pass


def _dir():
    d = common.DATA / 'secrets'
    d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _sec_bin():
    return os.environ.get('RERUN_SECURITY_BIN') or ('security' if sys.platform == 'darwin' else '')


def keychain_available():
    return bool(_sec_bin())


def _svc(name):
    return 'rerun-app-direct-' + name


def _qs(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _use_kc():
    try:
        return bool((common.load_config().get('direct') or {}).get('use_keychain')) and keychain_available()
    except Exception:
        return False


def _check(name):
    if not NAME_RE.match(name or ''):
        raise SecretError('bad secret name')


def put(name, value):
    _check(name)
    value = '' if value is None else str(value)
    if not value or '\n' in value or '\r' in value or '\0' in value:
        raise SecretError('empty or invalid value')
    meta = {'saved_at': int(time.time()), 'backend': 'file'}
    p = _dir() / name
    if _use_kc():
        cmd = f'add-generic-password -a {_qs(name)} -s {_qs(_svc(name))} -l {_qs("RERUN app " + name)} -w {_qs(value)} -U\n'
        r = subprocess.run([_sec_bin(), '-i'], input=cmd, capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            raise SecretError('keychain write failed')
        meta['backend'] = 'keychain'
        atomic_write(p, json.dumps({'_meta': meta}), 0o600)
    else:
        atomic_write(p, json.dumps({'_meta': meta, 'v': value}), 0o600)
    return meta


def _rec(name):
    _check(name)
    return read_json(_dir() / name, None)


def get(name):
    """The secret value or '' (callers inside the app only; never pass the result to a log/API)."""
    r = _rec(name)
    if not r:
        return ''
    if (r.get('_meta') or {}).get('backend') == 'keychain':
        out = subprocess.run([_sec_bin(), 'find-generic-password', '-a', name, '-s', _svc(name), '-w'], capture_output=True, text=True, timeout=20)
        return out.stdout.strip() if out.returncode == 0 else ''
    return r.get('v') or ''


def meta(name):
    r = _rec(name)
    if not r:
        return {'present': False}
    m = r.get('_meta') or {}
    return {'present': bool(get(name)), 'saved_at': m.get('saved_at'), 'age_s': int(time.time() - (m.get('saved_at') or time.time())),
            'backend': m.get('backend', 'file')}


def delete(name):
    r = _rec(name)
    if r and (r.get('_meta') or {}).get('backend') == 'keychain' and _sec_bin():
        subprocess.run([_sec_bin(), 'delete-generic-password', '-a', name, '-s', _svc(name)], capture_output=True, timeout=20)
    try:
        (_dir() / name).unlink()
    except FileNotFoundError:
        pass


def names():
    d = common.DATA / 'secrets'
    return sorted(p.name for p in d.iterdir() if p.is_file()) if d.is_dir() else []


def delete_all():
    n = 0
    for x in names():
        delete(x); n += 1
    return n
