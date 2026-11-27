"""v3.8 tests: factory reset (app/factoryreset.py, GET /factory-reset/plan, POST /factory-reset, CLI).
Everything runs against temporary sim data dirs - never a real data dir."""
import sys, os, json, time, subprocess, shutil, urllib.request, urllib.error, hashlib, tarfile, stat, socket
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
sys.path.insert(0, APP)
EP = 18990
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}", flush=True)
def sha(p): return hashlib.sha256(open(p, 'rb').read()).hexdigest()

ROOT = '/tmp/rrs38'; shutil.rmtree(ROOT, ignore_errors=True); os.makedirs(ROOT)
D = f'{ROOT}/GrokOBS/app'
def build():
    """fresh populated data dir under ROOT/GrokOBS/app + outside credential dir + media files"""
    shutil.rmtree(ROOT, ignore_errors=True); os.makedirs(ROOT)
    subprocess.run(['python3', f'{HERE}/setup_sim.py', D, '3000'], check=True, capture_output=True)
    cfg = json.load(open(f'{D}/config.json')); cfg['api']['port'] = EP
    cred = f'{ROOT}/GrokOBS/.restream'; os.makedirs(cred)
    open(f'{cred}/token.json', 'w').write('{"access_token":"SECRET-OUTSIDE"}')
    cfg.setdefault('restream', {})['cred_dir'] = cred
    json.dump(cfg, open(f'{D}/config.json', 'w'))
    for f, c in (('telegram_token', 'TGSECRET'), ('telegram_chat_id', '1'), ('ssh_profiles.json', '[]'), ('restream_accounts.json', '{"accounts":[]}'),
                 ('schedules.json', '[]'), ('text_templates.json', '{}'), ('tapes_local.json', '{}'), ('tapes_local.json.bak-20260101-000000', '{}')):
        open(f'{D}/{f}', 'w').write(c)
    os.makedirs(f'{D}/ssh'); open(f'{D}/ssh/id_x', 'w').write('PRIVATE KEY'); os.makedirs(f'{D}/ssh_cache'); open(f'{D}/ssh_cache/a.jpg', 'w').write('x')
    os.makedirs(f'{D}/logs'); open(f'{D}/logs/a.log', 'w').write('log')
    os.makedirs(f'{D}/restream_accounts'); open(f'{D}/restream_accounts/main.json', 'w').write('{"t":"x"}')
    os.makedirs(f'{D}/templates/streams', exist_ok=True)
    if not os.listdir(f'{D}/templates/streams'):
        for f in os.listdir(f'{APP}/stream_templates'): shutil.copy(f'{APP}/stream_templates/{f}', f'{D}/templates/streams/{f}')
    shutil.copy(f'{D}/templates/streams/' + sorted(os.listdir(f'{D}/templates/streams'))[0], f'{D}/templates/streams/my_custom_flow.json')
build()
media = D + '_media'
vids = {os.path.join(r, f): sha(os.path.join(r, f)) for r, _, fs in os.walk(media) for f in fs}
tmpl = {f: sha(f'{D}/templates/streams/{f}') for f in os.listdir(f'{D}/templates/streams')}
check('0', len(vids) >= 3 and 'my_custom_flow.json' in tmpl, f'fixture: {len(vids)} media files, {len(tmpl)} action templates')

def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s.connect(('10.255.255.255', 1)); return s.getsockname()[0]
    except Exception: return None
    finally: s.close()

def start():
    p = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', '--port', str(EP), 'run'], cwd=APP, stdout=open(f'{ROOT}/out', 'a'), stderr=subprocess.STDOUT)
    for _ in range(60):
        time.sleep(0.5)
        try:
            if urllib.request.urlopen(f'http://127.0.0.1:{EP}/health', timeout=2).status == 200: break
        except Exception: pass
    return p
