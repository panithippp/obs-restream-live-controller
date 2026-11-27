"""v3.5 tests against a FAKE Restream (OAuth + REST + websocket) and the engine in --sim mode:
accounts registry/migration, secrets never returned, OAuth authorization-code flow, per-account refresh, switching,
mapping from API dropdown data, config.json protection, live status panel, rate limiting."""
import sys, os, json, time, subprocess, hashlib, shutil, urllib.request, urllib.error, stat, threading
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
sys.path.insert(0, HERE); sys.path.insert(0, APP)
import fake_restream
FP, EP = 18950, 18951
BASE = f'http://127.0.0.1:{FP}'
ENV = dict(os.environ, RESTREAM_API_BASE=BASE + '/v2/user', RESTREAM_OAUTH_TOKEN_URL=BASE + '/oauth/token',
           RESTREAM_OAUTH_LOGIN_URL=BASE + '/login', RESTREAM_WS_URL=f'ws://127.0.0.1:{FP}/ws')
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}", flush=True)
def sha(p): return hashlib.sha256(open(p, 'rb').read()).hexdigest()
def mode(p): return stat.S_IMODE(os.stat(p).st_mode)
fake_restream.start(FP)
def admin(**k):
    r = urllib.request.Request(BASE + '/_admin', data=json.dumps(k).encode(), method='POST')
    return json.load(urllib.request.urlopen(r))

D = '/tmp/rrs35'
subprocess.run(['python3', f'{HERE}/setup_sim.py', D, '3000'], check=True, capture_output=True)
LEG = D + '_legacy'; shutil.rmtree(LEG, ignore_errors=True); os.makedirs(LEG, mode=0o700)

def oauth_tokens(client):                      # what the old setup has: a Restream user + tokens in a dir
    import urllib.parse, base64
    cid = client; sec = fake_restream.CLIENTS[cid][0]
    code = None
    r = urllib.request.build_opener(type('NoR', (urllib.request.HTTPRedirectHandler,), {'redirect_request': lambda *a, **k: None}))
    try:
        r.open(f'{BASE}/login?response_type=code&client_id={cid}&redirect_uri=http://x/cb&state=s')
    except urllib.error.HTTPError as e:
        code = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(e.headers['Location']).query))['code']
    req = urllib.request.Request(BASE + '/oauth/token', data=urllib.parse.urlencode({'grant_type': 'authorization_code', 'redirect_uri': 'http://x/cb', 'code': code}).encode(),
                                 headers={'Authorization': 'Basic ' + base64.b64encode(f'{cid}:{sec}'.encode()).decode()})
    t = json.load(urllib.request.urlopen(req)); t['_saved_at'] = int(time.time()); t['_saved_by'] = 'legacy-test'
    return t
t = oauth_tokens('client-id-BBBB2222')
open(f'{LEG}/tokens.json', 'w').write(json.dumps(t)); os.chmod(f'{LEG}/tokens.json', 0o600)
open(f'{LEG}/client_id', 'w').write('client-id-BBBB2222\n'); open(f'{LEG}/client_secret', 'w').write(fake_restream.CLIENTS['client-id-BBBB2222'][0] + '\n')
os.chmod(f'{LEG}/client_id', 0o600); os.chmod(f'{LEG}/client_secret', 0o600)
cfg = json.load(open(f'{D}/config.json'))
cfg['api']['port'] = EP
cfg['restream'] = dict(cfg['restream'], cred_dir=LEG, show_id='show-u2-0000bbbb-0000', channels={'yt_main': 2001, 'yt_second': 2003, 'fb': 2002})
json.dump(cfg, open(f'{D}/config.json', 'w'))
cfg_hash0 = sha(f'{D}/config.json'); leg_hash0 = {n: sha(f'{LEG}/{n}') for n in os.listdir(LEG)}
SECRETS = [fake_restream.CLIENTS[c][0] for c in fake_restream.CLIENTS] + [t['access_token'], t['refresh_token']]

proc = None
def start_engine():
    global proc
    proc = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, env=ENV,
                            stdout=open(f'{D}.out', 'a'), stderr=subprocess.STDOUT)
    for _ in range(40):
        time.sleep(0.5)
        try:
            if urllib.request.urlopen(f'http://127.0.0.1:{EP}/health', timeout=2).status == 200: break
        except Exception: pass
    return open(f'{D}/api_key').read().strip()
