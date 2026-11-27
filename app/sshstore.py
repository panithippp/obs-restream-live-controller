"""SSH storage locations (v3.6): connect to another computer/NAS over SSH/SFTP, browse its folders, list/find media files and copy
a file into a local cache so OBS can play it. Uses the system `ssh`, `sftp`, `ssh-keygen`, `ssh-keyscan` (no pip packages).

Security model
  * The password is only ever used once to install a generated key (ssh-copy-id style, over SFTP) or - fallback, macOS only -
    stored in the macOS Keychain (`security`). It is never written to a file, never put on a command line, never returned
    or logged. It reaches ssh through SSH_ASKPASS (environment of the child process only).
  * Host keys are pinned: the fingerprint shown in the GUI must be confirmed by the user; afterwards StrictHostKeyChecking=yes
    against the app's own known_hosts (<data>/ssh/known_hosts) - a changed key is refused.
  * Generated keys live in <data>/ssh/ (dir 0700, key 0600, no passphrase - protected by file permissions).
  * Everything remote is read-only except: authorized_keys of the profile user (key install) and the local cache copy.
  * Host/user/port/path inputs are validated (no option injection, no control characters).
"""
import os, re, json, time, stat, shutil, subprocess, threading, secrets, hashlib, tempfile, sys, base64
from pathlib import Path
import common
from common import atomic_write, write_json, read_json, log

SSH_TIMEOUT = 25
HOST_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:\-]{0,252}$')
USER_RE = re.compile(r'^[A-Za-z0-9._][A-Za-z0-9._\-]{0,63}$')
MEDIA_EXT = ('.mp4', '.mov', '.mkv', '.m4v', '.jpg', '.jpeg', '.png')
LS_RE = re.compile(r'^([\-dl])[rwxsStT\-]{9}[@+.]?\s+(?:\d+|\?)\s+\S+\s+\S+\s+(\d+)\s+(\S+\s+\d+\s+\S+)\s+(.+?)\s*$')
VIDEO_EXT = ('.mp4', '.mov', '.mkv', '.m4v', '.avi', '.webm')
_pending = {}              # hostkey token -> {host, port, lines, fps, at}
_lock = threading.RLock()
_listing_cache = {}        # (profile, dir) -> (time, entries)
_jobs = {}


class SSHError(Exception):
    def __init__(self, msg, th=None, code=400):
        super().__init__(msg)
        self.th, self.code = th or msg, code


def sdir():
    d = common.DATA / 'ssh'
    d.mkdir(parents=True, exist_ok=True)
    if os.name != 'nt':
        os.chmod(d, 0o700)
    return d


def _profiles_path():
    return common.DATA / 'ssh_profiles.json'


def _load():
    return read_json(_profiles_path(), {}) or {}


def _save(p):
    write_json(_profiles_path(), p, 0o600)


def cache_dir():
    cfg = common.load_config().get('ssh') or {}
    d = Path(os.path.expanduser(cfg.get('cache_dir') or '')) if cfg.get('cache_dir') else common.DATA / 'ssh_cache'
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_max_gb():
    return float((common.load_config().get('ssh') or {}).get('cache_max_gb') or 50)


# ---------------------------------------------------------------- keychain (macOS `security`)
def _sec_bin():
    return os.environ.get('RERUN_SECURITY_BIN') or ('security' if sys.platform == 'darwin' else '')


def keychain_available():
    return bool(_sec_bin())


def _svc(pid):
    return 'rerun-app-ssh-' + pid


