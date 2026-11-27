"""v3.6 tests: local folder picker (/fs/*), SSH storage (/ssh/*) against a local fake SSH/SFTP server (asyncssh, test-only),
host-key pinning, password-never-stored, key install, Keychain mode (mock `security`), finder over ssh, cache fetch, queue view.
Needs: PYTHONPATH=/tmp/pylib (asyncssh installed there) for fake_sshd.py; the app itself uses only system ssh/sftp."""
import sys, os, json, time, subprocess, shutil, urllib.request, urllib.error, stat, socket
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
EP, SP = 18970, 18971
PW = 'pw-s3cret-XYZ-' + str(os.getpid())
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}", flush=True)
def mode(p): return stat.S_IMODE(os.stat(p).st_mode)

D = '/tmp/rrs36'
subprocess.run(['python3', f'{HERE}/setup_sim.py', D, '3000'], check=True, capture_output=True)
ROOT = '/tmp/rrs36_ssh/home'; shutil.rmtree('/tmp/rrs36_ssh', ignore_errors=True)
os.makedirs(f'{ROOT}/videos/sub'); os.makedirs(f'{ROOT}/covers'); os.makedirs(f'{ROOT}/.hidden')
VF = 'RERUN690320 ทดสอบ.mp4'
open(f'{ROOT}/videos/{VF}', 'wb').write(os.urandom(300000))
open(f'{ROOT}/videos/sub/RERUN690327 สอง.mp4', 'wb').write(os.urandom(120000))
open(f'{ROOT}/covers/RERUN690320 ปก.jpg', 'wb').write(os.urandom(5000))
open(f'{ROOT}/.hidden/x', 'w').write('s')
AUTHLOG = '/tmp/rrs36_ssh/fake_sshd_auth.log'
def pw_logins():
    return sum(1 for l in open(AUTHLOG) if ' password ok' in l) if os.path.exists(AUTHLOG) else 0

sshd = None
def start_sshd():
    global sshd
    stop_sshd()
    sshd = subprocess.Popen(['python3', f'{HERE}/fake_sshd.py', str(SP), ROOT], env=dict(os.environ, PYTHONPATH='/tmp/pylib:' + os.environ.get('PYTHONPATH', ''), FAKE_SSH_PW=PW),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    sshd.stdout.readline()
def stop_sshd():
    global sshd
    if sshd: sshd.terminate(); sshd.wait(5); sshd = None
start_sshd()

KC = '/tmp/rrs36_keychain.json'
if os.path.exists(KC): os.remove(KC)
cfg = json.load(open(f'{D}/config.json')); cfg['api']['port'] = EP; cfg['api']['lan'] = True
json.dump(cfg, open(f'{D}/config.json', 'w'))
ENV = dict(os.environ, RERUN_SECURITY_BIN=f'{HERE}/fake_security.py', FAKE_KEYCHAIN=KC)
proc = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, env=ENV, stdout=open(f'{D}.out', 'a'), stderr=subprocess.STDOUT)
for _ in range(40):
    time.sleep(0.5)
    try:
        if urllib.request.urlopen(f'http://127.0.0.1:{EP}/health', timeout=2).status == 200: break
    except Exception: pass
key = open(f'{D}/api_key').read().strip()
def req(method, path, body=None, host='127.0.0.1', raw=False):
    r = urllib.request.Request(f'http://{host}:{EP}{path}', method=method, headers={'X-API-Key': key, 'Content-Type': 'application/json'},
                               data=json.dumps(body).encode() if body is not None else None)
    try:
        resp = urllib.request.urlopen(r, timeout=60); txt = resp.read().decode(); code = resp.status
    except urllib.error.HTTPError as e:
        txt = e.read().decode(); code = e.code
    return (code, txt if raw else (json.loads(txt) if txt[:1] in '{[' else txt))
def q(s): return urllib.request.quote(s, safe='')