def stop_engine():
    proc.terminate(); proc.wait(10)
key = start_engine()
class NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
def req(method, path, body=None, raw=False):
    r = urllib.request.Request(f'http://127.0.0.1:{EP}{path}', method=method, headers={'X-API-Key': key, 'Content-Type': 'application/json'},
                               data=json.dumps(body).encode() if body is not None else None)
    try:
        resp = urllib.request.urlopen(r, timeout=30); txt = resp.read().decode(); code = resp.status
    except urllib.error.HTTPError as e:
        txt = e.read().decode(); code = e.code
    return (code, txt if raw else (json.loads(txt) if txt[:1] in '{[' else txt))

print('== 1 migration / registry')
c, st = req('GET', '/restream/settings')
check('M', c == 200 and st['active'] == 'current' and [a['id'] for a in st['accounts']] == ['current'], 'original account listed as active "current"')
check('M', os.path.exists(f'{D}/restream_accounts.json') and mode(f'{D}/restream_accounts.json') == 0o600, 'registry created 0600')
bk = [x for x in os.listdir(D) if x.startswith('restream_backup_v35_')]
check('M', len(bk) == 1 and mode(f'{D}/{bk[0]}') == 0o700 and set(os.listdir(f'{D}/{bk[0]}')) >= {'tokens.json', 'client_id', 'client_secret'}, f'non-destructive backup of the original credential files: {bk}')
check('M', {n: sha(f'{LEG}/{n}') for n in os.listdir(LEG)} == leg_hash0 and sha(f'{D}/config.json') == cfg_hash0, 'original credential files and config.json byte-identical')
cur = st['accounts'][0]
check('M', cur['connected'] and cur['show_id'] == 'show-u2-0000bbbb-0000' and cur['channels'] == {'yt_main': 2001, 'yt_second': 2003, 'fb': 2002}, 'current account shows show/channels from config.json')
check('M', cur['client_id_masked'].startswith('clie') and 'BBBB2222' not in json.dumps(st) and cur['client_secret_set'], f"client id masked ({cur['client_id_masked']}), fp {cur['client_id_fp']}")

print('== 2 live status panel (original account)')
admin(op='reset_counts')
c, p = req('GET', '/restream/status')
check('P', c == 200 and p['ok'] and sorted(r['id'] for r in p['channels']) == [2001, 2002, 2003], f"panel lists the account's channels: {[ (r['id'], r['role'], r['state']) for r in p['channels']]}")
check('P', p['account']['username'] == 'bob_live', 'original account username read once from /profile')
r2002 = next(r for r in p['channels'] if r['id'] == 2002)
check('P', r2002['enabled'] is False and r2002['state'] == 'off', 'channel disabled -> off')
time.sleep(2.5)
c, p = req('GET', '/restream/status')
r2001 = next(r for r in p['channels'] if r['id'] == 2001)
check('P', p['sources']['ws'] == 'connected' and r2001['state'] == 'waiting' and p['ingest']['state'] == 'none' and p['ingest']['bitrate_kbps'] is None, f"idle: ws connected, ingest none, unavailable fields None ({r2001['state']})")
admin(op='live', user='u2', on=True); time.sleep(3.5)
c, p = req('GET', '/restream/status'); r2001 = next(r for r in p['channels'] if r['id'] == 2001)
ig = p['ingest']
check('P', ig['state'] == 'receiving' and ig['bitrate_kbps'] == 2512.0 and ig['fps'] == 29.97 and ig['resolution'] == '1280x720' and ig['uptime_s'] >= 120, f'ingest: {ig["bitrate_kbps"]} kbps {ig["fps"]} fps {ig["resolution"]} up {ig["uptime_s"]}s')
check('P', r2001['state'] == 'streaming' and r2001['out_bitrate_kbps'] == 2400.0 and r2001['viewers'] == 7 and r2001['watch_url'] == 'https://watch.example/2001', f"yt channel: {r2001['state_th']}, {r2001['out_bitrate_kbps']} kbps, viewers {r2001['viewers']}, watch link")
check('P', p['event'] and p['event']['uptime_s'] >= 120 and p['event']['is_mapped_show'], f"event: {p['event']['title']} uptime {p['event']['uptime_s']}s")
admin(op='enable', user='u2', channel=2002, on=True); time.sleep(5.5)
c, p = req('GET', '/restream/status'); r2002 = next(r for r in p['channels'] if r['id'] == 2002)
check('P', r2002['enabled'] is True and r2002['viewers'] is None and r2002['state'] in ('connecting', 'streaming'), f"fb channel: viewers None (not provided) state {r2002['state']}")
admin(op='reset_counts')
for _ in range(12): req('GET', '/restream/status'); time.sleep(0.2)
n = admin(op='counts')
check('P', n.get('/v2/user/channel/all', 0) <= 2 and n.get('/v2/user/events/in-progress', 0) <= 2, f"rate-limit friendly: 12 panel polls in ~3 s -> {n.get('/v2/user/channel/all', 0)} channel/all + {n.get('/v2/user/events/in-progress', 0)} in-progress calls")
admin(op='live', user='u2', on=False); admin(op='enable', user='u2', channel=2002, on=False); time.sleep(2.5)
c, p = req('GET', '/restream/status'); r2001 = next(r for r in p['channels'] if r['id'] == 2001)
check('P', p['ingest']['state'] == 'none' and r2001['state'] == 'waiting' and r2001['out_status'] is None and r2001['out_bitrate_kbps'] is None and r2001['viewers'] is None, 'deleteIncoming/deleteOutgoing clear ingest + channel stream data')