def _qs(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def kc_set(pid, account, pw):
    b = _sec_bin()
    if not b:
        raise SSHError('keychain unavailable', 'ใช้ Keychain ได้เฉพาะ macOS — ใช้วิธีติดตั้งกุญแจ SSH แทน')
    if '\n' in pw or '\r' in pw or '\0' in pw:
        raise SSHError('bad password chars', 'รหัสผ่านมีอักขระที่ไม่รองรับ')
    # `security -i` reads the command from stdin so the password never appears in argv / ps
    cmd = f'add-generic-password -a {_qs(account)} -s {_qs(_svc(pid))} -l {_qs("RERUN app SSH " + account)} -w {_qs(pw)} -U\n'
    r = subprocess.run([b, '-i'], input=cmd, capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        raise SSHError('keychain write failed', 'เขียนลง Keychain ไม่สำเร็จ — ใช้วิธีติดตั้งกุญแจ SSH แทน')


def kc_get(pid, account):
    b = _sec_bin()
    if not b:
        return ''
    r = subprocess.run([b, 'find-generic-password', '-a', account, '-s', _svc(pid), '-w'], capture_output=True, text=True, timeout=20)
    return r.stdout.rstrip('\n') if r.returncode == 0 else ''


def kc_del(pid, account):
    b = _sec_bin()
    if b:
        subprocess.run([b, 'delete-generic-password', '-a', account, '-s', _svc(pid)], capture_output=True, timeout=20)


# ---------------------------------------------------------------- command plumbing
def _askpass():
    p = sdir() / ('askpass.cmd' if os.name == 'nt' else 'askpass.sh')
    body = '@echo %RERUN_SSH_PW%\r\n' if os.name == 'nt' else '#!/bin/sh\nprintf \'%s\\n\' "$RERUN_SSH_PW"\n'
    if not p.is_file() or p.read_text() != body:
        atomic_write(p, body, 0o700)
    return str(p)


def _check_target(host, port, user):
    if not HOST_RE.match(host or '') or host.startswith('-'):
        raise SSHError('bad host', 'ชื่อโฮสต์/IP ไม่ถูกต้อง')
    if not USER_RE.match(user or ''):
        raise SSHError('bad user', 'ชื่อผู้ใช้ไม่ถูกต้อง')
    try:
        port = int(port)
        assert 1 <= port <= 65535
    except Exception:
        raise SSHError('bad port', 'พอร์ตไม่ถูกต้อง')
    return port


def _quote_path(p):
    if any(ord(c) < 32 for c in p) or len(p) > 2048:
        raise SSHError('bad path', 'พาธไม่ถูกต้อง')
    return '"' + p.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _opts(pr, mode, pw=None, key=None):
    """Common -o options. mode: 'key' | 'password'."""
    kh = str(sdir() / 'known_hosts')
    o = ['-o', f'UserKnownHostsFile={kh}', '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'StrictHostKeyChecking=yes',
         '-o', 'ConnectTimeout=8', '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3', '-o', 'LogLevel=ERROR',
         '-o', 'ForwardAgent=no', '-o', 'ForwardX11=no']
    env = dict(os.environ)
    env.pop('SSH_AUTH_SOCK', None)
    if mode == 'key':
        o += ['-i', key, '-o', 'IdentitiesOnly=yes', '-o', 'PreferredAuthentications=publickey', '-o', 'BatchMode=yes']
    else:
        o += ['-o', 'PreferredAuthentications=password,keyboard-interactive', '-o', 'PubkeyAuthentication=no',
              '-o', 'NumberOfPasswordPrompts=1', '-o', 'BatchMode=no']
        env.update({'SSH_ASKPASS': _askpass(), 'SSH_ASKPASS_REQUIRE': 'force', 'RERUN_SSH_PW': pw or '', 'DISPLAY': env.get('DISPLAY') or ':0'})
    return o, env


def _auth(pr):
    """-> (mode, pw, key) for an existing profile."""
    if pr['mode'] == 'key':
        return 'key', None, str(sdir() / pr['key_file'])
    pw = kc_get(pr['id'], f"{pr['user']}@{pr['host']}:{pr['port']}")
    if not pw:
        raise SSHError('keychain password missing', 'ไม่พบรหัสผ่านใน Keychain — เพิ่มโปรไฟล์ใหม่')
    return 'password', pw, None


def sftp(pr, commands, mode=None, pw=None, key=None, timeout=SSH_TIMEOUT):
    """Run an sftp batch (list of command lines). Returns (rc, stdout, stderr).
    Key mode: plain `sftp -b -`. Password mode: `sftp -b` forces BatchMode (no password prompt), so a short-lived ssh
    ControlMaster is opened first with the password (SSH_ASKPASS) and the sftp batch rides on that connection."""
    if mode is None:
        mode, pw, key = _auth(pr)
    port = _check_target(pr['host'], pr['port'], pr['user'])
    dest = f"{pr['user']}@{pr['host']}"
    tmpd = None
    try:
        if mode == 'password':
            tmpd = tempfile.mkdtemp(prefix='rrs')
            sock = os.path.join(tmpd, 'm')
            o, env = _opts(pr, 'password', pw, key)
            m = subprocess.run(['ssh', '-M', '-S', sock, '-o', 'ControlPersist=60', '-N', '-f', '-p', str(port)] + o + [dest],
                               capture_output=True, text=True, timeout=timeout, env=env, stdin=subprocess.DEVNULL)
            if m.returncode != 0:
                return m.returncode, '', m.stderr
            o2, env2 = _opts(pr, 'key', None, os.devnull)          # auth comes from the master; keep host-key options
            o2 = [x for x in o2 if x not in ('-i', os.devnull)]
            cmd = ['sftp', '-b', '-', '-P', str(port), '-o', f'ControlPath={sock}', '-o', 'ControlMaster=no'] + o2 + [dest]
            env = env2
        else:
            o, env = _opts(pr, mode, pw, key)
            cmd = ['sftp', '-b', '-', '-P', str(port)] + o + [dest]
        r = subprocess.run(cmd, input='\n'.join(commands) + '\n', capture_output=True, text=True, timeout=timeout, env=env)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        raise SSHError('timeout', 'เชื่อมต่อ SSH หมดเวลา')
    except FileNotFoundError:
        raise SSHError('sftp missing', 'ไม่พบโปรแกรม sftp/ssh ในเครื่อง')
    finally:
        if tmpd:
            try:
                subprocess.run(['ssh', '-S', os.path.join(tmpd, 'm'), '-O', 'exit', dest], capture_output=True, timeout=5, stdin=subprocess.DEVNULL)
            except Exception:
                pass
            shutil.rmtree(tmpd, ignore_errors=True)


def _err_th(stderr):
    s = (stderr or '').lower()
    if 'host key verification failed' in s or 'remote host identification has changed' in s:
        return 'กุญแจของเครื่องปลายทางไม่ตรงกับที่ยืนยันไว้ (อาจถูกสวมรอย) — ปฏิเสธการเชื่อมต่อ'
    if 'permission denied' in s:
        return 'ล็อกอินไม่ผ่าน (ชื่อผู้ใช้/รหัสผ่าน/กุญแจไม่ถูกต้อง)'
    if 'connection refused' in s:
        return 'ปลายทางปฏิเสธการเชื่อมต่อ (พอร์ตผิดหรือยังไม่เปิด SSH)'
    if 'timed out' in s or 'no route' in s or 'could not resolve' in s or 'name or service' in s:
        return 'ติดต่อเครื่องปลายทางไม่ได้ (ที่อยู่ผิด/ปิดอยู่/ไฟร์วอลล์)'
    return 'เชื่อมต่อ SSH ไม่สำเร็จ'


# ---------------------------------------------------------------- host key pinning
def hostkey_scan(host, port=22):
    port = _check_target(host, port, 'x')
    try:
        r = subprocess.run(['ssh-keyscan', '-T', '6', '-p', str(port), '-t', 'ed25519,ecdsa,rsa', host], capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired:
        raise SSHError('timeout', 'ติดต่อเครื่องปลายทางไม่ได้ (หมดเวลา)')
    lines = [l for l in r.stdout.splitlines() if l.strip() and not l.startswith('#')]
    if not lines:
        raise SSHError('no host key', 'ติดต่อ SSH ของเครื่องปลายทางไม่ได้ (ตรวจที่อยู่/พอร์ต/ว่าเปิด SSH แล้ว)')
    fps = []
    for l in lines:
        k = subprocess.run(['ssh-keygen', '-lf', '-', '-E', 'sha256'], input=l + '\n', capture_output=True, text=True, timeout=10).stdout.strip()
        m = re.match(r'^(\d+)\s+(SHA256:\S+)\s+.*\((\w+)\)$', k)
        if m:
            fps.append({'type': m.group(3), 'fp': m.group(2), 'bits': int(m.group(1))})
    if not fps:
        raise SSHError('bad host key', 'อ่านกุญแจเครื่องปลายทางไม่ได้')
    tok = secrets.token_urlsafe(16)
    with _lock:
        now = time.time()
        for t in [t for t, v in _pending.items() if now - v['at'] > 300]:
            _pending.pop(t, None)
        _pending[tok] = {'host': host, 'port': port, 'lines': lines, 'fps': [f['fp'] for f in fps], 'at': now}
    return {'token': tok, 'host': host, 'port': port, 'fingerprints': fps, 'expires_in_s': 300}


def _pin(tok, accepted_fp):
    with _lock:
        p = _pending.get(tok)
    if not p or time.time() - p['at'] > 300:
        raise SSHError('hostkey token expired', 'ข้อมูลกุญแจเครื่องปลายทางหมดอายุ — กด "ตรวจกุญแจเครื่องปลายทาง" ใหม่')
    if accepted_fp not in p['fps']:
        raise SSHError('fingerprint not confirmed', 'ต้องยืนยันลายนิ้วมือ (fingerprint) ของเครื่องปลายทางก่อน')
    kh = sdir() / 'known_hosts'
    have = kh.read_text() if kh.is_file() else ''
    add = [l for l in p['lines'] if l not in have.splitlines()]
    if add:
        atomic_write(kh, have + ('' if have.endswith('\n') or not have else '\n') + '\n'.join(add) + '\n', 0o600)
    return p


# ---------------------------------------------------------------- profiles
def view(pr):
    return {'id': pr['id'], 'label': pr['label'], 'host': pr['host'], 'port': pr['port'], 'user': pr['user'], 'mode': pr['mode'],
            'mode_th': 'กุญแจ SSH (สร้างให้ ไม่เก็บรหัสผ่าน)' if pr['mode'] == 'key' else 'รหัสผ่านใน macOS Keychain',
            'hostkey_fp': pr.get('hostkey_fp'), 'key_fp': pr.get('key_fp'), 'created_at': pr.get('created_at'),
            'last_ok_at': pr.get('last_ok_at'), 'home': pr.get('home')}


def list_profiles():
    return [view(p) for p in _load().values()]


def get_profile(pid):
    p = _load().get(pid)
    if not p:
        raise SSHError('unknown ssh profile', 'ไม่พบโปรไฟล์ SSH นี้', 404)
    return p


def _ls_pwd(out):
    m = re.search(r'Remote working directory:\s*(.+)', out)
    return m.group(1).strip() if m else None


def add_profile(label, host, port, user, password, mode, token, accepted_fp):
    host, user = (host or '').strip(), (user or '').strip()
    port = _check_target(host, port or 22, user)
    if mode not in ('key', 'keychain'):
        raise SSHError('bad mode', 'วิธีเก็บการยืนยันตัวตนไม่ถูกต้อง')
    if not password or len(password) > 512:
        raise SSHError('password required', 'ต้องใส่รหัสผ่าน (ใช้ครั้งเดียวเพื่อติดตั้งกุญแจ หรือเก็บใน Keychain ตามที่เลือก)')
    if mode == 'keychain' and not keychain_available():
        raise SSHError('keychain unavailable', 'ใช้ Keychain ได้เฉพาะ macOS — เลือกวิธีติดตั้งกุญแจ SSH')
    p = _pin(token, accepted_fp)
    if p['host'] != host or p['port'] != port:
        raise SSHError('host mismatch', 'ที่อยู่/พอร์ตไม่ตรงกับที่ตรวจกุญแจไว้ — ตรวจกุญแจใหม่')
    pid = 'ssh-' + secrets.token_hex(4)
    pr = {'id': pid, 'label': (label or f'{user}@{host}').strip()[:60], 'host': host, 'port': port, 'user': user, 'mode': mode,
          'hostkey_fp': accepted_fp, 'created_at': int(time.time())}
    acct = f'{user}@{host}:{port}'
    try:
        if mode == 'key':
            kf = f'id_ed25519_{pid}'
            kpath = sdir() / kf
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', f'rerun-app-{pid}', '-f', str(kpath)], check=True, capture_output=True, timeout=30)
            os.chmod(kpath, 0o600)
            pub = (sdir() / (kf + '.pub')).read_text().strip()
            pr['key_file'] = kf
            pr['key_fp'] = subprocess.run(['ssh-keygen', '-lf', str(kpath) + '.pub', '-E', 'sha256'], capture_output=True, text=True).stdout.split()[1]
            _install_key(pr, pub, password)
            rc, out, err = sftp(pr, ['pwd'])
            if rc != 0:
                raise SSHError('key login failed', 'ติดตั้งกุญแจแล้วแต่ล็อกอินด้วยกุญแจไม่ได้ — เซิร์ฟเวอร์อาจไม่ยอมรับ authorized_keys (' + _err_th(err) + ')')
        else:
            kc_set(pid, acct, password)
            rc, out, err = sftp(pr, ['pwd'])
            if rc != 0:
                raise SSHError('password login failed', _err_th(err))
        pr['home'] = _ls_pwd(out)
        pr['last_ok_at'] = int(time.time())
    except Exception:
        # nothing half-installed stays behind
        for suffix in ('', '.pub'):
            try:
                (sdir() / f'id_ed25519_{pid}{suffix}').unlink()
            except FileNotFoundError:
                pass
        if mode == 'keychain':
            kc_del(pid, acct)
        raise
    finally:
        password = None
    with _lock:
        allp = _load(); allp[pid] = pr; _save(allp)
        _pending.pop(token, None)
    log('ssh profile added', pid, user + '@' + host, 'mode', mode)
    return view(pr)


def _install_key(pr, pub, password):
    """ssh-copy-id over SFTP (works for any SFTP server incl. Windows OpenSSH): merge the public key into ~/.ssh/authorized_keys."""
    tmp = Path(tempfile.mkdtemp(prefix='rrssh_'))
    try:
        ak = tmp / 'authorized_keys'
        # 1) fetch the current file if it exists (errors ignored)
        sftp(pr, ['-mkdir .ssh', f'-get .ssh/authorized_keys {_quote_path(str(ak))}'], mode='password', pw=password)
        cur = ak.read_text() if ak.is_file() else ''
        if pub.split()[1] not in cur:
            ak.write_text(cur + ('' if (not cur or cur.endswith('\n')) else '\n') + pub + '\n')
            os.chmod(ak, 0o600)
            rc, out, err = sftp(pr, [f'put {_quote_path(str(ak))} .ssh/authorized_keys', 'chmod 600 .ssh/authorized_keys', '-chmod 700 .ssh'],
                                mode='password', pw=password)
            if rc != 0:
                raise SSHError('install failed', _err_th(err) if 'denied' in err.lower() else 'ติดตั้งกุญแจบนเครื่องปลายทางไม่สำเร็จ (เขียน ~/.ssh/authorized_keys ไม่ได้)')
        else:
            rc, out, err = sftp(pr, ['pwd'], mode='password', pw=password)
            if rc != 0:
                raise SSHError('login failed', _err_th(err))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test(pid):
    pr = get_profile(pid)
    t0 = time.time()
    rc, out, err = sftp(pr, ['pwd'])
    ok = rc == 0
    if ok:
        with _lock:
            allp = _load(); allp[pid]['last_ok_at'] = int(time.time()); allp[pid]['home'] = _ls_pwd(out); _save(allp)
    return {'ok': ok, 'ms': int((time.time() - t0) * 1000), 'home': _ls_pwd(out) if ok else None,
            'error': None if ok else _err_th(err)}


def delete_profile(pid):
    pr = get_profile(pid)
    for suffix in ('', '.pub'):
        try:
            (sdir() / f"{pr.get('key_file', 'x')}{suffix}").unlink()
        except FileNotFoundError:
            pass
    if pr['mode'] == 'keychain':
        kc_del(pid, f"{pr['user']}@{pr['host']}:{pr['port']}")
    with _lock:
        allp = _load(); allp.pop(pid, None); _save(allp)
    log('ssh profile removed', pid)
    return {'ok': True, 'note': 'ลบกุญแจ/รหัสผ่านในเครื่องนี้แล้ว — กุญแจสาธารณะยังค้างใน ~/.ssh/authorized_keys ของเครื่องปลายทาง ลบเองได้ถ้าต้องการ'}


# ---------------------------------------------------------------- browsing / finding
def _parse_ls(text):
    """-> {dir: [entries]} keyed by the dir named in the echoed `sftp> ls -l "dir"` line."""
    cur, out = None, {}
    for ln in text.splitlines():
        m = re.match(r'^sftp> -?ls -l "(.*)"\s*$', ln)
        if m:
            cur = m.group(1).replace('\\"', '"').replace('\\\\', '\\')
            out.setdefault(cur, [])
            continue
        if cur is None or ln.startswith('sftp>'):
            continue
        m = LS_RE.match(ln)
        if not m:
            continue
        t, size, date, name = m.groups()
        link = ''
        if t == 'l' and ' -> ' in name:
            name, link = name.split(' -> ', 1)
        if name in ('.', '..'):
            continue
        out[cur].append({'name': name, 'type': 'dir' if t == 'd' else ('link' if t == 'l' else 'file'), 'size': int(size), 'date': date, 'link': link})
    return out


def list_remote(pid, path='', files=False, fmax=60):
    pr = get_profile(pid)
    path = (path or pr.get('home') or '.').strip()
    if not path.startswith('/') and path != '.':
        raise SSHError('absolute path required', 'พาธต้องขึ้นต้นด้วย /')
    rc, out, err = sftp(pr, ['pwd', f'ls -l {_quote_path(path)}'])
    if rc != 0:
        raise SSHError('list failed', 'เปิดโฟลเดอร์นี้ไม่ได้ (' + _err_th(err) + ')' if 'denied' not in err.lower() and 'no such' not in err.lower() and 'not found' not in err.lower() else 'เปิดโฟลเดอร์นี้ไม่ได้ (ไม่มีสิทธิ์หรือไม่มีโฟลเดอร์นี้)')
    ent = next(iter(_parse_ls(out).values()), [])
    real = path if path != '.' else (_ls_pwd(out) or '.')
    ent = [e for e in ent if not e['name'].startswith('.')]
    dirs = [dict(e, path=posix_join(real, e['name'])) for e in sorted(ent, key=lambda e: e['name'].lower()) if e['type'] in ('dir', 'link')]
    fl = [e for e in sorted(ent, key=lambda e: e['name'].lower()) if e['type'] == 'file' and files and e['name'].lower().endswith(MEDIA_EXT)][:fmax]
    parent = None if real in ('/', '.') else (posix_dir(real) or '/')
    return {'id': pid, 'path': real, 'parent': parent, 'dirs': dirs, 'files': fl, 'label': pr['label'], 'home': pr.get('home')}


def posix_join(a, b):
    return (a.rstrip('/') + '/' + b) if a != '/' else '/' + b


def posix_dir(p):
    d = p.rstrip('/').rsplit('/', 1)[0]
    return d or '/'


def find_remote(pid, root, prefix, exts, depth=3, max_dirs=120):
    """Breadth-first search (one sftp session per level). Returns [{path,name,size}] files whose name starts with `prefix`."""
    pr = get_profile(pid)
    hits, level, seen = [], [root], 0
    for d in range(depth):
        if not level or seen >= max_dirs:
            break
        batch = level[:max_dirs - seen]
        seen += len(batch)
        now = time.time()
        todo = [x for x in batch if (pid, x) not in _listing_cache or now - _listing_cache[(pid, x)][0] > 60]
        if todo:
            rc, out, err = sftp(pr, [f'-ls -l {_quote_path(x)}' for x in todo])
            parsed = _parse_ls(out)
            for x in todo:
                _listing_cache[(pid, x)] = (now, parsed.get(x, []))
            if rc != 0 and not parsed:
                raise SSHError('find failed', _err_th(err))
        nxt = []
        for x in batch:
            for e in _listing_cache[(pid, x)][1]:
                if e['name'].startswith('.'):
                    continue
                if e['type'] == 'dir':
                    nxt.append(posix_join(x, e['name']))
                elif e['type'] == 'file' and e['name'].startswith(prefix) and e['name'].lower().endswith(exts):
                    hits.append({'path': posix_join(x, e['name']), 'name': e['name'], 'size': e['size']})
        level = nxt
    return hits


# ---------------------------------------------------------------- local cache copy (so OBS can play it)
def split_ssh_path(p):
    m = re.match(r'^ssh://(ssh-[0-9a-f]{8})(/.*)$', p or '')
    return (m.group(1), m.group(2)) if m else (None, None)


def cache_path(pid, rpath):
    rel = re.sub(r'[^\w.\- ()\u0E00-\u0E7F/]', '_', rpath.lstrip('/')).replace('..', '_')
    return cache_dir() / pid / rel


def cached_local(pid, rpath, size):
    """Local cache copy path if it is complete (same size as the remote file), else ''."""
    p = cache_path(pid, rpath)
    try:
        if p.is_file() and (size is None or p.stat().st_size == size):
            return str(p)
    except OSError:
        pass
    return ''


def fetch(pid, rpath):
    """Start copying a remote file into the cache (background). Returns job dict. Resumable (reget) + size verified + atomic rename."""
    pid2, rp2 = split_ssh_path(rpath)
    if pid2:                                   # accept the ssh://<id>/<path> form the finder returns
        pid, rpath = pid2, rp2
    pr = get_profile(pid)
    if not rpath.startswith('/'):
        raise SSHError('absolute path required', 'พาธต้องขึ้นต้นด้วย /')
    rc, out, err = sftp(pr, [f'ls -l {_quote_path(rpath)}'])
    ent = [e for v in _parse_ls(out).values() for e in v]
    if rc != 0 or not ent:
        raise SSHError('remote file not found', 'ไม่พบไฟล์บนเครื่องปลายทาง')
    size = ent[0]['size']
    dst = cache_path(pid, rpath)
    if cached_local(pid, rpath, size):
        return {'job': None, 'state': 'cached', 'local': str(dst), 'size': size}
    dst.parent.mkdir(parents=True, exist_ok=True)
    cd = cache_dir()
    used = sum(f.stat().st_size for f in cd.rglob('*') if f.is_file() and not f.name.endswith('.part'))
    free = shutil.disk_usage(str(cd)).free
    if free < size + 2 * 1024 ** 3:
        raise SSHError('not enough disk', 'พื้นที่ว่างในเครื่องไม่พอสำหรับไฟล์นี้ (ต้องเหลืออย่างน้อย 2 GB หลังคัดลอก)', 409)
    if (used + size) / 1e9 > cache_max_gb():
        raise SSHError('cache full', f'แคชเต็ม (เกิน {cache_max_gb():g} GB) — ลบไฟล์เก่าในแคชก่อน', 409)
    part = Path(str(dst) + '.part')
    jid = secrets.token_hex(4)
    job = {'job': jid, 'state': 'running', 'id': pid, 'remote': rpath, 'local': str(dst), 'size': size, 'done': part.stat().st_size if part.exists() else 0,
           'started': time.time(), 'error': None}
    with _lock:
        if any(j['state'] == 'running' and j['remote'] == rpath and j['id'] == pid for j in _jobs.values()):
            raise SSHError('already running', 'กำลังคัดลอกไฟล์นี้อยู่แล้ว', 409)
        _jobs[jid] = job
    threading.Thread(target=_fetch_run, args=(pr, rpath, dst, part, job), daemon=True).start()
    return dict(job)


def _fetch_run(pr, rpath, dst, part, job):
    try:
        verb = 'reget' if part.exists() and part.stat().st_size > 0 else 'get'
        stop = threading.Event()

        def watch():
            while not stop.wait(1):
                try:
                    job['done'] = part.stat().st_size
                except OSError:
                    pass
        threading.Thread(target=watch, daemon=True).start()
        try:
            rc, out, err = sftp(pr, [f'{verb} {_quote_path(rpath)} {_quote_path(str(part))}'], timeout=6 * 3600)
        finally:
            stop.set()
        if rc != 0:
            raise SSHError('copy failed', _err_th(err))
        if part.stat().st_size != job['size']:
            raise SSHError('size mismatch', 'ขนาดไฟล์ที่คัดลอกไม่ตรงกับต้นฉบับ')
        replaced = None
        if dst.exists():     # a stale/incomplete cache file of another size: it is replaced, but never silently (copy log + Telegram)
            replaced = dst.stat().st_size
        os.replace(part, dst)
        job.update(state='done', done=job['size'])
        try:
            import copylog
            copylog.record('ssh_fetch', f"ssh://{pr['id']}{rpath}", pr.get('label') or pr['id'], dst, job['size'],
                           status='replaced-stale' if replaced is not None else 'done',
                           note=(f'แทนไฟล์แคชเก่าขนาด {replaced} ไบต์ที่ไม่ตรงกับต้นฉบับ · ' if replaced is not None else '') + 'ดึงจากที่เก็บ SSH เข้าแคชในเครื่องนี้ (ต้นฉบับไม่ถูกแตะ)')
        except Exception:
            pass
        log('ssh fetch done', pr['id'], dst.name)
    except Exception as e:
        job.update(state='error', error=getattr(e, 'th', None) or str(e)[:120])
        log('ssh fetch failed', pr['id'], type(e).__name__)
        try:
            import copylog
            copylog.record('ssh_fetch', f"ssh://{pr['id']}{rpath}", pr.get('label') or pr['id'], dst, job.get('size'), status='error', error=job['error'])
        except Exception:
            pass


def jobs():
    with _lock:
        return [dict(j) for j in _jobs.values()]


def job(jid):
    with _lock:
        j = _jobs.get(jid)
    if not j:
        raise SSHError('unknown job', 'ไม่พบงานคัดลอกนี้', 404)
    return dict(j)


def cache_list():
    cd = cache_dir()
    out = []
    for f in cd.rglob('*'):
        if f.is_file():
            out.append({'path': str(f), 'name': f.name, 'size': f.stat().st_size, 'partial': f.name.endswith('.part'),
                        'modified': int(f.stat().st_mtime)})
    return {'dir': str(cd), 'max_gb': cache_max_gb(), 'files': sorted(out, key=lambda x: -x['modified'])}


def cache_delete(path):
    cd = cache_dir().resolve()
    p = Path(path).resolve()
    if cd not in p.parents or not p.is_file():
        raise SSHError('not in cache', 'ลบได้เฉพาะไฟล์ในแคช')
    p.unlink()
    return {'ok': True}
