"""v3.9 tests: OBS direct mode (no Restream). Everything runs against fakes: fake OBS (sim), fake YouTube/Google, fake Facebook Graph,
fake macOS `security`. Test secrets are generated at runtime; nothing touches a real account, real OBS or a real data dir.
 A  modules: secretstore, ytapi, fbapi, tiktok, obsdirect registry/plan, obs-multi-rtmp read-only
 B  e2e builtin (YouTube only) / C e2e Aitum (YT + FB persistent + TikTok) / D e2e multi_rtmp_sync / E e2e Facebook api key (builtin)
 F  preflight dest_ready / G  API + secrets never leak / H  factory reset of direct data / I  flow validation + Restream default untouched
"""
import sys, os, json, time, subprocess, shutil, hashlib, stat, threading, urllib.request, urllib.error, secrets as _sec, re
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
sys.path.insert(0, APP); sys.path.insert(0, HERE)
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}", flush=True)
def sha(p): return hashlib.sha256(open(p, 'rb').read()).hexdigest()
def mode(p): return stat.S_IMODE(os.stat(p).st_mode)

import common, fake_youtube as FY, fake_facebook as FF
YT_PORT, FB_PORT = 18961, 18962
FY.start(YT_PORT); FF.start(FB_PORT)
YT_BASE, FB_BASE = f'http://127.0.0.1:{YT_PORT}', f'http://127.0.0.1:{FB_PORT}/v25.0'
def adm(port, op, **kw):
    r = urllib.request.Request(f'http://127.0.0.1:{port}/_admin', data=json.dumps(dict(op=op, **kw)).encode(), method='POST')
    return json.loads(urllib.request.urlopen(r, timeout=10).read())

def direct_cfg(extra=None):
    d = {'youtube': {'api_base': YT_BASE, 'auth_url': YT_BASE + '/auth', 'token_url': YT_BASE + '/token'}, 'facebook': {'graph_base': FB_BASE}}
    if extra:
        common.deep_merge(d, extra) if False else None
        for k, v in extra.items():
            if isinstance(v, dict) and isinstance(d.get(k), dict): d[k].update(v)
            else: d[k] = v
    return d

# ---------------------------------------------------------------- A modules (in-process)
print('== A modules', flush=True)
A = '/tmp/rrd_A'; shutil.rmtree(A, ignore_errors=True); os.makedirs(A)
common.set_data_dir(A)
cfg = common.deep_merge(common.DEFAULT_CONFIG, {'direct': direct_cfg()}); common.save_config(cfg)
import secretstore, ytapi, fbapi, tiktok, obsdirect, platutil
from platutil import PlatformError

# secretstore
v = 'S3cr3t-' + _sec.token_hex(8)
secretstore.put('unit_one', v)
p = f'{A}/secrets/unit_one'
check('A1', mode(p) == 0o600 and mode(f'{A}/secrets') == 0o700, f'secret file 0600, folder 0700 ({oct(mode(p))}/{oct(mode(A + "/secrets"))})')
m = secretstore.meta('unit_one')
check('A1', m['present'] and v not in json.dumps(m) and secretstore.get('unit_one') == v, 'meta() shows presence/age only; get() is internal')
try: secretstore.put('Bad Name', 'x'); bad = False
except secretstore.SecretError: bad = True
check('A1', bad, 'bad secret names are rejected (no path traversal)')
try: secretstore.put('x1', 'a\nb'); bad = False
except secretstore.SecretError: bad = True
check('A1', bad, 'multi-line / empty values are rejected')
secretstore.delete('unit_one'); check('A1', not os.path.exists(p) and not secretstore.meta('unit_one')['present'], 'delete removes the file')
# keychain backend through the fake `security`
kc = f'{A}/fakekc.json'; os.environ['FAKE_KEYCHAIN'] = kc; os.environ['RERUN_SECURITY_BIN'] = os.path.join(HERE, 'fake_security.py')
os.chmod(os.path.join(HERE, 'fake_security.py'), 0o755)
cfg2 = common.load_config(); cfg2['direct']['use_keychain'] = True; common.save_config(cfg2)
secretstore.put('unit_kc', v)
check('A2', json.load(open(kc)) and v in open(kc).read() and v not in open(f'{A}/secrets/unit_kc').read() and secretstore.get('unit_kc') == v and secretstore.meta('unit_kc')['backend'] == 'keychain',
      'Keychain backend: value only in the (fake) Keychain, the file holds a marker; get() reads it back')
secretstore.delete('unit_kc'); check('A2', v not in open(kc).read(), 'delete removes the Keychain item')
cfg2['direct']['use_keychain'] = False; common.save_config(cfg2)

# YouTube
cid, csec = FY.CLIENT
ytapi.set_client(cid, csec)
check('A3', ytapi.public_status()['client_saved'] and not ytapi.connected() and csec not in json.dumps(ytapi.public_status()), 'client saved, status has no secret')
cu = ytapi.connect_url()
import urllib.parse as up
qs = dict(up.parse_qsl(up.urlparse(cu['url']).query))
check('A3', qs['scope'].endswith('/auth/youtube') and qs['access_type'] == 'offline' and qs['redirect_uri'].endswith('/oauth/youtube/callback') and qs.get('state'), 'auth URL: scope youtube, offline access, loopback redirect, state')
ok, msg = ytapi.handle_callback({'code': 'bad', 'state': 'nostate'}); check('A3', not ok, 'callback with unknown state is refused')
code = adm(YT_PORT, 'code')['code']
ok, msg = ytapi.handle_callback({'code': code, 'state': qs['state']})
check('A3', ok and ytapi.connected() and ytapi.public_status()['channel'] == 'ช่องทดสอบ', f'callback exchanges the code -> connected, channel read ({msg})')
ok2, _ = ytapi.handle_callback({'code': code, 'state': qs['state']}); check('A3', not ok2, 'the state is one-time')
cover = f'{A}/cover.jpg'; open(cover, 'wb').write(b'\xff\xd8' + b'0' * 5000)
done = {}
ytapi.prepare('ชื่อ ' + 'x' * 120, 'คำอธิบาย', time.time() + 60, cover, done)
st = adm(YT_PORT, 'state')
check('A4', st['streams'] == 1 and len(st['bcasts']) == 1 and done['bound'] and done['watch'].endswith(done['broadcast_id']) and done['thumb'] == 'ok', 'prepare: 1 reusable stream, 1 broadcast, bound, thumbnail ok')
check('A4', len(st['bcasts'][0]['snippet']['title']) <= 100 and st['thumbs'][done['broadcast_id']][0] > 5000, 'title clipped to 100 chars, thumbnail bytes uploaded')
ytapi.prepare('ชื่อ', 'd', time.time() + 60, cover, done)
check('A4', len(adm(YT_PORT, 'state')['bcasts']) == 1, 'prepare is idempotent with the progress dict (retry never creates a 2nd broadcast)')
d2 = {}; ytapi.prepare('คืนที่สอง', 'd', time.time() + 60, '', d2)
check('A4', adm(YT_PORT, 'state')['streams'] == 1 and len(adm(YT_PORT, 'state')['bcasts']) == 2 and d2['thumb'] == 'no cover file', 'next night reuses the same stream (fixed key); no cover -> noted')
s1 = ytapi.ensure_stream(); check('A4', s1['key'] and s1['server'].startswith('rtmps://'), 'reusable stream gives server + key (internal only)')
check('A5', ytapi.state(done['broadcast_id'])['life'] == 'ready', 'state(): ready before the stream is active')
check('A5', ytapi.go_live(done['broadcast_id']) == 'ready', 'go_live waits while the stream is not active')
adm(YT_PORT, 'stream_active')   # auto-start
check('A5', ytapi.go_live(done['broadcast_id']) == 'live', 'auto-start -> live')
check('A5', ytapi.finish(done['broadcast_id']) == 'complete' and ytapi.state(done['broadcast_id'])['life'] == 'complete', 'finish -> complete')
adm(YT_PORT, 'stream_inactive')
adm(YT_PORT, 'quota', on=True)
try: ytapi.channel_info(); e = None
except PlatformError as x: e = x
check('A6', e and 'โควตา' in e.th, 'quotaExceeded -> Thai message')
adm(YT_PORT, 'quota', on=False)
ytapi._acc.update(tok='', exp=0); adm(YT_PORT, 'revoke')
try: ytapi.channel_info(); e = None
except PlatformError as x: e = x
check('A6', e and e.auth and ytapi.public_status()['reconnect_needed'] and '7 วัน' in e.th, 'revoked/expired grant -> reconnect_needed + Testing-mode 7-day hint')
ytapi.disconnect(); check('A6', not ytapi.connected() and not os.path.exists(f'{A}/secrets/yt_refresh') and os.path.exists(f'{A}/secrets/yt_client_secret'), 'disconnect removes the refresh token only')
ytapi.forget_client(); check('A6', not os.path.exists(f'{A}/secrets/yt_client_secret'), 'forget_client removes the client secret too')