print('== 3 add account + OAuth authorization-code flow')
c, r = req('POST', '/restream/accounts', {'label': 'อลิซ', 'client_id': 'client-id-AAAA1111', 'client_secret': fake_restream.CLIENTS['client-id-AAAA1111'][0]})
check('A', c == 200 and r['id'].startswith('acc-') and not r['connected'] and 'secret-AAAA' not in json.dumps(r), f"added {r.get('id')} (secret not echoed, masked id {r.get('client_id_masked')})")
aid = r['id']; ad = f'{D}/restream_accounts/{aid}'
check('A', mode(ad) == 0o700 and mode(ad + '/client_secret') == 0o600 and mode(ad + '/client_id') == 0o600, 'account dir 0700, credential files 0600')
c, e = req('POST', '/restream/accounts', {'label': 'x', 'client_id': 'a', 'client_secret': ''})
check('A', c == 400 and e.get('error_th'), 'invalid credentials refused (Thai message)')
c, cu = req('POST', '/restream/accounts/connect', {'id': aid})
check('A', c == 200 and cu['url'].startswith(BASE + '/login?') and 'state=' in cu['url'] and cu['redirect_uri'] == f'http://127.0.0.1:{EP}/oauth/restream/callback' and 'secret' not in cu['url'], f"authorize URL built, redirect_uri {cu['redirect_uri']}")
html = urllib.request.urlopen(cu['url'], timeout=20).read().decode()      # follows Restream's 302 back to the app (public callback)
check('A', 'สำเร็จ' in html and 'secret' not in html.lower().replace('client secret', '') , 'callback page: connected (Thai)')
c, st = req('GET', '/restream/settings'); acc = next(a for a in st['accounts'] if a['id'] == aid)
check('A', acc['connected'] and acc['username'] == 'alice_stream' and acc['token']['access_fp'] and mode(ad + '/tokens.json') == 0o600, f"connected as {acc['username']}, tokens.json 0600, fp {acc['token']['access_fp']}")
html2 = urllib.request.urlopen(cu['url'].replace(cu['url'].split('state=')[1], 'forged'), timeout=20).read().decode() if False else None
bad = urllib.request.urlopen(f'http://127.0.0.1:{EP}/oauth/restream/callback?code=abc&state=forged').read().decode()
check('A', 'หมดอายุหรือไม่ถูกต้อง' in bad, 'forged state refused')
old = json.load(open(ad + '/tokens.json'))['access_token']
c, cu2 = req('POST', '/restream/accounts/connect', {'id': aid}); state = cu2['url'].split('state=')[1]
urllib.request.urlopen(cu2['url'], timeout=20)
replay = urllib.request.urlopen(f'http://127.0.0.1:{EP}/oauth/restream/callback?code=zzz&state={state}').read().decode()
check('A', 'หมดอายุหรือไม่ถูกต้อง' in replay, 'state is one-time (replay refused)')
SECRETS += [json.load(open(ad + '/tokens.json'))[k] for k in ('access_token', 'refresh_token')]

