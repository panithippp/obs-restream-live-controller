"""Minimal OBS WebSocket v5 client (stdlib only), same protocol as ~/GrokOBS/obsws.py,
plus: password file per OS, close(), request errors raised, and a high-level wrapper."""
import socket, os, base64, hashlib, json, struct, uuid, subprocess, threading
import obslock
from pathlib import Path
from common import IS_WIN, IS_MAC


def default_password_file():
    if IS_WIN:
        base = Path(os.environ.get('APPDATA', '')) / 'obs-studio'
    elif IS_MAC:
        base = Path.home() / 'Library' / 'Application Support' / 'obs-studio'
    else:
        base = Path.home() / '.config' / 'obs-studio'
    return base / 'plugin_config' / 'obs-websocket' / 'config.json'


class OBSError(Exception):
    pass


class OBS:
    def __init__(self, host='127.0.0.1', port=4455, password_file='', timeout=10, password=None):
        self.s = socket.create_connection((host, port), timeout=timeout)
        k = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {k}\r\nSec-WebSocket-Version: 13\r\n"
                        f"Sec-WebSocket-Protocol: obswebsocket.json\r\n\r\n").encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            c = self.s.recv(4096)
            if not c:
                raise EOFError('websocket handshake closed')
            buf += c
        self.buf = buf.split(b'\r\n\r\n', 1)[1]
        hello = self.recv()
        ident = {'rpcVersion': 1}
        a = hello['d'].get('authentication')
        if a:
            if password:
                pw = password
            else:
                pf = Path(password_file) if password_file else default_password_file()
                pw = json.load(open(pf, encoding='utf-8'))['server_password']
            sec = base64.b64encode(hashlib.sha256((pw + a['salt']).encode()).digest()).decode()
            ident['authentication'] = base64.b64encode(hashlib.sha256((sec + a['challenge']).encode()).digest()).decode()
        self.send({'op': 1, 'd': ident})
        r = self.recv()
        if r.get('op') != 2:
            raise OBSError('identify failed')

    def _read(self, n):
        while len(self.buf) < n:
            c = self.s.recv(65536)
            if not c:
                raise EOFError
            self.buf += c
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def recv(self):
        data = b''
        while True:
            b1, b2 = self._read(2)
            fin = b1 & 0x80; op = b1 & 0x0f; ln = b2 & 0x7f
            if ln == 126:
                ln = struct.unpack('>H', self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack('>Q', self._read(8))[0]
            p = self._read(ln)
            if op == 9:
                self._frame(10, p); continue
            if op == 8:
                raise EOFError('closed by OBS')
            data += p
            if fin:
                return json.loads(data)

    def _frame(self, op, p):
        m = os.urandom(4); h = bytes([0x80 | op]); n = len(p)
        h += bytes([0x80 | n]) if n < 126 else (bytes([0xfe]) + struct.pack('>H', n) if n < 65536 else bytes([0xff]) + struct.pack('>Q', n))
        self.s.sendall(h + m + bytes(c ^ m[i % 4] for i, c in enumerate(p)))

    def send(self, o):
        self._frame(1, json.dumps(o).encode())

    def req(self, t, d=None):
        i = str(uuid.uuid4())
        self.send({'op': 6, 'd': {'requestType': t, 'requestId': i, 'requestData': d or {}}})
        while True:
            r = self.recv()
            if r.get('op') == 7 and r['d']['requestId'] == i:
                return r['d']

    def call(self, t, d=None):
        r = self.req(t, d)
        st = r.get('requestStatus') or {}
        if not st.get('result'):
            raise OBSError(f"{t} failed code={st.get('code')} {st.get('comment', '')}")
        return r.get('responseData') or {}

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


class OBSClient:
    """High-level, reconnecting wrapper driven by config['obs']. All writes go through
    methods that the engine guards with dry-run."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.o = None

    def _c(self):
        if self.o is None:
            import obsprofiles
            c = obsprofiles.connection(self.cfg)
            self.target = c
            self.o = OBS(c['host'], c['port'], c['password_file'], password=c['password'])
        return self.o

    def test(self, name=None):
        """Connect to a profile (or the active one) without touching the live connection."""
        import obsprofiles, time as _t
        c = obsprofiles.connection(self.cfg, name)
        t0 = _t.time()
        o = OBS(c['host'], c['port'], c['password_file'], timeout=5, password=c['password'])
        try:
            v = o.call('GetVersion'); st = o.call('GetStreamStatus'); sc = o.call('GetCurrentProgramScene')
            return {'ok': True, 'profile': c['profile'], 'host': c['host'], 'port': c['port'], 'ms': int((_t.time() - t0) * 1000),
                    'obs_version': v.get('obsVersion'), 'ws_version': v.get('obsWebSocketVersion'), 'platform': v.get('platformDescription'),
                    'streaming': st.get('outputActive'), 'scene': sc.get('currentProgramSceneName') or sc.get('sceneName')}
        finally:
            o.close()

    def call(self, t, d=None):
        try:
            return self._c().call(t, d)
        except OBSError:
            raise
        except Exception:
            if self.o:
                self.o.close()
            self.o = None
            return self._c().call(t, d)   # one reconnect

    def close(self):
        if self.o:
            self.o.close(); self.o = None

    # --- read ---
    def stream_status(self):
        r = self.call('GetStreamStatus')
        return {k: r.get(k) for k in ('outputActive', 'outputSkippedFrames', 'outputTotalFrames', 'outputReconnecting', 'outputDuration')}

    def media_status(self, source=None):
        return self.call('GetMediaInputStatus', {'inputName': source or self.cfg['media_source']})

    def current_scene(self):
        r = self.call('GetCurrentProgramScene')
        return r.get('currentProgramSceneName') or r.get('sceneName')

    def input_settings(self, name):
        return self.call('GetInputSettings', {'inputName': name}).get('inputSettings', {})

    def stream_server(self):
        return (self.call('GetStreamServiceSettings').get('streamServiceSettings') or {}).get('server')

    def snapshot(self):
        """Read-only status for /status. Never raises."""
        out = {'reachable': False}
        try:
            out['stream'] = self.stream_status()
            out['scene'] = self.current_scene()
            try:
                out['media'] = self.media_status()
            except Exception as e:
                out['media'] = {'error': type(e).__name__}
            out['reachable'] = True
        except Exception as e:
            out['error'] = f'{type(e).__name__}: {str(e)[:80]}'
            self.close()
        return out

    # --- write (engine checks dry-run before calling) ---
    def set_scene(self, name):
        return self.call('SetCurrentProgramScene', {'sceneName': name})

    def start_stream(self):
        return self.call('StartStream')

    def stop_stream(self):
        return self.call('StopStream')

    def set_input(self, name, settings):
        self.call('SetInputSettings', {'inputName': name, 'inputSettings': settings, 'overlay': True})
        got = self.input_settings(name)
        return all(got.get(k) == v for k, v in settings.items())

    def media_restart(self):
        return self.call('TriggerMediaInputAction', {'inputName': self.cfg['media_source'],
                                                     'mediaAction': 'OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART'})

    def screenshot(self, source, path, width=960):
        r = self.call('GetSourceScreenshot', {'sourceName': source, 'imageFormat': 'png', 'imageWidth': width})
        data = r.get('imageData', '').split(',', 1)[-1]
        Path(path).write_bytes(base64.b64decode(data))
        return str(path)


def obs_running():
    try:
        if IS_WIN:
            r = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq obs64.exe'], capture_output=True, text=True, timeout=10)
            return 'obs64.exe' in r.stdout
        return subprocess.run(['pgrep', '-x', 'OBS' if IS_MAC else 'obs'], capture_output=True, timeout=10).returncode == 0
    except Exception:
        return None


def launch_obs(cmd=''):
    if cmd:
        return subprocess.Popen(cmd, shell=True)
    if IS_WIN:
        exe = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'obs-studio' / 'bin' / '64bit' / 'obs64.exe'
        return subprocess.Popen([str(exe)], cwd=str(exe.parent))
    if IS_MAC:
        return subprocess.Popen(['open', '-a', 'OBS'])
    return subprocess.Popen(['obs'])


def quit_obs():
    if IS_WIN:
        return subprocess.run(['taskkill', '/IM', 'obs64.exe'], capture_output=True).returncode
    if IS_MAC:
        return subprocess.run(['osascript', '-e', 'quit app "OBS"']).returncode
    return subprocess.run(['pkill', '-x', 'obs']).returncode


# ---------------------------------------------------------------- single-controller guard
_HOST_MUTEX = {}
_HOST_MUTEX_LOCK = threading.Lock()


def _host_mutex(key):
    with _HOST_MUTEX_LOCK:
        return _HOST_MUTEX.setdefault(key, threading.RLock())


class LockedOBS:
    """Wraps OBSClient (or the simulator) so that
      * every OBS request from this process goes through ONE mutex per OBS host (no interleaved commands),
      * every WRITE (anything not Get*) first takes/renews the cross-process OBS host lease (obslock.py);
        if another controller (old-system script, another app instance, ...) holds it -> obslock.OBSLocked.
    Reads never need the lease."""
    WRITE_METHODS = {'set_scene', 'start_stream', 'stop_stream', 'set_input', 'media_restart'}

    def __init__(self, inner, owner=None, ttl=None):
        import socket as _s
        self.inner = inner
        self.owner = owner or f'rerun-app@{_s.gethostname()}'
        self.pid = os.getpid()
        self.ttl = ttl or obslock.DEFAULT_TTL
        self.session = None          # purpose while a live run holds the lease

    # target OBS host:port = the active OBS profile (or config.json)
    def target(self):
        import obsprofiles
        c = obsprofiles.connection(self.inner.cfg)
        return c['host'], c['port']

    def key(self):
        return obslock.host_key(*self.target())

    def ensure(self, purpose='app write'):
        host, port = self.target()
        # outside a live session an ad-hoc write (manual / scene apply) holds only a short 30 s lease
        ttl = self.ttl if self.session else min(self.ttl, 30)
        ok, h = obslock.acquire(host, port, self.owner, self.session or purpose, ttl, pid=self.pid, keep_purpose=True)
        if not ok:
            raise obslock.OBSLocked(h, obslock.host_key(host, port))
        return h

    def hold(self, purpose, ttl=None):
        """Start/renew a session lease (live run). Returns (ok, lease_or_holder)."""
        host, port = self.target()
        ok, h = obslock.acquire(host, port, self.owner, purpose, ttl or self.ttl, pid=self.pid)
        if ok:
            self.session = purpose
        return ok, h

    def release(self):
        host, port = self.target()
        self.session = None
        return obslock.release(host, port, self.owner, pid=self.pid)

    def lock_status(self):
        host, port = self.target()
        st = obslock.status(host, port, me=(self.owner, self.pid))
        st['me'] = self.owner
        st['other_holds'] = bool(st['held'] and not st.get('mine'))
        return st

    def other_holder(self):
        st = self.lock_status()
        return st if st['other_holds'] else None

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if not callable(attr):
            return attr

        def wrapped(*a, **k):
            write = name in self.WRITE_METHODS or (name == 'call' and a and not str(a[0]).startswith('Get'))
            with _host_mutex(self.key()):
                if write:
                    self.ensure(f'{name} {a[0] if name == "call" and a else ""}'.strip())
                return attr(*a, **k)
        return wrapped