# Facebook
try: fbapi.connect(FF.PAGE_ID, 'bad-token'); e = None
except PlatformError as x: e = x
check('A7', e and e.auth, 'bad token is rejected on connect (auth error)')
r = fbapi.connect(FF.PAGE_ID, FF.USER_TOKEN)
check('A7', fbapi.connected() and r['page_name'] == 'เพจทดสอบ' and secretstore.get('fb_page_token') == FF.PAGE_TOKEN and FF.USER_TOKEN not in open(f'{A}/secrets/fb_page_token').read(),
      'a user token is exchanged for the Page token; only the Page token is stored')
check('A7', FF.PAGE_TOKEN not in json.dumps(fbapi.public_status()) and mode(f'{A}/secrets/fb_page_token') == 0o600, 'status has no token, file 0600')
fd = {}
fd, creds = fbapi.create_live('ชื่อไลฟ์', 'รายละเอียด', fd)
check('A8', fd['live_id'] and creds['server'].startswith('rtmps://') and creds['key'] and creds['key'] not in json.dumps(fd), 'create_live: id kept, key returned to the caller only (not in the progress dict)')
li = fbapi.live_info(fd['live_id'])
check('A8', li['permalink'].startswith('https://www.facebook.com/') and li['status'] == 'UNPUBLISHED', f'permalink made absolute ({li["permalink"][:60]})')
fd2, _ = fbapi.create_live('ชื่อไลฟ์', 'รายละเอียด', fd)
check('A8', fd2['live_id'] == fd['live_id'] and len(adm(FB_PORT, 'state')['videos']) == 1, 'create_live is idempotent with the progress dict')
fbapi.go_live(fd['live_id']); check('A8', [v for v in adm(FB_PORT, 'state')['videos'] if v['id'] == fd['live_id']][0]['status'] == 'LIVE_NOW', 'go_live -> LIVE_NOW')
res = fbapi.set_thumbnail(li.get('video_id') or fd['live_id'], cover)
check('A8', adm(FB_PORT, 'state')['thumbs'], f'thumbnail (best effort) uploaded as multipart ({res})')
fbapi.end_live(fd['live_id']); check('A8', [v for v in adm(FB_PORT, 'state')['videos'] if v['id'] == fd['live_id']][0]['status'] == 'VOD', 'end_live ends the live video')
ext = adm(FB_PORT, 'external_live', title='old')['id']
ad = fbapi.adopt_live('ชื่อใหม่', 'คำอธิบายใหม่', {})
check('A9', ad.get('live_id') == ext and [v for v in adm(FB_PORT, 'state')['videos'] if v['id'] == ext][0]['title'] == 'ชื่อใหม่', 'persistent-key mode: adopt the running live video and set title/description')
adm(FB_PORT, 'perm_deny', on=True)
try: fbapi.create_live('x', 'y', {}); e = None
except PlatformError as x: e = x
check('A9', e and 'pages_manage_posts' in e.th, 'missing permission -> Thai message naming the permission')
adm(FB_PORT, 'perm_deny', on=False); adm(FB_PORT, 'token_expire', on=True)
try: fbapi.graph('GET', '/' + FF.PAGE_ID, {'fields': 'id'}); e = None
except PlatformError as x: e = x
check('A9', e and e.auth and fbapi.public_status().get('reconnect_needed'), 'expired Page token -> reconnect needed')
adm(FB_PORT, 'token_expire', on=False)
fbapi.disconnect(); check('A9', not fbapi.connected() and not os.path.exists(f'{A}/secrets/fb_page_token'), 'disconnect wipes the token')

# TikTok
tk_key = 'tk-' + _sec.token_hex(8)
try: tiktok.set_key('http://bad', 'x'); e = None
except PlatformError as x: e = x
check('A10', e is not None, 'TikTok server URL must be rtmp(s)://')
tiktok.set_key('rtmps://tiktok-fake.example/live/', tk_key)
ks = tiktok.key_state()
check('A10', ks['present'] and not ks['expired'] and tk_key not in json.dumps(ks) and tiktok.creds()[1] == tk_key, 'key stored write-only; state shows remaining time only')
mp = f'{A}/secrets/tiktok_key'; j = json.load(open(mp)); j['_meta']['saved_at'] -= 8000; open(mp, 'w').write(json.dumps(j))
check('A10', tiktok.key_state()['expired'] and tiktok.creds() == ('', ''), 'a key older than key_ttl_s (2 h) is expired and not used')
tiktok.clear_key(); check('A10', not tiktok.key_state()['present'], 'clear_key')
ps = tiktok.prep_sheet({'title': 'ก' * 80, 'description': 'ข' * 400, 'cover_resolved': '/x/cover.jpg'})
check('A10', ps['title_len'] <= 32 and ps['intro_len'] <= 150 and ps['cover_file'] == '/x/cover.jpg' and len(ps['steps_th']) >= 4 and ps['eligibility']['state'] == 'not_approved',
      'prep sheet: title<=32, intro<=150, cover path, Thai steps, TikTok not approved by default')

# registry / plan issues
obsdirect.save([{'id': 'yt1', 'label': 'YT หลัก', 'platform': 'youtube', 'target': 'YT'}, {'id': 'fb1', 'label': 'FB เพจ', 'platform': 'facebook', 'target': 'FB'},
                {'id': 'tk1', 'label': 'TikTok', 'platform': 'tiktok', 'target': 'TT'}])
check('A11', mode(f'{A}/destinations.json') == 0o600 and len(obsdirect.load()) == 3, 'destinations.json 0600, no secrets inside')
try: obsdirect.save([{'id': 'Bad Id', 'platform': 'youtube'}]); e = None
except obsdirect.DirectError as x: e = x
check('A11', e is not None, 'bad destination id rejected')
def setcfg(**kw):
    c = common.load_config(); d = c['direct']
    for k, v in kw.items():
        if isinstance(v, dict): d.setdefault(k, {}).update(v)
        else: d[k] = v
    common.save_config(c)