print('== 4 dropdown data + mapping + activation guard')
c, o = req('GET', f'/restream/options?id={aid}')
check('O', c == 200 and [x['id'] for x in o['channels']] == [1001, 1002, 1003, 1004] and o['channels'][2]['platform'] == 'Facebook' and o['channels'][0]['platform'] == 'Youtube', f"channels from API: {[(x['id'], x['platform']) for x in o['channels']]}")
check('O', {s['show_id'] for s in o['shows']} == {'show-u1-0000aaaa-0000', 'show-other-0000zzzz'} and not o['errors'], f"shows from events API: {[s['title'] for s in o['shows']]}")
c, e = req('POST', '/restream/accounts/activate', {'id': aid})
check('S', c == 409 and 'จับคู่' in e['error_th'], f"activate before mapping refused: {e['error_th'][:50]}")
c, e = req('POST', '/restream/accounts/mapping', {'id': aid, 'show_id': 'show-u1-0000aaaa-0000', 'channels': {'yt_main': 1001, 'yt_second': 1001}})
check('S', c == 400 and 'ซ้ำ' in e['error_th'], 'same channel for two roles refused')
c, e = req('POST', '/restream/accounts/mapping', {'id': 'current', 'show_id': 'show-u1-0000aaaa-0000', 'channels': {'fb': 1}})
check('S', c == 409, 'original account mapping is read-only (config.json untouched)')
c, m = req('POST', '/restream/accounts/mapping', {'id': aid, 'show_id': 'show-u1-0000aaaa-0000', 'channels': {'yt_main': 1001, 'yt_second': 1002, 'fb': 1003}})
check('S', c == 200 and m['mapping_ok'] and m['channels'] == {'yt_main': 1001, 'yt_second': 1002, 'fb': 1003}, f"mapping saved, show title {m['show_title']!r}")

print('== 5 switch account / config.json protection / per-account refresh')
c, a = req('POST', '/restream/accounts/activate', {'id': aid})
check('S', c == 409 and 'arm' in a['error_th'], 'armed night: switching needs an explicit confirm (refused without it)')
c, a = req('POST', '/restream/accounts/activate', {'id': aid, 'confirm': 'SWITCH'})
check('S', c == 200 and a['active'] == aid, 'switched to the new account')
c, cf = req('GET', '/config'); c2, stt = req('GET', '/status')
check('S', cf['restream']['channels'] == {'yt_main': 1001, 'yt_second': 1002, 'fb': 1003} and cf['restream']['show_id'] == 'show-u1-0000aaaa-0000' and stt['restream_account']['active'] == aid, 'engine config overlay = new account (in memory)')
c, r = req('POST', '/config', {'timing': {'tick_s': 2}, 'restream': {'auto_text': True, 'channels': {'x': 1}, 'show_id': 'hack'}})
d = json.load(open(f'{D}/config.json'))
check('S', d['restream']['channels'] == {'yt_main': 2001, 'yt_second': 2003, 'fb': 2002} and d['restream']['show_id'] == 'show-u2-0000bbbb-0000' and d['restream']['cred_dir'] == LEG, 'POST /config while another account is active never writes its show/channels/cred_dir into config.json')
c, p = req('GET', '/restream/status')
check('P', [r['id'] for r in p['channels']] == [1001, 1002, 1003, 1004] and p['channels'][0]['role'] == 'yt_main' and p['account']['username'] == 'alice_stream', 'panel now shows the new account (roles mapped)')
admin(op='expire', user='u1'); time.sleep(0.2)
req('GET', '/restream/status'); time.sleep(4.5)
c, p = req('GET', '/restream/status')
check('R', c == 200 and p['ok'], '401 on the active added account -> auto refresh -> panel recovers')
time.sleep(21)
fp0 = acc['token']['access_fp']
c, rr = req('POST', '/restream/accounts/refresh', {'id': aid})
check('R', c == 200 and rr['token']['access_fp'] != fp0 and mode(ad + '/tokens.json') == 0o600 and os.path.exists(ad + '/tokens.json.prev'), f"per-account refresh: fp {fp0} -> {rr['token']['access_fp']} (prev kept)")
check('R', {n: sha(f'{LEG}/{n}') for n in os.listdir(LEG)} == leg_hash0, 'original account token files untouched by the other account refresh')
c, e = req('POST', '/restream/accounts/disconnect', {'id': aid}); check('S', c == 409, 'active account cannot be disconnected')
c, e = req('POST', '/restream/accounts/disconnect', {'id': 'current'}); check('S', c == 409, 'original account cannot be disconnected')
c, e = req('DELETE', f'/restream/accounts?id={aid}'); check('S', c == 409, 'active account cannot be removed')

