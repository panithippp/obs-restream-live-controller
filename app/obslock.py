#!/usr/bin/env python3
"""OBS host lock: only ONE controller may send write commands to one OBS (host:port) at a time.

Standalone (stdlib only) so the RERUN app AND the old-system scripts can share it.

Files (default dir ~/GrokOBS/locks, override with env GROKOBS_LOCK_DIR):
  obs_<host>_<port>.lock   JSON lease {owner, pid, hostname, purpose, since, heartbeat, expires}
  obs_<host>_<port>.mutex  fcntl/msvcrt mutex, held only for the few ms of a read-modify-write
  obs_locks.log            one line per acquire / refuse / release / force-release
A lease is free when: no file, OR it expired (heartbeat older than its ttl), OR its pid is dead on this computer.
So a crashed holder never blocks the host for longer than the ttl (stale-safe).
Reads (Get* requests) never need the lock.

CLI (for the old system / humans):
  python3 obslock.py status [--host 127.0.0.1 --port 4455]
  python3 obslock.py run --owner old-system --purpose "RERUN691127 live" -- python3 live_691127.py
        (holds + heartbeats the lease while the command runs; refuses to start if someone else holds it)
  python3 obslock.py acquire|release --owner NAME [--purpose ..] [--ttl 180]
  python3 obslock.py force-release --confirm RELEASE      (stale/expired only; --confirm FORCE for a live holder)
"""
import os, sys, json, time, socket, threading, contextlib

IS_WIN = os.name == 'nt'
LOCAL = {'127.0.0.1', 'localhost', '::1', '0.0.0.0', ''}
DEFAULT_TTL = 180


class OBSLocked(Exception):
    """Raised when another controller holds the OBS host lock."""
    def __init__(self, holder, key):
        self.holder, self.key = holder, key
        super().__init__(thai_message(holder, key))


def lock_dir():
    d = os.environ.get('GROKOBS_LOCK_DIR') or os.path.join(os.path.expanduser('~'), 'GrokOBS', 'locks')
    os.makedirs(d, exist_ok=True)
    return d


def host_key(host, port):
    h = (host or '127.0.0.1').strip().lower()
    if h in LOCAL:
        h = '127.0.0.1'
    return f"{h.replace(':', '_').replace('/', '_')}_{int(port or 4455)}"


def _paths(key):
    d = lock_dir()
    return os.path.join(d, f'obs_{key}.lock'), os.path.join(d, f'obs_{key}.mutex'), os.path.join(d, 'obs_locks.log')


@contextlib.contextmanager
def _mutex(path):
    f = open(path, 'a+')
    try:
        if IS_WIN:
            import msvcrt
            while True:
                try:
                    f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1); break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        yield
    finally:
        try:
            if IS_WIN:
                import msvcrt
                f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


def _pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WIN:
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if h:
                ctypes.windll.kernel32.CloseHandle(h); return True
            return False
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _read(p):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write(p, d):
    tmp = p + f'.tmp{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _log(logp, msg):
    try:
        with open(logp, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg + '\n')
    except OSError:
        pass


def stale_reason(h, now=None):
    """'' if the lease is valid, else why it is free."""
    if not h:
        return 'none'
    now = now or time.time()
    if now > float(h.get('expires') or 0):
        return 'expired'
    if h.get('hostname') == socket.gethostname() and not _pid_alive(h.get('pid')):
        return 'holder process gone'
    return ''


def thai_message(h, key):
    if not h:
        return f'OBS {key} ว่าง'
    since = time.strftime('%H:%M:%S', time.localtime(float(h.get('since') or 0)))
    left = max(0, int(float(h.get('expires') or 0) - time.time()))
    return (f"OBS {key.replace('_', ':', 1) if key.count('_') == 1 else key} กำลังถูกควบคุมโดย {h.get('owner')} "
            f"({h.get('purpose') or '-'}, pid {h.get('pid')} บน {h.get('hostname')}) ตั้งแต่ {since} — "
            f"ตอนนี้สั่ง OBS ไม่ได้ ต้องรอให้ผู้ควบคุมนั้นปล่อยก่อน (หมดอายุเองใน {left} วินาทีถ้าไม่ต่ออายุ)")


def status(host='127.0.0.1', port=4455, me=None):
    key = host_key(host, port)
    lp, _, _ = _paths(key)
    h = _read(lp)
    st = stale_reason(h)
    out = {'key': key, 'host': host, 'port': port, 'held': bool(h) and not st, 'stale': st if h and st else '',
           'lock_file': lp}
    if h:
        out.update({k: h.get(k) for k in ('owner', 'pid', 'hostname', 'purpose', 'since', 'heartbeat', 'expires', 'ttl')})
        out['expires_in_s'] = int(float(h.get('expires') or 0) - time.time())
        out['mine'] = bool(me and h.get('owner') == me[0] and int(h.get('pid') or 0) == me[1])
        out['message_th'] = thai_message(h, key) if not st else f'ล็อกค้าง ({st}) — ใช้ได้ / ปล่อยได้'
    else:
        out['message_th'] = f'OBS {host}:{port} ว่าง (ไม่มีใครถือล็อก)'
    return out