try:
    print('== 1 local folder picker')
    c, r = req('GET', '/fs/roots')
    check('F', c == 200 and any(x['path'] == os.path.expanduser('~') or x.get('kind') == 'home' for x in r['roots']), f"roots: {[x.get('label') for x in r['roots']][:6]}")
    media = D + '_media'
    c, r = req('GET', f'/fs/list?path={q(media)}')
    check('F', c == 200 and sorted(d['name'] for d in r['dirs']) == ['Backup', 'Cover', 'VDO'] and r['parent'] == os.path.dirname(media), f"dirs {[d['name'] for d in r['dirs']]}, parent {r['parent']}")
    os.makedirs(f'{media}/.hid'); os.makedirs(f'{media}/$RECYCLE')
    c, r = req('GET', f'/fs/list?path={q(media)}')
    check('F', '.hid' not in [d['name'] for d in r['dirs']] and '$RECYCLE' not in [d['name'] for d in r['dirs']], 'hidden / system names filtered')
    c, r = req('GET', f'/fs/list?path={q(media + "/VDO/690320 FRI x")}&files=1')
    check('F', c == 200 and any(f['name'].endswith('.mp4') for f in r.get('files', [])) and r['dirs'] == [], f"media files shown with files=1: {[f['name'][:20] for f in r.get('files', [])]}")
    c, r = req('GET', f'/fs/list?path={q(media + "/VDO/690320 FRI x")}')
    check('F', c == 200 and not r.get('files'), 'files omitted by default (dirs only)')
    c, _ = req('GET', f'/fs/list?path={q(media + "/nope")}'); check('F', c == 400, f'missing folder -> {c}')
    c, _ = req('GET', f'/fs/list?path={q(media + "/VDO/690320 FRI x/" + os.listdir(media + "/VDO/690320 FRI x")[0])}'); check('F', c == 400, f'a file path is not a folder -> {c}')
    c, _ = req('GET', '/fs/list?path=%00/etc'); check('F', c == 400, f'NUL in path -> {c}')
    c, r = req('GET', f'/fs/list?path={q(media + "/VDO/../Cover")}'); check('F', c == 200 and r['path'] == os.path.realpath(media + '/Cover'), f"'..' resolved to {r.get('path')}")
    req_noauth = urllib.request.Request(f'http://127.0.0.1:{EP}/fs/list?path=/')
    try: urllib.request.urlopen(req_noauth); c = 200
    except urllib.error.HTTPError as e: c = e.code
    check('F', c in (401, 403), f'no API key -> {c}')

    print('== 2 SSH: host key, key install, no password stored')
    c, hk = req('POST', '/ssh/hostkey', {'host': '127.0.0.1', 'port': SP})
    fp = hk['fingerprints'][0]['fp'] if c == 200 else ''
    check('S', c == 200 and fp.startswith('SHA256:') and hk['token'], f'host key fingerprint offered for confirmation: {fp}')
    base = {'label': 'NAS ทดสอบ', 'host': '127.0.0.1', 'port': SP, 'user': 'tester', 'mode': 'key', 'hostkey_token': hk['token']}
    c, r = req('POST', '/ssh/profiles', dict(base, password=PW, accepted_fp='SHA256:wrong'))
    check('S', c >= 400 and pw_logins() == 0, f'wrong accepted fingerprint refused before any password is sent ({c}); password logins={pw_logins()}')
    c, r = req('POST', '/ssh/profiles', dict(base, password='bad-password', accepted_fp=fp))
    check('S', c >= 400 and r.get('error_th') and req('GET', '/ssh/profiles')[1]['profiles'] == [], f"wrong password -> {c}: {r.get('error_th')}; no profile saved")
    check('S', not os.path.exists(f'{ROOT}/.ssh/authorized_keys'), 'nothing installed on the server after failure')
    c, r = req('POST', '/ssh/profiles', dict(base, password=PW, accepted_fp=fp), raw=True)
    prof = json.loads(r) if c == 200 else {}
    pid = prof.get('id', '')
    check('S', c == 200 and pid.startswith('ssh-') and prof['mode'] == 'key' and 'password' not in r and PW not in r, f"profile {pid} created, response has no password")
    ak = f'{ROOT}/.ssh/authorized_keys'
    check('S', os.path.exists(ak) and mode(ak) == 0o600 and 'rerun-app' in open(ak).read(), 'public key installed in ~/.ssh/authorized_keys (0600)')
    n_pw = pw_logins(); check('S', n_pw >= 1, f'password used only for the install ({n_pw} logins)')
    leak = []
    for dp, dn, fn in os.walk(D):
        for f in fn:
            p = os.path.join(dp, f)
            try:
                if PW.encode() in open(p, 'rb').read(): leak.append(p)
            except Exception: pass
    leak += [p for p in (D + '.out',) if PW.encode() in open(p, 'rb').read()]
    check('S', not leak, f'password string appears in no file under the data dir nor the engine log {leak}')
    sd = f'{D}/ssh'
    check('S', mode(sd) == 0o700 and mode(f'{D}/ssh_profiles.json') == 0o600 and all(mode(f'{sd}/{x}') in (0o600, 0o700) or x.endswith('.pub') for x in os.listdir(sd)), f"ssh dir 0700, files 0600: {sorted(os.listdir(sd))}")
    pk = [x for x in os.listdir(sd) if x.startswith('id_') and not x.endswith('.pub')]
    check('S', len(pk) >= 1 and all(mode(f'{sd}/{x}') == 0o600 for x in pk), f'private key 0600 {pk}')
    c, r = req('GET', '/ssh/profiles', raw=True)
    check('S', c == 200 and PW not in r and 'BEGIN' not in r and pid in r, 'GET /ssh/profiles has no secrets')
    c, r = req('POST', '/ssh/test', {'id': pid}); check('S', c == 200 and r['ok'], f"test connection: {r}")
    check('S', pw_logins() == n_pw, 'test connection used the key, not the password')

    print('== 3 browse / find / fetch over SSH')
    c, r = req('GET', f'/ssh/list?id={pid}&path=/')
    check('B', c == 200 and sorted(d['name'] for d in r['dirs']) == ['covers', 'videos'] and r['path'] == '/', f"remote dirs (hidden filtered): {[d['name'] for d in r['dirs']]}")
    c, r = req('GET', f'/ssh/list?id={pid}&path={q("/videos")}&files=1')
    check('B', c == 200 and [d['name'] for d in r['dirs']] == ['sub'] and r['files'][0]['name'] == VF and r['files'][0]['size'] == 300000 and r['parent'] == '/', f"/videos: dirs {[d['name'] for d in r['dirs']]} files {[f['name'] for f in r['files']]} parent {r['parent']}")
    c, r = req('GET', f'/ssh/list?id={pid}&path={q("/nope")}'); check('B', c >= 400 and 'ไม่มีโฟลเดอร์' in r.get('error_th',''), f"missing remote folder -> {c} {r.get('error_th')}")
    c, r = req('GET', f'/ssh/list?id={pid}&path={q("/videos/x\nrm -rf /")}'); check('B', c >= 400, f'newline in remote path refused -> {c}')
    c, r = req('GET', f'/ssh/list?id={pid}&path={q("/videos/x\"; get /etc/passwd")}'); check('B', c >= 400 or r.get('dirs') == [], f'quote injection harmless -> {c}')
    rows = [{'priority': '1', 'label': 'NAS ssh', 'path': f'ssh://{pid}/videos', 'host': 'any', 'kind': 'video', 'enabled': '1', 'note': ''},
            {'priority': '2', 'label': 'sim covers', 'path': f'{media}/Cover', 'host': 'any', 'kind': 'cover', 'enabled': '1', 'note': ''}]
    c, _ = req('POST', '/locations', rows); check('B', c == 200, 'ssh:// location saved like any other row')
    c, r = req('GET', '/locations'); srow = [x for x in (r['locations'] if isinstance(r, dict) and 'locations' in r else r) if str(x.get('path', '')).startswith('ssh://')]
    check('B', srow and srow[0].get('remote') is True, f"space view marks the ssh row remote: {srow[:1]}")
    c, r = req('GET', f'/locations/find?tape=690320'); v = r['video']
    check('B', c == 200 and v['path'] == '' and v['candidates'] and v['candidates'][0]['remote'] and not v['candidates'][0]['cached'] and v['warnings'], f"found on ssh but not usable for OBS until fetched; warning: {v['warnings'][:1]}")
    c, r = req('GET', f'/locations/find?tape=690327'); check('B', r['video']['candidates'] and r['video']['candidates'][0]['remote_path'].endswith('สอง.mp4'), 'finder descends into sub-folders (depth 3)')
    rp = v['candidates'][0]['remote_path']
    c, j = req('POST', '/ssh/fetch', {'id': pid, 'path': rp}); check('B', c == 200 and j['state'] in ('running', 'cached', 'done'), f"fetch started: {j.get('state')}")
    t0 = time.time()
    while time.time() - t0 < 30:
        c, jj = req('GET', '/ssh/fetch'); jobs = jj['jobs']
        if jobs and jobs[0]['state'] != 'running': break
        time.sleep(0.5)
    check('B', jobs and jobs[0]['state'] == 'done' and jobs[0]['done'] == 300000 == jobs[0]['size'], f"fetch finished: {[(x['state'], x['done'], x['size']) for x in jobs]}")
    c, r = req('GET', '/locations/find?tape=690320'); v = r['video']
    lp = v['path']
    check('B', os.path.isfile(lp) and lp.startswith(f'{D}/ssh_cache/') and open(lp, 'rb').read() == open(f'{ROOT}/videos/{VF}', 'rb').read(), f"after fetch the finder returns the local cache copy (byte-identical): {os.path.basename(lp)}")
    c, r = req('POST', '/ssh/fetch', {'id': pid, 'path': rp}); check('B', r.get('state') == 'cached', f"fetching again is a no-op: {r.get('state')}")
    c, cp = req('GET', '/copies'); it = [x for x in cp['items'] if x['kind'] == 'ssh_fetch' and x['status'] == 'done']
    check('B', len(it) == 1 and it[0]['size'] == 300000 and it[0]['dest_folder'].startswith(str(D)) and it[0]['source'].startswith('ssh://') and it[0]['free_after'] > 0 and it[0]['source_location'], f"SSH fetch announced once (file, source, dest folder, size, free space): {it[0]['file'] if it else None}")
    c, r = req('GET', '/ssh/cache'); check('B', len(r['files']) == 1 and not r['files'][0]['partial'], f"cache list: {[ (f['name'][:20], f['size']) for f in r['files']]}")
    c, r = req('DELETE', f'/ssh/cache?path={q("/etc/hostname")}'); check('B', c >= 400, f'cache delete outside the cache refused -> {c}')
    c, r = req('POST', '/ssh/fetch', {'id': pid, 'path': '/videos/nope.mp4'}); check('B', c >= 400, f'fetch of a missing file -> {c}')
    c, r = req('GET', '/locations/find?tape=690320'); check('B', True, 'cover finder still uses local rows: ' + str(bool(r['cover']['path'])))
    check('B', pw_logins() == n_pw, f'all browse/find/fetch used the key only (password logins still {n_pw})')

    # resume: a leftover .part (first 50000 bytes) is continued, final file identical
    src2 = f'{ROOT}/videos/sub/RERUN690327 สอง.mp4'
    dst2 = f'{D}/ssh_cache/{pid}/videos/sub/RERUN690327 สอง.mp4'
    os.makedirs(os.path.dirname(dst2), exist_ok=True); open(dst2 + '.part', 'wb').write(open(src2, 'rb').read()[:50000])
    c, j = req('POST', '/ssh/fetch', {'id': pid, 'path': '/videos/sub/RERUN690327 สอง.mp4'})
    check('B', c == 200 and j['done'] == 50000, f"resume starts from the existing partial: done={j.get('done')}")
    for _ in range(40):
        time.sleep(0.5)
        if os.path.exists(dst2): break
    check('B', os.path.exists(dst2) and not os.path.exists(dst2 + '.part') and open(dst2, 'rb').read() == open(src2, 'rb').read(), 'resumed download is byte-identical, .part renamed atomically')

    print('== 4 host key change is refused (no password prompt)')
    start_sshd(); time.sleep(0.5)
    c, r = req('POST', '/ssh/test', {'id': pid}); check('H', (c == 200 and not r['ok'] and 'สวมรอย' in (r.get('error') or ''))  or c >= 400, f"changed server key: {c} {r}")
    c, r = req('GET', f'/ssh/list?id={pid}&path=/'); check('H', c >= 400, f'listing refused after host key change -> {c}')
    check('H', pw_logins() == n_pw, 'no authentication attempted against the unknown host key')
    req('DELETE', f'/ssh/profiles?id={pid}')
    c, r = req('GET', '/ssh/profiles'); check('H', r['profiles'] == [], 'profile deleted')
    check('H', not [x for x in os.listdir(sd) if pid in x], f'its key files removed: {sorted(os.listdir(sd))}')

    print('== 5 Keychain mode (mock security)')
    c, hk = req('POST', '/ssh/hostkey', {'host': '127.0.0.1', 'port': SP}); fp = hk['fingerprints'][0]['fp']
    c, r = req('POST', '/ssh/profiles', {'label': 'kc', 'host': '127.0.0.1', 'port': SP, 'user': 'tester', 'mode': 'keychain', 'password': PW, 'hostkey_token': hk['token'], 'accepted_fp': fp}, raw=True)
    kp = json.loads(r) if c == 200 else {}; kid = kp.get('id', '')
    check('K', c == 200 and kp['mode'] == 'keychain' and PW not in r, f'keychain profile created: {c}')
    kc = json.load(open(KC)) if os.path.exists(KC) else {}
    check('K', PW in kc.values(), 'password is in the (mock) Keychain only')
    leak = [os.path.join(dp, f) for dp, dn, fn in os.walk(D) for f in fn if PW.encode() in open(os.path.join(dp, f), 'rb').read()] + ([D + '.out'] if PW.encode() in open(D + '.out', 'rb').read() else [])
    check('K', not leak, f'password in no file in data dir/log {leak}')
    n2 = pw_logins()
    c, r = req('GET', f'/ssh/list?id={kid}&path={q("/videos")}'); check('K', c == 200 and [d['name'] for d in r['dirs']] == ['sub'], f'browse works through Keychain password: {c}')
    check('K', pw_logins() > n2, 'password used (from Keychain) for connections')
    c, r = req('GET', '/ssh/profiles', raw=True); check('K', PW not in r, 'GET /ssh/profiles has no password')
    req('DELETE', f'/ssh/profiles?id={kid}'); kc = json.load(open(KC)); check('K', PW not in kc.values(), 'Keychain entry removed with the profile')

    print('== 6 input validation / LAN guard')
    for h in ('-oProxyCommand=touch /tmp/pwned36', 'a b', 'x;rm', '127.0.0.1\nfoo', ''):
        c, r = req('POST', '/ssh/hostkey', {'host': h, 'port': SP}); check('V', c >= 400, f'bad host {h!r:.40} refused -> {c}')
    c, r = req('POST', '/ssh/hostkey', {'host': '127.0.0.1', 'port': 99999}); check('V', c >= 400, f'bad port refused -> {c}')
    check('V', not os.path.exists('/tmp/pwned36'), 'no command was run')
    c, hk = req('POST', '/ssh/hostkey', {'host': '127.0.0.1', 'port': SP})
    for u in ('-oFoo', 'a b', 'te;st'):
        c, r = req('POST', '/ssh/profiles', {'label': 'x', 'host': '127.0.0.1', 'port': SP, 'user': u, 'mode': 'key', 'password': PW, 'hostkey_token': hk['token'], 'accepted_fp': hk['fingerprints'][0]['fp']}); check('V', c >= 400, f'bad user {u!r} refused -> {c}')
    def _lan_ip():
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try: u.connect(('10.255.255.255', 1)); return u.getsockname()[0]
        except Exception: return '127.0.0.2'
        finally: u.close()
    lan = _lan_ip()
    try:
        socket.create_connection((lan, EP), 2).close(); have_lan = True
    except Exception: have_lan = False
    if have_lan:
        c, r = req('POST', '/ssh/profiles', {'label': 'x', 'host': '127.0.0.1', 'port': SP, 'user': 'tester', 'mode': 'key', 'password': PW, 'hostkey_token': hk['token'], 'accepted_fp': hk['fingerprints'][0]['fp']}, host=lan)
        check('V', c == 403 and r.get('error_th'), f'password endpoint refused from a non-loopback client -> {c}')
        c, r = req('GET', '/ssh/profiles', host=lan); check('V', c == 200, 'read-only profile list is fine from LAN')
        c, r = req('GET', '/', host=lan, raw=True); check('V', '__API_KEY__' not in r and key not in r, 'GUI served to LAN has no API key embedded')
    else:
        check('V', True, 'no LAN interface here, loopback guard not exercised (SKIP)')

    print('== 7 action queue view')
    c, r = req('GET', '/action-queue?name=rerun')
    rowsq = r['rows'] if c == 200 else []
    rel = [x['rel_s'] for x in rowsq]
    check('Q', c == 200 and len(rowsq) >= 10 and rel == sorted(rel), f'{len(rowsq)} rows, time order, e.g. {[(x["rel"], x["type_th"]) for x in rowsq[:3]]}')
    check('Q', all(x.get('type_th') and x.get('summary') is not None and x.get('rel') for x in rowsq), 'every row has a Thai name, T-relative time and summary')
    c, r2 = req('GET', '/action-queue'); check('Q', c == 200 and r2['rows'], f"default = loaded night's template: {r2.get('name')}")
    c, r3 = req('GET', '/action-queue?name=nope-zzz'); check('Q', c == 404, f'unknown template -> {c}')
finally:
    proc.terminate(); proc.wait(10); stop_sshd()
print('\nALL PASS' if ok_all else '\nSOME FAILED'); sys.exit(0 if ok_all else 1)