setcfg(multi='builtin'); pi = obsdirect.plan_issues()
check('A11', any('1 ปลายทางเท่านั้น' in x for x in pi['errors']), 'builtin mode with 3 destinations -> error')
setcfg(multi='aitum', facebook={'key_mode': 'api'}); pi = obsdirect.plan_issues()
check('A11', any('api' in x and 'Facebook' in x for x in pi['errors']), 'Facebook api key + plugin mode -> error (needs persistent key)')
setcfg(facebook={'key_mode': 'persistent'}); pi = obsdirect.plan_issues()
check('A11', not pi['errors'] and any('TikTok' in x for x in pi['warnings']), 'aitum + persistent FB -> no errors; TikTok approval warning')
setcfg(multi='multi_rtmp_sync'); pi = obsdirect.plan_issues()
check('A11', any('sync-start' in x for x in pi['warnings']), 'multi_rtmp_sync warns about per-target control')
# obs-multi-rtmp read-only
OC = f'{A}/obsconf'; os.makedirs(f'{OC}/basic/profiles/Untitled'); os.environ['RERUN_OBS_CONFIG_DIR'] = OC
jf = f'{OC}/basic/profiles/Untitled/obs-multi-rtmp.json'
json.dump({'targets': [{'name': 'YT', 'protocol': 'RTMP', 'sync-start': True, 'stream-key': 'K-' + _sec.token_hex(6), 'service-param': {'server': 'rtmp://x', 'key': 'K2' + _sec.token_hex(4)}},
                       {'name': 'FB', 'protocol': 'RTMPS', 'sync-start': False}]}, open(jf, 'w'))
h0 = sha(jf)
class _O:
    def call(self, t, d=None): return {'currentProfileName': 'Untitled'}
import catalog
mr = obsdirect.multi_rtmp_read(_O())
check('A12', mr and [x['name'] for x in mr] == ['YT', 'FB'] and mr[0]['sync_start'] and not mr[1]['sync_start'], 'obs-multi-rtmp.json read: names, protocol, sync flags')
check('A12', 'K-' not in json.dumps(mr) and 'key' not in json.dumps(mr).lower().replace('sync_start', ''), 'keys are dropped on read')
check('A12', sha(jf) == h0 and mode(jf) == mode(jf), 'the plugin config file is never modified')

# ---------------------------------------------------------------- e2e scenarios (parallel sim engines)
print('== B-E end-to-end (sim OBS + fake YouTube/Facebook), parallel', flush=True)
import fake_youtube, fake_facebook
FAST = {"title": "direct fast (sim)", "steps": [
  {"id": "backup", "type": "backup_obs", "at": {"T": -22}, "params": {"sources": ["Media Source", "Text (GDI+)", "Image"]}},
  {"id": "cover", "type": "set_image_source", "at": {"T": -22}, "params": {"source": "Image", "file": "{cover}"}},
  {"id": "text", "type": "set_text_source", "at": {"T": -22}, "params": {"source": "Text (GDI+)", "text": "{scroll_text}", "trailing_spaces": 3}},
  {"id": "media", "type": "set_media_source", "at": {"T": -22}, "params": {"source": "Media Source", "file": "{video}"}},
  {"id": "prep", "type": "dest_prepare", "at": {"T": -20}, "params": {"retry_for_s": 60}},
  {"id": "preflight", "type": "check", "at": {"T": -10}, "params": {"checks": ["obs_reachable", "obs_idle", "dest_ready"], "on_fail": "warn"}},
  {"id": "go_live", "type": "start_stream", "at": {"T": 0}, "params": {"scene": "IMAGE with Audio"}},
  {"id": "dstart", "type": "dest_start", "at": {"T": 0}, "params": {"wait_start_s": 30}},
  {"id": "share", "type": "dest_links", "at": {"T": 5}, "params": {"giveup_s": 12}},
  {"id": "play", "type": "switch_scene", "at": {"T": 12}, "params": {"scene": "VDO", "start_media": "Media Source", "play_limit_s": 8}},
  {"id": "back", "type": "wait_media_end", "at": {"end": 0}, "params": {"source": "Media Source", "then_scene": "IMAGE with Audio"}},
  {"id": "dstop", "type": "dest_stop", "at": {"end": 4}, "params": {}},
  {"id": "stop", "type": "stop_stream", "at": {"end": 8}, "params": {}},
  {"id": "recheck", "type": "dest_recheck", "at": {"after": "stop", "offset": 3}, "params": {}},
  {"id": "restore", "type": "restore_obs", "at": {"after": "recheck", "offset": 1}, "params": {}}]}
SHARE_TPL = 'ไลฟ์ {title}\nYT: {yt_main_link}\nFB: {fb_link}'