def acquire(host, port, owner, purpose='', ttl=DEFAULT_TTL, pid=None, keep_purpose=False):
    """Take or renew the lease. Returns (True, lease) or (False, holder)."""
    key = host_key(host, port)
    lp, mp, logp = _paths(key)
    pid = int(pid or os.getpid())
    now = time.time()
    with _mutex(mp):
        h = _read(lp)
        st = stale_reason(h, now)
        if h and not st and not (h.get('owner') == owner and int(h.get('pid') or 0) == pid):
            _log(logp, f'REFUSE {key} to {owner} pid {pid} ({purpose}); held by {h.get("owner")} pid {h.get("pid")} ({h.get("purpose")})')
            return False, h
        mine = h and not st
        lease = {'owner': owner, 'pid': pid, 'hostname': socket.gethostname(), 'key': key,
                 'purpose': (h.get('purpose') if (mine and keep_purpose and h.get('purpose')) else purpose),
                 'since': h.get('since') if mine else now, 'heartbeat': now, 'ttl': ttl, 'expires': now + ttl}
        _write(lp, lease)
        if not mine:
            _log(logp, f'ACQUIRE {key} by {owner} pid {pid} ({purpose}) ttl {ttl}' + (f' [previous lease {st}: {h.get("owner")} pid {h.get("pid")}]' if h else ''))
        return True, lease


def release(host, port, owner, pid=None):
    key = host_key(host, port)
    lp, mp, logp = _paths(key)
    pid = int(pid or os.getpid())
    with _mutex(mp):
        h = _read(lp)
        if h and h.get('owner') == owner and int(h.get('pid') or 0) == pid:
            os.remove(lp)
            _log(logp, f'RELEASE {key} by {owner} pid {pid}')
            return True
    return False


def force_release(host, port, confirm, by='admin'):
    """confirm='RELEASE' frees a stale/expired lease; confirm='FORCE' frees even a live holder."""
    key = host_key(host, port)
    lp, mp, logp = _paths(key)
    with _mutex(mp):
        h = _read(lp)
        if not h:
            return {'ok': True, 'note': 'no lock'}
        st = stale_reason(h)
        if not st and confirm != 'FORCE':
            return {'ok': False, 'error': 'holder is alive and its lease is fresh; send confirm "FORCE" only if you are sure it is stuck',
                    'holder': h, 'message_th': thai_message(h, key)}
        if st and confirm not in ('RELEASE', 'FORCE'):
            return {'ok': False, 'error': 'confirm must be "RELEASE"'}
        os.remove(lp)
        _log(logp, f'FORCE-RELEASE {key} by {by} (holder {h.get("owner")} pid {h.get("pid")} {h.get("purpose")}; {st or "LIVE"})')
        return {'ok': True, 'released': h, 'was': st or 'live'}


class Holder:
    """Keeps a lease alive from a background thread (for long scripts / the CLI 'run')."""
    def __init__(self, host, port, owner, purpose, ttl=DEFAULT_TTL):
        self.a = (host, port, owner, purpose, ttl)
        self.stop = threading.Event()

    def __enter__(self):
        host, port, owner, purpose, ttl = self.a
        ok, h = acquire(host, port, owner, purpose, ttl)
        if not ok:
            raise OBSLocked(h, host_key(host, port))
        self.t = threading.Thread(target=self._beat, daemon=True); self.t.start()
        return self

    def _beat(self):
        host, port, owner, purpose, ttl = self.a
        while not self.stop.wait(max(5, ttl / 3)):
            acquire(host, port, owner, purpose, ttl)

    def __exit__(self, *e):
        self.stop.set()
        host, port, owner, _, _ = self.a
        release(host, port, owner)


def main(argv):
    import argparse, subprocess
    ap = argparse.ArgumentParser(description='OBS host lock')
    ap.add_argument('cmd', choices=['status', 'acquire', 'release', 'force-release', 'run'])
    ap.add_argument('--host', default='127.0.0.1'); ap.add_argument('--port', type=int, default=4455)
    ap.add_argument('--owner', default='old-system'); ap.add_argument('--purpose', default='')
    ap.add_argument('--ttl', type=int, default=DEFAULT_TTL); ap.add_argument('--confirm', default='')
    rest = []
    if '--' in argv:
        i = argv.index('--'); argv, rest = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    if a.cmd == 'status':
        print(json.dumps(status(a.host, a.port), ensure_ascii=False, indent=1)); return 0
    if a.cmd == 'acquire':
        ok, h = acquire(a.host, a.port, a.owner, a.purpose, a.ttl, pid=os.getppid())
        print(json.dumps({'ok': ok, 'lease' if ok else 'holder': h}, ensure_ascii=False)); return 0 if ok else 3
    if a.cmd == 'release':
        print(json.dumps({'ok': release(a.host, a.port, a.owner, pid=os.getppid())})); return 0
    if a.cmd == 'force-release':
        r = force_release(a.host, a.port, a.confirm, by=a.owner)
        print(json.dumps(r, ensure_ascii=False, default=str)); return 0 if r.get('ok') else 3
    if not rest:
        ap.error('run needs a command after --')
    try:
        with Holder(a.host, a.port, a.owner, a.purpose or ' '.join(rest)[:80], a.ttl):
            env = dict(os.environ, GROKOBS_OBS_LOCK_HELD=f'{a.owner}:{os.getpid()}')
            return subprocess.call(rest, env=env)
    except OBSLocked as e:
        print(str(e), file=sys.stderr); return 3


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