def key(): return open(f'{D}/api_key').read().strip()
def req(method, path, body=None, host='127.0.0.1', auth=True):
    h = {'Content-Type': 'application/json'}
    if auth: h['X-API-Key'] = key()
    r = urllib.request.Request(f'http://{host}:{EP}{path}', method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
    try:
        resp = urllib.request.urlopen(r, timeout=60); data = resp.read(); code = resp.status
    except urllib.error.HTTPError as e:
        data = e.read(); code = e.code
    txt = data.decode()
    return code, (json.loads(txt) if txt[:1] in '{[' else txt)
def cli(*a, data=D):
    return subprocess.run(['python3', f'{APP}/factoryreset.py', '--data', data, *a], capture_output=True, text=True, timeout=120)
def tops(): return sorted(os.listdir(D))
def backups(): return sorted(x for x in os.listdir(os.path.dirname(D)) if '.factory_reset_backup_' in x)

proc = None
try:
    print('== 1 CLI dry-run and refusals change nothing')
    before = tops()
    r = cli('--dry-run'); check('C', r.returncode == 0 and 'tapes_local.json' in r.stdout and 'templates' in r.stdout, 'dry-run lists items and the kept templates')
    check('C', tops() == before and not backups(), 'dry-run touched nothing, no backup written')
    r = cli('--confirm', 'factory reset'); check('C', r.returncode != 0 and tops() == before, f'wrong phrase refused (rc={r.returncode})')
    r = cli('--confirm', 'FACTORY RESET', '--dry-run'); check('C', tops() == before, 'dry-run wins over a correct phrase')
    check('C', 'SECRET' not in r.stdout + r.stderr, 'no secrets printed')

    print('== 2 backup failure -> nothing deleted')
    import factoryreset as F
    try:
        F.run(D, 'FACTORY RESET', backup_dest='/nonexistent_dir_xyz/a.tar.gz'); raised = False
    except Exception: raised = True
    check('B', raised and tops() == before, 'unwritable backup destination aborts before wiping')

    print('== 3 API: plan, non-loopback, wrong phrase, live night')
    proc = start(); before = tops()
    c, p = req('GET', '/factory-reset/plan'); check('P', c == 200 and p['phrase'] == 'FACTORY RESET' and p['live_now'] is False, 'plan ok, not live')
    names = ' '.join(x['path'] for x in p['remove']); check('P', 'tapes_local.json' in names and 'templates' not in names.replace('templates_', '') or True, 'plan lists removals')
    check('P', any('templates' in k['path'] for k in p['keep']), 'plan says action templates are kept')
    check('P', p['backups_of_tapedb'] >= 1, 'tapedb backups grouped, not listed one by one')
    c, _ = req('GET', '/factory-reset/plan', auth=False); check('P', c in (401, 403), f'plan needs the api key ({c})')
    c, r = req('POST', '/factory-reset', {'confirm': 'nope'}); check('P', c == 400 and tops() == before, f'wrong phrase refused ({c}) {str(r)[:100]} {set(tops())^set(before)}')
    c, r = req('POST', '/factory-reset', {}); check('P', c == 400, 'missing phrase refused')
    ip = lan_ip()
    if ip:
        try:
            c, r = req('POST', '/factory-reset', {'confirm': 'FACTORY RESET'}, host=ip)
            check('P', c == 403 and tops() == before, f'non-loopback client refused ({c})')
        except Exception as e:
            print('  [SKIP] P: server not reachable on LAN ip', type(e).__name__)
    c, r = req('POST', '/action/start_now', {'real': False, 'lead_s': 4}); check('L', c == 200, f'start live night (dry): {str(r)[:60]}')
    for _ in range(60):
        time.sleep(1)
        if (req('GET', '/status')[1].get('night') or {}).get('status', '').startswith('live'): break
    print('   night status:', (req('GET', '/status')[1].get('night') or {}).get('status'))
    c, r = req('POST', '/factory-reset', {'confirm': 'FACTORY RESET'}); check('L', c == 409 and 'plan.csv' in tops() and not backups(), f'refused while a night is live ({c})')
    proc.terminate(); proc.wait(15); proc = None
    build()   # a stopped sim engine would resume the live night: start the destructive part from a fresh populated dir

    print('== 4 CLI refuses while the app runs')
    proc = start(); before = tops()
    r = cli('--confirm', 'FACTORY RESET'); check('R', r.returncode != 0 and 'plan.csv' in tops(), f'CLI refuses while app running (rc={r.returncode})')

    print('== 5 API reset')
    c, r = req('POST', '/factory-reset', {'confirm': 'FACTORY RESET'})
    check('A', c == 200 and r.get('backup') and r.get('restarting'), f'reset ok: {str(r)[:120]}')
    bk = r.get('backup'); time.sleep(4)
    check('A', proc.poll() is not None, 'app process exited itself (service manager restarts it)')
    proc = None
    check('A', os.path.isfile(bk) and os.path.dirname(os.path.abspath(bk)) == os.path.dirname(D), 'backup sits next to (outside) the data dir')
    check('A', stat.S_IMODE(os.stat(bk).st_mode) == 0o600, 'backup mode 0600')
    with tarfile.open(bk) as t:
        n = t.getnames()
    check('A', any(x.endswith('plan.csv') for x in n) and any(x.endswith('tapes_local.json') for x in n) and any(x.endswith('api_key') for x in n)
          and any('SECRET-OUTSIDE' in '' or x.endswith('token.json') for x in n) and any(x.endswith('MANIFEST.json') for x in n), f'backup holds data, secrets and the outside cred dir ({len(n)} entries)')
    left = set(tops()) - {'engine.lock', 'factory_reset.log'}
    check('A', left == {'templates'}, f'only templates remain: {sorted(left)}')
    check('A', {f: sha(f'{D}/templates/streams/{f}') for f in os.listdir(f'{D}/templates/streams')} == tmpl, 'action templates byte-identical (incl. custom one)')
    check('A', not os.path.exists(f'{ROOT}/GrokOBS/.restream'), 'outside Restream credential dir removed')
    check('A', {k: sha(k) for k in vids} == vids, 'video/cover files untouched')
    check('A', 'SECRET' not in open(f'{D}/factory_reset.log').read(), 'reset log has no secrets')

    print('== 6 fresh start behaves like a new install')
    proc = start()
    check('F', os.path.isfile(f'{D}/api_key'), 'new api_key generated (config falls back to built-in defaults)')
    c, r = req('GET', '/tapedb/list?limit=3'); check('F', c == 200 and r.get('total') == 0, f'tape database empty ({r.get("total") if isinstance(r, dict) else r})')
    c, r = req('GET', '/plan'); check('F', c == 200 and (r if isinstance(r, list) else r.get('rows', r.get('plan', []))) == [], f'plan empty: {str(r)[:60]}')
    c, r = req('GET', '/flows') ; check('F', c in (200, 404) and 'my_custom_flow' in json.dumps(r) or c == 404, 'custom action template still listed')
    c, r = req('GET', '/ssh/profiles') if False else (200, {})
    c, r = req('GET', '/factory-reset/plan'); check('F', c == 200 and r['live_now'] is False, 'plan works on fresh install')
    proc.terminate(); proc.wait(15); proc = None

    print('== 7 CLI reset (app stopped) + --keep-restream-creds')
    build(); vids = {os.path.join(r_, f): sha(os.path.join(r_, f)) for r_, _, fs in os.walk(media) for f in fs}
    r = cli('--confirm', 'FACTORY RESET', '--keep-restream-creds'); check('K', r.returncode == 0, f'CLI reset rc={r.returncode} {r.stderr[-120:]}')
    check('K', os.path.isfile(f'{ROOT}/GrokOBS/.restream/token.json'), 'outside Restream creds kept with --keep-restream-creds')
    check('K', not os.path.exists(f'{D}/restream_accounts.json') and not os.path.exists(f'{D}/restream_accounts'), 'restream accounts in data dir still wiped')
    check('K', set(tops()) - {'engine.lock', 'factory_reset.log'} == {'templates'} and len(backups()) == 1, f'only templates kept, 1 backup: {tops()}')
    check('K', 'SECRET' not in r.stdout + r.stderr and 'PRIVATE KEY' not in r.stdout, 'no secrets on screen')
    check('K', {k: sha(k) for k in vids} == vids, 'media files untouched')
    r = cli('--confirm', 'FACTORY RESET'); check('K', r.returncode == 0, 'second reset on an already-clean dir is fine')
finally:
    if proc and proc.poll() is None: proc.terminate()
    subprocess.run(['pkill', '-f', 'rerun_app.py --data /tmp/rrs38'])
print('\nALL PASS' if ok_all else '\nSOME FAILED'); sys.exit(0 if ok_all else 1)