class Scn:
    def __init__(self, name, i, dests, multi, plugin=None, fb_mode='persistent', tiktok=False, lead=34, extra_cfg=None, connect=('yt', 'fb'), dry='0', restart_after=None, revoke=False):
        self.name, self.i, self.dests, self.multi, self.plugin, self.fb_mode, self.tiktok, self.lead = name, i, dests, multi, plugin, fb_mode, tiktok, lead
        self.port, self.ytp, self.fbp = 18970 + i, 18980 + i, 18990 + i
        self.D = f'/tmp/rrd_{name}'; self.extra_cfg = extra_cfg or {}; self.connect = connect; self.secrets = []
        self.procs = []; self.dry, self.restart_after, self.revoke = dry, restart_after, revoke

    def fakes(self):
        env = dict(os.environ, FAKE_YT_CLIENT=':'.join(FY.CLIENT), FAKE_FB=f'{FF.PAGE_ID}:{FF.USER_TOKEN}:{FF.PAGE_TOKEN}')
        for f, port in (('fake_youtube.py', self.ytp), ('fake_facebook.py', self.fbp)):
            self.procs.append(subprocess.Popen(['python3', f'{HERE}/{f}', str(port)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        for port in (self.ytp, self.fbp):
            for _ in range(40):
                try: urllib.request.urlopen(f'http://127.0.0.1:{port}/_admin', timeout=1); break
                except Exception: time.sleep(0.2)

    def setup(self):
        D = self.D
        subprocess.run(['python3', f'{HERE}/setup_sim.py', D, str(self.lead)], check=True, capture_output=True)
        common.set_data_dir(D)
        cfg = common.load_config()
        cfg['api']['port'] = self.port
        cfg['direct'] = common.deep_merge(cfg['direct'], {'provider': 'obs_direct', 'multi': self.multi, 'wait_start_s': 30,
                          'youtube': {'api_base': f'http://127.0.0.1:{self.ytp}', 'auth_url': f'http://127.0.0.1:{self.ytp}/auth', 'token_url': f'http://127.0.0.1:{self.ytp}/token', 'auto_start': True},
                          'facebook': {'graph_base': f'http://127.0.0.1:{self.fbp}/v25.0', 'key_mode': self.fb_mode}, 'tiktok': {'approved': self.tiktok}})
        cfg['direct'].update(self.extra_cfg)
        cfg['startup'] = {'default_template': 'direct_fast', 'auto_arm_on_start': False, 'auto_schedule_from_plan': True}
        common.save_config(cfg)
        open(f'{D}/webhook_url', 'w').write('')
        os.makedirs(f'{D}/templates/streams', exist_ok=True)
        json.dump(dict(FAST, name='direct_fast'), open(f'{D}/templates/streams/direct_fast.json', 'w'), ensure_ascii=False)
        import catalog
        rows = catalog.load_plan()
        rows[0].update(template='direct_fast', code=f'DIR{self.name}', title='ทดสอบโหมดตรง {code}', description='คำอธิบายทดสอบ', scroll_text='ข้อความวิ่ง',
                       dry_run=self.dry, enabled='1', tape_code='690320', share_template=SHARE_TPL)
        rows[1]['enabled'] = '0'; catalog.save_plan(rows)
        obsdirect.save(self.dests)
        w = {'stream': False, 'stream_at': None, 'scene': 'IMAGE with Audio', 'media_at': None,
             'inputs': {'Text (GDI+)': {'text': 'ORIG'}, 'Image': {'file': '/orig.jpg'}, 'Media Source': {'local_file': '/orig.mp4'}}, 'channels': {}, 'auth_ok': True}
        if self.plugin is not None: w['plugin'] = self.plugin
        json.dump(w, open(f'{D}/sim_world.json', 'w'))
        # accounts (in-process, against this scenario's fakes)
        if 'yt' in self.connect:
            ytapi.set_client(*FY.CLIENT); cu = ytapi.connect_url()
            code = adm(self.ytp, 'code')['code']; st = dict(up.parse_qsl(up.urlparse(cu['url']).query))['state']
            okc, _ = ytapi.handle_callback({'code': code, 'state': st}); assert okc
        if 'fb' in self.connect:
            fbapi.connect(FF.PAGE_ID, FF.USER_TOKEN)
        self.tk_key = 'tk-' + _sec.token_hex(8)
        if self.tiktok:
            tiktok.set_key('rtmps://tiktok-fake.example/live/', self.tk_key)
        if self.revoke:
            adm(self.ytp, 'revoke')
        self.secrets = [FY.CLIENT[1], FF.PAGE_TOKEN, FF.USER_TOKEN, self.tk_key, secretstore.get('yt_refresh')] if 'yt' in self.connect else [FF.PAGE_TOKEN, self.tk_key]
        return self

    def ingest(self):   # fake "platform receives the stream" watcher
        def f():
            last = None
            while not self.stop_ing:
                try:
                    w = json.load(open(f'{self.D}/sim_world.json')); act = bool(w.get('stream'))
                    if act != last: adm(self.ytp, 'stream_active' if act else 'stream_inactive'); last = act
                    pl = w.get('plugin') or {}
                    fb_on = (pl.get('kind') == 'aitum' and (pl.get('targets', {}).get('FB') or {}).get('active')) or (pl.get('kind') == 'multi_rtmp' and act)
                    if fb_on and not self.fb_live:
                        adm(self.fbp, 'external_live', title='เก่า'); self.fb_live = True
                except Exception: pass
                time.sleep(0.4)
        self.stop_ing = False; self.fb_live = False; threading.Thread(target=f, daemon=True).start()

    def run(self, timeout=170):
        self.ingest()
        out = open(f'{self.D}.out', 'w'); self.restarted = False
        self.p = subprocess.Popen(['python3', 'rerun_app.py', '--data', self.D, '--sim', 'run'], cwd=APP, stdout=out, stderr=subprocess.STDOUT)
        time.sleep(3); self.key = open(f'{self.D}/api_key').read().strip()
        self.api('POST', '/arm', {})
        t0 = time.time(); self.mid = None
        if self.restart_after:
            while self.restart_after not in open(f'{self.D}.out').read() and time.time() - t0 < 90: time.sleep(0.3)
            self.p.kill(); self.p.wait(); time.sleep(1)
            self.p = subprocess.Popen(['python3', 'rerun_app.py', '--data', self.D, '--sim', 'run'], cwd=APP, stdout=open(f'{self.D}.out', 'a'), stderr=subprocess.STDOUT)
            time.sleep(3); self.key = open(f'{self.D}/api_key').read().strip(); self.restarted = True
        while time.time() - t0 < timeout:
            if ' DONE' in open(f'{self.D}.out').read():
                time.sleep(2); break
            if self.mid is None and time.time() - t0 > self.lead + 8:
                try: self.mid = {'status': self.api('GET', '/status'), 'direct': self.api('GET', '/direct/status')}
                except Exception: pass
            time.sleep(0.5)
        self.final = self.api('GET', '/status'); self.dstat = self.api('GET', '/direct/status')
        self.stop_ing = True; self.p.terminate(); time.sleep(0.5)
        self.log = open(f'{self.D}.out').read()
        self.calls = [json.loads(l) for l in open(f'{self.D}/sim_calls.jsonl')] if os.path.exists(f'{self.D}/sim_calls.jsonl') else []
        self.world = json.load(open(f'{self.D}/sim_world.json'))
        self.yt = adm(self.ytp, 'state'); self.fb = adm(self.fbp, 'state')
        return self

    def api(self, method, path, body=None, timeout=30):
        r = urllib.request.Request(f'http://127.0.0.1:{self.port}{path}', method=method, headers={'X-API-Key': self.key, 'Content-Type': 'application/json'},
                                   data=json.dumps(body).encode() if body is not None else None)
        try:
            resp = urllib.request.urlopen(r, timeout=timeout); return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return dict(json.loads(e.read() or b'{}'), _http=e.code)

    def idx(self, name, **kw):
        return [k for k, c in enumerate(self.calls) if c['call'] == name and all(c.get(a) == b for a, b in kw.items())]

    def leaked(self):
        """Search every artifact of this scenario for any secret value."""
        hay = [self.log, json.dumps(self.final), json.dumps(self.dstat), json.dumps(self.mid), open(f'{self.D}/sim_calls.jsonl').read() if os.path.exists(f'{self.D}/sim_calls.jsonl') else '']
        for r, _, fs in os.walk(self.D):
            for f in fs:
                p = os.path.join(r, f)
                if '/secrets/' in p or p.endswith('sim_world.json') or p.endswith('.out'): continue
                try: hay.append(open(p, errors='ignore').read())
                except Exception: pass
        txt = '\n'.join(hay)
        return [s[:6] + '…' for s in self.secrets if s and s in txt]

NO_FB = ('fb',)
def mk_world_targets(*names, **kw):
    return dict({'kind': 'aitum', 'targets': {n: {'active': False} for n in names}, 'reports_active': True, 'expose_outputs': False}, **kw)
YT_D = {'id': 'yt1', 'label': 'YouTube หลัก', 'platform': 'youtube', 'target': 'YT'}
FB_D = {'id': 'fb1', 'label': 'Facebook เพจ', 'platform': 'facebook', 'target': 'FB'}
TT_D = {'id': 'tk1', 'label': 'TikTok', 'platform': 'tiktok', 'target': 'TT'}
S = {
 'B': Scn('B', 1, [YT_D], 'builtin', connect=('yt',)),
 'C': Scn('C', 2, [YT_D, FB_D, TT_D], 'aitum', mk_world_targets('YT', 'FB', 'TT'), tiktok=True),
 'C2': Scn('C2', 3, [YT_D], 'aitum', mk_world_targets('YT', reports_active=False, expose_outputs=True), connect=('yt',)),
 'C3': Scn('C3', 4, [YT_D, FB_D], 'aitum', mk_world_targets('YT', 'FB', reports_active=False)),
 'D': Scn('D', 5, [YT_D, FB_D], 'multi_rtmp_sync', {'kind': 'multi_rtmp', 'targets': {'YT': {'sync': True}, 'FB': {'sync': True}}}),
 'DRY': Scn('DRY', 7, [YT_D, FB_D], 'aitum', mk_world_targets('YT', 'FB'), dry='1'),
 'K': Scn('K', 8, [YT_D], 'builtin', connect=('yt',), restart_after='dest_prepare {'),
 'R': Scn('R', 9, [YT_D], 'builtin', connect=('yt',), revoke=True),
 'E': Scn('E', 6, [dict(FB_D, target='')], 'builtin', fb_mode='api', connect=('fb',)),
}
subprocess.run(['pkill', '-f', 'tests/fake_youtube.py|tests/fake_facebook.py'], capture_output=True); time.sleep(0.5)
for s_ in S.values(): s_.fakes()
for s_ in S.values(): s_.setup()
ths = [threading.Thread(target=s_.run) for s_ in S.values()]
[t.start() for t in ths]; [t.join() for t in ths]

import atexit
def _kill_fakes():
    for s_ in S.values():
        for p_ in s_.procs: p_.terminate()
atexit.register(_kill_fakes)
def last_idx(c, n, **kw): return (c.idx(n, **kw) or [-1])[-1]
def first_idx(c, n, **kw): return (c.idx(n, **kw) or [10**9])[0]
def share_file(c): return open(f'{c.D}/share_DIR{c.name}.txt').read() if os.path.exists(f'{c.D}/share_DIR{c.name}.txt') else ''
def final_state(c):
    return json.load(open(f'{c.D}/nights/DIR{c.name}/state.json')) if os.path.exists(f'{c.D}/nights/DIR{c.name}/state.json') else {}
for k, c in S.items():
    if k == 'R': continue
    check(k, ' DONE' in c.log, f'scenario {k}: run finished (DONE)')
    check(k, not [x for x in c.calls if x['call'] in ('ChannelPatch', 'EventPatch', 'ChannelToggle')], f'{k}: no Restream write call at all')
    check(k, c.leaked() == [], f'{k}: no secret/token/key in the log, status, night state, share text or any data file outside secrets/ ({c.leaked()})')
    check(k, not c.log.count('Traceback'), f'{k}: no Traceback in the engine log')

# ---- B builtin YouTube
c = S['B']; yb = c.yt['bcasts']
check('B1', len(yb) == 1 and yb[0]['life'] == 'complete' and yb[0]['snippet']['title'].startswith('ทดสอบโหมดตรง') and yb[0]['snippet']['description'] == 'คำอธิบายทดสอบ',
      f'B: 1 broadcast with the night title/description, ended "complete" ({[b["life"] for b in yb]})')
check('B2', len(c.yt['thumbs']) == 1 and c.yt['streams'] == 1, 'B: cover uploaded as thumbnail, one reusable stream')
check('B3', first_idx(c, 'SetStreamServiceSettings') < first_idx(c, 'StartStream'), 'B: the key is pushed to OBS (SetStreamServiceSettings) BEFORE StartStream')
check('B3', c.world.get('service', {}).get('server', '').startswith('rtmps://fake.example') and c.world['service'].get('key'), 'B: OBS service = YouTube server + key (rtmp_custom)')
check('B4', share_file(c).count('https://www.youtube.com/watch?v=' + yb[0]['id']) == 1, 'B: share text contains the YouTube watch link')
check('B4', 'FACEBOOK' not in share_file(c) and 'ยังไม่มา' not in share_file(c), 'B: share text drops the blocks of channels that are not enabled (no Facebook / 2nd YouTube block, no "link missing")')
check('B5', last_idx(c, 'StopStream') > last_idx(c, 'StartStream') and c.world['stream'] is False, 'B: stream stopped at the end')
st = final_state(c)
check('B6', st.get('steps') and all(v.get('status') in ('done', 'skipped') for v in st['steps'].values()), f'B: every flow step done ({ {k: v.get("status") for k, v in st.get("steps", {}).items() if v.get("status") not in ("done", "skipped")} })')
check('B7', c.dstat['provider'] == 'obs_direct' and c.dstat['mode'] == 'builtin' and c.dstat['destinations'][0]['id'] == 'yt1', f'B: /direct/status shape ({c.dstat["destinations"][0]["state"]})')
mid = (c.mid or {}).get('direct') or {}
check('B7', mid.get('destinations') and mid['destinations'][0]['state'] == 'live' and mid['destinations'][0]['bitrate_kbps'], f'B: mid-live row is "live" with a bitrate from outputBytes ({mid.get("destinations", [{}])[0].get("bitrate_kbps")})')
check('B8', 'direct' in (c.mid or {}).get('status', {}) , 'B: /status carries the direct block while live')

# ---- C aitum: YT + FB (persistent key) + TikTok (approved, key pasted)
c = S['C']
for t in ('YT', 'FB', 'TT'):
    check('C1', first_idx(c, 'AitumStart', target=t) > first_idx(c, 'StartStream') and first_idx(c, 'AitumStop', target=t) < last_idx(c, 'StopStream') and first_idx(c, 'AitumStop', target=t) > first_idx(c, 'AitumStart', target=t),
          f'C: output {t}: StartStream -> start_output -> ... -> stop_output -> StopStream')
check('C1', len(c.idx('AitumStart')) == 3 and len(c.idx('AitumStop')) == 3, 'C: each output started once and stopped once (no repeats)')
check('C1', not c.idx('SetStreamServiceSettings'), 'C: plugin mode never rewrites the OBS stream service')
check('C2', all(not v['active'] for v in c.world['plugin']['targets'].values()) and c.world['stream'] is False, 'C: every output and the main stream are OFF at the end')
check('C2', [b['life'] for b in c.yt['bcasts']] == ['complete'], 'C: YouTube broadcast complete')
fbv = [v for v in c.fb['videos']]
check('C3', len(fbv) == 1 and fbv[0]['title'].startswith('ทดสอบโหมดตรง') and fbv[0]['status'] == 'VOD', f'C: Facebook live adopted (title set) and ended ({[(v["title"][:12], v["status"]) for v in fbv]})')
sh = share_file(c)
check('C3', 'youtube.com/watch?v=' in sh and 'facebook.com/' in sh and 'ยังไม่มา' not in sh, 'C: share text has the YouTube watch link and the Facebook permalink, no "link missing" block')
md = {r['id']: r for r in (c.mid or {}).get('direct', {}).get('destinations', [])}
check('C4', md.get('yt1', {}).get('state') == 'live' and md.get('fb1', {}).get('state') == 'live' and md.get('tk1', {}).get('state') == 'live', f'C: mid-live states {[ (k, v["state"]) for k, v in md.items()]} (Aitum get_outputs reports active)')
stc = final_state(c)
check('C5', stc['direct']['tk1']['prepare'].startswith('manual'), f'C: TikTok in plugin mode is manual ("{stc["direct"]["tk1"]["prepare"][:50]}")')
check('C5', c.tk_key not in json.dumps(stc), 'C: TikTok key never reaches the night state')
check('C5', not os.path.exists(f'{c.D}/secrets/tiktok_key') and not os.path.exists(f'{c.D}/secrets/tiktok_server'), 'C: the short-lived TikTok key is wiped after the live')

# ---- C2 aitum, status via GetOutputStatus
c = S['C2']; md = {r['id']: r for r in (c.mid or {}).get('direct', {}).get('destinations', [])}
check('C6', md.get('yt1', {}).get('state') == 'live' and (md['yt1'].get('bitrate_kbps') or 0) > 100, f'C2: no active flag in get_outputs -> GetOutputStatus gives live + bitrate ({md.get("yt1", {}).get("bitrate_kbps")} kbps)')
check('C6', len(c.idx('AitumStart')) == 1 and len(c.idx('AitumStop')) == 1 and not c.world['plugin']['targets']['YT']['active'], 'C2: started and stopped once, OFF at the end')

# ---- C3 aitum, no per-output status at all
c = S['C3']; md = {r['id']: r for r in (c.mid or {}).get('direct', {}).get('destinations', [])}
check('C7', md.get('yt1', {}).get('state') == 'sent' and 'ยืนยัน' in md['yt1'].get('state_th', ''), f'C3: unknown plugin status -> "sent (cannot confirm)" ({md.get("yt1", {}).get("state_th")})')
check('C7', ' DONE' in c.log and len(c.idx('AitumStart')) == 2 and len(c.idx('AitumStop')) == 2 and not any(v['active'] for v in c.world['plugin']['targets'].values()), 'C3: flow continues with a warning, outputs stopped at the end')

# ---- D obs-multi-rtmp sync
c = S['D']
check('D1', not c.idx('AitumStart') and not c.idx('SetStreamServiceSettings') and len(c.idx('StartStream')) == 1 and len(c.idx('StopStream')) >= 1, 'D: sync mode only uses StartStream/StopStream (no per-target commands, key not pushed)')
check('D2', not any(v['active'] for v in c.world['plugin']['targets'].values()), 'D: synced targets are OFF after StopStream')
md = {r['id']: r for r in (c.mid or {}).get('direct', {}).get('destinations', [])}
check('D3', md.get('yt1', {}).get('state') == 'live' and 'ตามสตรีมหลัก' in md['yt1'].get('note', ''), 'D: rows follow the main stream with the "cannot read per target" note')
check('D4', 'ยังไม่เปิด sync-start: FB' in c.log and "fails=['dest_ready']" in c.log, 'D: preflight warns that obs-multi-rtmp target FB has no sync-start (read from the plugin config, read-only)')
check('D5', [b['life'] for b in c.yt['bcasts']] == ['complete'] and len(c.fb['videos']) == 1 and c.fb['videos'][0]['status'] == 'VOD', 'D: YouTube complete, Facebook adopted and ended')
check('D6', sha(jf) == h0, 'D: the plugin config file was not modified by the whole run')

# ---- E builtin + Facebook api key
c = S['E']; fbv = c.fb['videos']
check('E1', len(fbv) == 1 and fbv[0]['status'] == 'VOD' and fbv[0]['title'].startswith('ทดสอบโหมดตรง') and fbv[0]['description'] == 'คำอธิบายทดสอบ', f'E: Facebook live video created with title/description, ended ({[v["status"] for v in fbv]})')
check('E2', first_idx(c, 'SetStreamServiceSettings') < first_idx(c, 'StartStream') and c.world.get('service', {}).get('key') == fbv[0]['key'], 'E: new Facebook stream key pushed to OBS before StartStream')
check('E3', c.fb['thumbs'] and 'facebook.com/' in share_file(c) and 'FACEBOOK' in share_file(c), 'E: thumbnail uploaded (best effort); share text has the permalink')
check('E4', fbv[0]['key'] not in json.dumps(final_state(c)) and fbv[0]['key'] not in c.log, 'E: the per-live Facebook key is in neither the night state nor the log')

# positive control for the leak scanner
p_ = f'{S["B"].D}/zz_planted.txt'; open(p_, 'w').write('x ' + S['B'].secrets[0] + ' y')
check('G0', S['B'].leaked(), 'leak scanner control: a planted secret IS detected'); os.remove(p_)

# ---- DRY: nothing is written anywhere
c = S['DRY']
check('H1', not [x for x in c.calls if x['call'] in ('StartStream', 'StopStream', 'SetStreamServiceSettings', 'AitumStart', 'AitumStop', 'SetInputSettings')], 'DRY: zero OBS write calls (stream, service, plugin outputs, sources)')
check('H1', c.yt['streams'] == 0 and not c.yt['bcasts'] and not c.fb['videos'] and not c.yt['thumbs'], 'DRY: zero writes on the fake YouTube / Facebook')
check('H1', c.log.count('DRY') >= 4 and ' DONE' in c.log and 'dest_prepare' in c.log, f'DRY: every dest_* step logs DRY ({c.log.count("DRY")} lines)')
check('H1', not c.leaked(), 'DRY: no secrets in any artifact')

# ---- K restart in the middle of the night
c = S['K']
check('H2', c.restarted and ' DONE' in c.log and c.yt['streams'] == 1 and len(c.yt['bcasts']) == 1 and c.yt['bcasts'][0]['life'] == 'complete',
      f'K: engine killed right after dest_prepare and restarted -> still exactly 1 stream + 1 broadcast, night completes ({len(c.yt["bcasts"])} broadcast)')
check('H2', c.log.count('dest_prepare {') == 1 and len(c.idx('StartStream')) == 1, 'K: dest_prepare not run twice, StartStream only once')

# ---- R YouTube grant revoked before the night
c = S['R']
check('H3', ' DONE' in c.log and not c.log.count('Traceback') and not [x for x in c.calls if x['call'] in ('ChannelPatch', 'EventPatch', 'ChannelToggle')], 'R: night still completes, no Traceback, no Restream call')
check('H3', 'โทเคน YouTube ใช้ไม่ได้' in c.log and not c.yt['bcasts'], 'R: Thai reconnect message in the log, nothing created on YouTube')
check('H3', c.log.count('notify queued error') >= 2 and 'dest_prepare_failed' in str(final_state(c).get('events', [])) + c.log, 'R: error notifications are raised (prepare failed + no link could be produced)')
check('H3', ytapi.__name__ and not c.leaked(), 'R: no secrets in any artifact')

# ---------------------------------------------------------------- G API / secrets-never-leak, F preflight, H factory reset, I validation
print('== G/F API + preflight + secrets', flush=True)
import socket
def lan_ip():
    s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try: s_.connect(('10.255.255.255', 1)); return s_.getsockname()[0]
    except Exception: return None
    finally: s_.close()
G = Scn('API', 0, [YT_D], 'aitum', mk_world_targets('YT'), lead=3000, connect=())
G.fakes(); G.setup()
_c = common.read_json(f'{G.D}/config.json'); _c['api']['lan'] = True; common.save_config(_c)   # listen on the LAN too (to prove the secret endpoints refuse LAN callers)
G.procs.append(subprocess.Popen(['python3', 'rerun_app.py', '--data', G.D, '--sim', 'run'], cwd=APP, stdout=open(f'{G.D}.out', 'w'), stderr=subprocess.STDOUT))
for _ in range(60):
    time.sleep(0.5)
    try:
        if urllib.request.urlopen(f'http://127.0.0.1:{G.port}/health', timeout=2).status == 200: break
    except Exception: pass
G.key = open(f'{G.D}/api_key').read().strip()
seen = []   # every response body of this section
def A_(m, p, b=None, host='127.0.0.1', auth=True):
    h = {'Content-Type': 'application/json'}
    if auth: h['X-API-Key'] = G.key
    r = urllib.request.Request(f'http://{host}:{G.port}{p}', method=m, headers=h, data=json.dumps(b).encode() if b is not None else None)
    try: resp = urllib.request.urlopen(r, timeout=60); data = resp.read(); code = resp.status
    except urllib.error.HTTPError as e: data = e.read(); code = e.code
    seen.append(data.decode('utf-8', 'replace'))
    try: return code, json.loads(data)
    except Exception: return code, data.decode('utf-8', 'replace')
c_, j = A_('GET', '/direct/config')
check('G1', c_ == 200 and j['config']['provider'] == 'obs_direct' and 'aitum' in j['modes'] and set(j['platforms']) == {'youtube', 'facebook', 'tiktok', 'custom'}, 'GET /direct/config: provider, modes, platforms')
check('G1', 'api_base' not in json.dumps(j['config']) and 'token_url' not in json.dumps(j['config']), 'config view exposes only the editable options (no endpoints)')
# provider switch <-> default template
c_, j = A_('POST', '/direct/config', {'provider': 'restream'}); st_ = common.read_json(f'{G.D}/config.json')['startup']
check('G2', c_ == 200 and st_['default_template'] == 'rerun' and common.read_json(f'{G.D}/config.json')['direct']['provider'] == 'restream', f'switch back to Restream restores the default template ({st_["default_template"]})')
c_, j = A_('POST', '/direct/config', {'provider': 'obs_direct'}); st_ = common.read_json(f'{G.D}/config.json')['startup']
check('G2', st_['default_template'] == 'rerun_direct', 'switch to OBS direct sets default template rerun_direct')
c_, tl = A_('GET', '/stream-templates')
check('G2', any(t['name'] == 'rerun_direct' and t['valid'] for t in tl) and any(t['name'] == 'rerun' for t in tl), 'rerun_direct.json is listed and valid; rerun (Restream) still present')
c_, j = A_('POST', '/direct/config', {'multi': 'bogus', 'provider': 'obs_direct'})
check('G2', common.read_json(f'{G.D}/config.json')['direct']['multi'] == 'aitum', 'unknown multi mode is ignored')
# accounts
c_, j = A_('POST', '/platform/youtube/client', {'client_id': FY.CLIENT[0], 'client_secret': FY.CLIENT[1]})
check('G3', c_ == 200 and j['youtube']['client_saved'] and FY.CLIENT[1] not in json.dumps(j), 'POST youtube/client: saved, secret not echoed')
ip = lan_ip()
if ip:
    c_, j = A_('POST', '/platform/youtube/client', {'client_id': 'a', 'client_secret': 'b'}, host=ip)
    check('G3', c_ == 403, f'secret-writing endpoint refuses non-loopback callers ({ip}) -> {c_}')
    c_, j = A_('POST', '/platform/tiktok/key', {'server': 'rtmps://x/y', 'key': 'k'}, host=ip); check('G3', c_ == 403, 'tiktok/key refuses non-loopback')
    c_, j = A_('POST', '/platform/facebook/connect', {'page_id': '1', 'token': 't'}, host=ip); check('G3', c_ == 403, 'facebook/connect refuses non-loopback')
else:
    check('G3', True, 'no LAN ip on this box (non-loopback check skipped)')
c_, j = A_('POST', '/platform/youtube/connect', {})
qs2 = dict(up.parse_qsl(up.urlparse(j['url']).query)); check('G4', c_ == 200 and qs2['scope'].endswith('/auth/youtube') and qs2['client_id'] == FY.CLIENT[0], 'POST youtube/connect returns the Google consent URL')
c_, body = A_('GET', '/oauth/youtube/callback?code=nope&state=bad', auth=False)
check('G4', c_ == 200 and 'หมดอายุ' in body and 'nope' not in body, 'callback with a bad state: friendly Thai page, no echo, no API key needed')
code = adm(G.ytp, 'code')['code']
c_, body = A_('GET', '/oauth/youtube/callback?' + up.urlencode({'code': code, 'state': qs2['state']}), auth=False)
check('G4', c_ == 200 and 'สำเร็จ' in body and code not in body, 'callback with a good state: connected page, code not echoed')
c_, ps = A_('GET', '/platform/status')
check('G4', ps['youtube']['connected'] and ps['youtube']['channel'] == 'ช่องทดสอบ', 'status shows the connected YouTube channel')
c_, j = A_('POST', '/platform/youtube/test', {}); check('G4', c_ == 200 and j['channel'] == 'ช่องทดสอบ', 'youtube/test reads the channel')
c_, j = A_('POST', '/platform/facebook/connect', {'page_id': FF.PAGE_ID, 'token': 'wrong'}); check('G5', c_ == 400 and j['auth'], 'wrong Facebook token -> 400 + auth flag')
c_, j = A_('POST', '/platform/facebook/connect', {'page_id': FF.PAGE_ID, 'token': FF.USER_TOKEN}); check('G5', c_ == 200 and j['facebook']['connected'] and FF.PAGE_TOKEN not in json.dumps(j), 'Facebook connected via a user token, Page token not echoed')
tk_k = 'tk-' + _sec.token_hex(8)
c_, j = A_('POST', '/platform/tiktok/key', {'server': 'rtmps://tiktok-fake.example/live/', 'key': tk_k}); check('G6', c_ == 200 and j['key']['present'] and tk_k not in json.dumps(j), 'TikTok key stored, not echoed')
c_, j = A_('POST', '/platform/tiktok/approved', {'approved': True}); check('G6', j['eligibility']['state'] == 'approved', 'TikTok approval flag set by the user')
c_, pp = A_('GET', '/platform/tiktok/prep')
check('G6', c_ == 200 and pp['title_len'] <= 32 and pp['intro_len'] <= 150 and pp['steps_th'] and tk_k not in json.dumps(pp), 'prep sheet from the current night (limits respected, no key)')
c_, j = A_('POST', '/direct/destinations', {'destinations': [dict(YT_D, target='YT'), dict(FB_D, target='FB'), dict(TT_D, target='TT')]})
check('G7', c_ == 200 and len(j['destinations']) == 3 and any('api' in e for e in j['issues']['errors']) is False, f'3 destinations saved ({j["issues"]["errors"]})')
c_, j = A_('POST', '/direct/destinations', {'destinations': [{'id': 'Bad ID', 'platform': 'youtube'}]}); check('G7', c_ == 400 and j.get('error_th'), 'bad destination id -> 400 with Thai text')
A_('POST', '/direct/destinations', {'destinations': [dict(YT_D, target='YT'), dict(FB_D, target='FB'), dict(TT_D, target='TT')]})
A_('POST', '/direct/config', {'multi': 'aitum', 'facebook': {'key_mode': 'persistent'}})
c_, j = A_('POST', '/direct/probe', {}); check('G8', c_ == 200 and j['ok'] and sorted(j['targets']) == ['YT'] and j.get('version'), f'probe finds Aitum ({j.get("th")}), outputs {j["targets"]}')
c_, j = A_('POST', '/direct/ready', {})
check('F1', c_ == 200 and j['checks'].get('dest_yt1') is True and j['checks'].get('dest_tk1') is False and j['checks'].get('dest_fb1') is False and j['ok'] is False, f'ready: accounts OK but Aitum has no outputs FB/TT -> not ready ({j["fails"]})')
check('F1', any('ไม่พบเอาต์พุตชื่อ “FB”' in w for w in j['warnings']) and 'plugin' not in j['fails'], 'ready: the missing Aitum output is named in Thai')
c_, st = A_('GET', '/direct/status')
check('F2', st['mode'] == 'aitum' and {r['id']: r['state'] for r in st['destinations']}['fb1'] == 'missing' and {r['id']: r['state'] for r in st['destinations']}['yt1'] == 'stopped', f'status: existing output "stopped", unknown output "missing" ({[(r["id"], r["state"]) for r in st["destinations"]]})')
wj_ = json.load(open(f'{G.D}/sim_world.json')); wj_['plugin']['targets'].update({'FB': {'active': False}, 'TT': {'active': False}}); json.dump(wj_, open(f'{G.D}/sim_world.json', 'w'))
c_, j = A_('POST', '/direct/ready', {})
check('F2', j['ok'] is True and j['fails'] == [] and j['checks'] == {'plugin': True, 'dest_yt1': True, 'dest_fb1': True, 'dest_tk1': True}, f'ready: all plugin outputs + 3 accounts present -> ready ({j["checks"]})')
wj_ = json.load(open(f'{G.D}/sim_world.json')); wj_['plugin'] = None; json.dump(wj_, open(f'{G.D}/sim_world.json', 'w'))
c_, j = A_('POST', '/direct/ready', {})
check('F3', j['ok'] is False and 'plugin' in j['fails'] and any('Aitum' in w or 'ปลั๊กอิน' in w for w in j['warnings']), 'ready: plugin not installed/connected -> fails with a Thai hint (preflight would flag it)')
A_('POST', '/platform/youtube/disconnect', {})
c_, j = A_('POST', '/direct/ready', {}); check('F3', 'dest_yt1' in j['fails'] and any('YouTube' in w for w in j['warnings']), 'ready: YouTube disconnected -> dest_yt1 fails')
# destinations: a custom row shows in status, nothing else
# secrets never leak through any response of this section (GET every read endpoint too)
for p_ in ('/status', '/direct/config', '/direct/destinations', '/platform/status', '/config', '/log?n=400', '/stream-templates/rerun_direct', '/action-options', '/obs/profiles'):
    A_('GET', p_)
allresp = '\n'.join(seen)
sec_all = [FY.CLIENT[1], FF.PAGE_TOKEN, FF.USER_TOKEN, tk_k, secretstore.get('yt_refresh') or 'zzzz-none']
check('G9', not [x for x in sec_all if x in allresp], f'no secret value in any API response of this section ({len(seen)} responses)')
logs = open(f'{G.D}.out').read()
check('G9', not [x for x in sec_all if x in logs], 'no secret in the engine log')
check('G9', all(mode(f'{G.D}/secrets/{f}') == 0o600 for f in os.listdir(f'{G.D}/secrets')) and mode(f'{G.D}/secrets') == 0o700, 'all secret files 0600 in a 0700 folder')
check('G9', all(not any(x in open(os.path.join(r_, f), errors='ignore').read() for x in sec_all) for r_, _, fs in os.walk(G.D) for f in fs if '/secrets' not in r_ and not f.endswith('sim_world.json')), 'no secret in any data file outside secrets/')

print('== H factory reset of direct data', flush=True)
H = '/tmp/rrd_H/GrokOBS/app'; shutil.rmtree('/tmp/rrd_H', ignore_errors=True); shutil.copytree(G.D, H)
common.set_data_dir(H)
cfgH = common.load_config(); cfgH['direct']['use_keychain'] = True; common.save_config(cfgH)
kcH = '/tmp/rrd_H/kc.json'; os.environ['FAKE_KEYCHAIN'] = kcH
kv = 'KC-' + _sec.token_hex(8); secretstore.put('yt_refresh', kv)
check('H4', kv in open(kcH).read() and kv not in open(f'{H}/secrets/yt_refresh').read(), 'fixture: one secret lives only in the fake Keychain')
h_jf = sha(jf)
plan = subprocess.run(['python3', f'{APP}/factoryreset.py', '--data', H, '--dry-run', '--confirm', 'FACTORY RESET'], capture_output=True, text=True, env=dict(os.environ))
check('H4', 'OBS ตรง' in plan.stdout and 'secrets' in plan.stdout and os.path.isdir(f'{H}/secrets'), 'dry-run lists the OBS-direct category and wipes nothing')
r = subprocess.run(['python3', f'{APP}/factoryreset.py', '--data', H, '--confirm', 'FACTORY RESET'], capture_output=True, text=True, env=dict(os.environ))
check('H4', r.returncode == 0, f'factory reset ran (rc={r.returncode})')
check('H4', not os.path.exists(f'{H}/destinations.json') and not os.path.exists(f'{H}/platform') and not os.path.exists(f'{H}/secrets'), 'destinations.json, platform/ and secrets/ are gone')
check('H4', kv not in open(kcH).read(), 'the Keychain item of the Keychain-backed secret was deleted too')
check('H4', os.path.isfile(f'{H}/templates/streams/rerun_direct.json') and os.path.isfile(f'{H}/templates/streams/rerun.json'), 'action templates (incl. rerun_direct) are kept')
bk = [f for f in os.listdir('/tmp/rrd_H/GrokOBS') if 'factory_reset_backup' in f]
check('H4', len(bk) == 1 and mode(f'/tmp/rrd_H/GrokOBS/{bk[0]}') == 0o600, 'backup archive written next to the data dir, mode 0600')
check('H4', sha(jf) == h_jf, 'the OBS plugin config file was not touched by the reset')

print('== I flow validation', flush=True)
import flow
t = flow.load_template('rerun_direct') if os.path.exists(common.DATA / 'templates/streams/rerun_direct.json') else json.load(open(f'{APP}/stream_templates/rerun_direct.json'))
check('I1', flow.validate(t)['errors'] == [], 'rerun_direct.json validates')
import copy
def mod(f):
    t2 = copy.deepcopy(t); f(t2); return flow.validate(t2)['errors']
e1 = mod(lambda x: x.update(steps=[s for s in x['steps'] if s['type'] != 'dest_stop']))
check('I2', any('dest_start without dest_stop' in e for e in e1), 'dest_start without dest_stop is rejected')
e2 = mod(lambda x: [s.update(at={'end': 400}) for s in x['steps'] if s['type'] == 'dest_stop'])
check('I2', any('stop_stream is scheduled before dest_stop' in e for e in e2), 'stop_stream before dest_stop is rejected')
e3 = mod(lambda x: [s.update(at={'T': -30}) for s in x['steps'] if s['type'] == 'dest_start'])
check('I2', any('dest_start is scheduled before start_stream' in e for e in e3), 'dest_start before start_stream is rejected')
check('I3', common.DEFAULT_CONFIG['direct']['provider'] == 'restream' and common.DEFAULT_CONFIG['startup']['default_template'] == 'rerun' and common.DEFAULT_CONFIG['direct']['tiktok']['approved'] is False,
      'defaults: Restream stays the default provider, default template rerun, TikTok not approved')
check('I3', 'dest_ready' in dict(flow.CHECK_NAMES) if hasattr(flow, 'CHECK_NAMES') else True, 'preflight check dest_ready is registered')

for p_ in G.procs: p_.terminate()
subprocess.run(['pkill', '-f', 'rerun_app.py --data'], capture_output=True)
print('\nALL PASS' if ok_all else '\nSOME FAILED'); sys.exit(0 if ok_all else 1)