print('== 6 restart keeps active account; switch back')
stop_engine(); key = start_engine()
c, cf = req('GET', '/config'); c2, st = req('GET', '/restream/settings')
check('S', st['active'] == aid and cf['restream']['channels'] == {'yt_main': 1001, 'yt_second': 1002, 'fb': 1003}, 'after restart the active account and its mapping are restored')
c, a = req('POST', '/restream/accounts/activate', {'id': 'current', 'confirm': 'SWITCH'})
c, cf = req('GET', '/config')
check('S', c == 200 and cf['restream']['channels'] == {'yt_main': 2001, 'yt_second': 2003, 'fb': 2002} and cf['restream']['cred_dir'] == LEG, 'switched back: original account/mapping restored')
calls = [json.loads(l) for l in open(f'{D}/sim_calls.jsonl')] if os.path.exists(f'{D}/sim_calls.jsonl') else []
check('S', sum(1 for x in calls if x.get('name') == 'UseAccount' or x.get('t') == 'UseAccount' or 'UseAccount' in json.dumps(x)) >= 2, 'engine Restream client was re-pointed on every switch')

print('== 7 errors: rate limit / disconnect / remove')
admin(op='rate_limit', on=True); time.sleep(5)
c, p = req('GET', '/restream/status')
check('E', c == 200 and not p['ok'] is None and p['sources']['rest'] == 'error' and '429' in json.dumps(p['sources']['rest_errors']), f"429 handled: {p['sources']['rest_errors']}")
admin(op='rate_limit', on=False)
c, r = req('POST', '/restream/accounts/disconnect', {'id': aid})
check('E', c == 200 and not os.path.exists(ad + '/tokens.json') and os.path.exists(ad + '/client_secret'), 'disconnect removes tokens, keeps app credentials (can reconnect)')
c, r = req('DELETE', f'/restream/accounts?id={aid}')
check('E', c == 200 and not os.path.exists(ad), 'remove deletes the account dir')

print('== 8 unit: no switch / mapping change while live')
import rsaccounts, common
common.set_data_dir(D + '_unit')
class Eng:
    night = {'status': 'live', 'armed': True, 'steps': {'startstream': {'done': True}}}
    lock = threading.RLock(); rs = None
    def started(self, n=None): return True
A = rsaccounts.Accounts(json.load(open(f'{D}/config.json')))
A.engine = Eng()
A.reg['accounts']['acc-zz'] = {'label': 'z', 'kind': 'oauth', 'show_id': 'show-zzzzzzzz', 'channels': {'fb': 1}}
os.makedirs(A.root / 'acc-zz', exist_ok=True); open(A.root / 'acc-zz' / 'tokens.json', 'w').write('{}')
try:
    A.activate('acc-zz'); check('U', False, 'switch during live must be refused')
except rsaccounts.AccountError as e:
    check('U', e.code == 409 and 'กำลังไลฟ์' in e.th, f'switch refused while live: {e.th[:40]}')
Eng.night = {'status': 'armed', 'armed': True, 'steps': {}}
Eng.started = lambda self, n=None: False
try:
    A.activate('acc-zz'); check('U', False, 'armed needs confirm')
except rsaccounts.AccountError as e:
    check('U', e.code == 409 and 'arm' in e.th, 'armed night: switch needs explicit confirm')

print('== 9 secrets never leak')
blob = open(f'{D}.out').read() + open(f'{D}/engine.log').read() if os.path.exists(f'{D}/engine.log') else open(f'{D}.out').read()
for p_ in ('/restream/settings', '/config', '/status', '/token'):
    blob += json.dumps(req('GET', p_)[1])
check('X', not any(s in blob for s in SECRETS), f'none of {len(SECRETS)} secret/token values appear in logs or API output')
stop_engine()
print('ALL PASS' if ok_all else 'SOME FAILED')
sys.exit(0 if ok_all else 1)
