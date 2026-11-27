import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""M: notify-only Telegram + startup auto-arm (27 Nov 2026 / RB-6, RB-8).
 M1 full builtin rerun run (sim, real) with a fake Telegram API: live_started, share text (== share_<code>.txt), VDO,
    channels OFF, ended arrive in order; flip-back warnings arrive as de-duplicated problem alerts; token never logged
 M2 startup auto-arm: only an ENABLED row for TODAY whose start is ahead and status 'loaded' is armed;
    disabled / tomorrow / disarmed / done rows are not
"""
import sys, os, json, time, subprocess, threading, csv, datetime, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
APP = _R('app'); T = _R('tests')
sys.path.insert(0, APP)
import common
ok_all = True
def check(n, c, m):
    global ok_all
    ok_all &= bool(c); print(f"  [{'PASS' if c else 'FAIL'}] {n}: {m}", flush=True)
def wj(p, f):
    w = json.load(open(p)); f(w); json.dump(w, open(p, 'w'))
GOT = []
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        d = urllib.parse.parse_qs(self.rfile.read(int(self.headers['Content-Length'])).decode())
        GOT.append({'path': self.path, 'chat_id': d['chat_id'][0], 'text': d['text'][0], 't': time.time()})
        b = b'{"ok":true,"result":{}}'; self.send_response(200); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        b = json.dumps({'ok': True, 'result': [{'update_id': 1, 'message': {'chat': {'id': 4242, 'type': 'private', 'first_name': 'U'}, 'text': 'hi'}}]}).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)
    def log_message(self, *a): pass
srv = HTTPServer(('127.0.0.1', 18821), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
ENV = dict(os.environ, GROKOBS_TG_API='http://127.0.0.1:18821/bot{}/sendMessage')

print('== M1 telegram events on a full rerun (sim, real)', flush=True)
D = '/tmp/rrt_M1'
subprocess.run(['python3', f'{T}/setup_sim.py', D, '14'], check=True, capture_output=True)
wj(f'{D}/config.json', lambda c: c['api'].update(port=18822))
open(f'{D}/webhook_url', 'w').write('')
open(f'{D}/telegram_token', 'w').write('SIMTOKEN123:abc'); open(f'{D}/telegram_chat_id', 'w').write('777')
rows = list(csv.DictReader(open(f'{D}/plan.csv', encoding='utf-8')))
rows[0].update(title='ทดสอบระบบ', description='ทดสอบระบบ', scroll_text='ทดสอบระบบ', play_limit_s='20', restore_obs='1'); rows[1]['enabled'] = '0'
subprocess.run(['python3', '-c', f"import sys;sys.path.insert(0,'{APP}');import common,catalog,json;common.set_data_dir('{D}');catalog.save_plan(json.loads(sys.argv[1]))", json.dumps(rows)])
json.dump({'stream': False, 'stream_at': None, 'scene': 'IMAGE with Audio', 'media_at': None,
           'inputs': {'Text (GDI+)': {'text': 'ORIG'}, 'Image': {'file': '/orig.jpg'}, 'Media Source': {'local_file': '/orig.mp4', 'restart_on_activate': True}},
           'channels': {}, 'auth_ok': True}, open(f'{D}/sim_world.json', 'w'))
out = open(f'{D}.out', 'w')
p = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, stdout=out, stderr=subprocess.STDOUT, env=ENV)
time.sleep(3); key = open(f'{D}/api_key').read().strip()
subprocess.run(['curl', '-s', '-X', 'POST', '-H', f'X-API-Key: {key}', '-d', '{"dry_run":false}', 'localhost:18822/arm'], capture_output=True)
t0 = time.time(); flipped = False
while time.time() - t0 < 170:
    log = open(f'{D}.out').read()
    if 'after StopStream' in log and not flipped:
        flipped = True; wj(f'{D}/sim_world.json', lambda w: w['channels'].setdefault('10000002', {}).update(active=True))
    if 'DONE' in log: time.sleep(8); break
    time.sleep(0.5)
p.terminate(); time.sleep(0.5)
texts = [g['text'] for g in GOT]
def idx(pred):
    return next((i for i, t in enumerate(texts) if pred(t)), -1)
share = open(f'{D}/nights/691125/share_691125.txt', encoding='utf-8').read().strip() if os.path.exists(f'{D}/nights/691125/share_691125.txt') else None
if share is None:
    import glob
    f = glob.glob(f'{D}/**/share_691125.txt', recursive=True); share = open(f[0], encoding='utf-8').read().strip() if f else ''
i_live, i_share, i_vdo, i_off, i_end = idx(lambda t: t.startswith('🔴 เริ่มไลฟ์แล้ว RERUN691125')), idx(lambda t: t == share), idx(lambda t: t.startswith('▶️')), idx(lambda t: t.startswith('⏹')), idx(lambda t: t.startswith('✅ จบไลฟ์ RERUN691125'))
check('M1', all(g['chat_id'] == '777' and '/botSIMTOKEN123:abc/' in g['path'] for g in GOT) and GOT, f'{len(GOT)} messages to chat 777')
check('M1', -1 not in (i_live, i_share, i_vdo, i_off, i_end) and i_live < i_share and i_live < i_vdo < i_off < i_end, f'order live={i_live} share={i_share} vdo={i_vdo} off={i_off} end={i_end}')
check('M1', i_share >= 0 and 'FACEBOOK' in share and share.count('YOUTUBE') == 2 and share.count('watch?v=') == 3, 'share message is exactly share_691125.txt (description para + FACEBOOK + 2× YOUTUBE + 3 links)')
probs = [t for t in texts if t.startswith('⚠️ ปัญหา')]
check('M1', 1 <= len(probs) <= 3, f'flip-back produced {len(probs)} de-duplicated problem alert(s): {probs[:1]}')
check('M1', len([t for t in texts if t.startswith('🔴')]) == 1, 'live_started sent once')
eng = open(f'{D}/engine.log').read() + open(f'{D}.out').read()
check('M1', 'SIMTOKEN123' not in eng, 'token never appears in logs')
check('M1', not os.listdir(f'{D}/outbox_tg'), 'telegram outbox empty (all delivered)')
check('M1', oct(os.stat(f'{D}/outbox_tg_sent/' + os.listdir(f'{D}/outbox_tg_sent')[0]).st_mode & 0o777) == '0o600', 'sent records 0600')
print('    messages:', [t.split('\n')[0][:50] for t in texts])

print('== M2 startup auto-arm rules', flush=True)
def start(name, port, mutate, prev_status=None):
    D = f'/tmp/rrt_{name}'
    subprocess.run(['python3', f'{T}/setup_sim.py', D, '3600'], check=True, capture_output=True)
    wj(f'{D}/config.json', lambda c: (c['api'].update(port=port), c.update(global_dry_run=True, startup={'auto_arm_on_start': True})))
    open(f'{D}/webhook_url', 'w').write('')
    rows = list(csv.DictReader(open(f'{D}/plan.csv', encoding='utf-8'))); mutate(rows)
    subprocess.run(['python3', '-c', f"import sys;sys.path.insert(0,'{APP}');import common,catalog,json;common.set_data_dir('{D}');catalog.save_plan(json.loads(sys.argv[1]))", json.dumps(rows)])
    if prev_status:   # a state.json from an earlier app start (night loaded, not armed) + engine.json current
        q = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=ENV)
        time.sleep(3); q.terminate(); q.wait()
        code = rows[0]['code']
        sp = f'{D}/nights/{code}/state.json'
        if not os.path.exists(sp):
            import glob; sp = glob.glob(f'{D}/**/{code}/state.json', recursive=True)[0]
        wj(sp, lambda s: s.update(armed=False, status=prev_status))
    out = open(f'{D}.out', 'w')
    p = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, stdout=out, stderr=subprocess.STDOUT, env=ENV)
    time.sleep(3.5); key = open(f'{D}/api_key').read().strip()
    s = json.loads(subprocess.run(['curl', '-s', '-H', f'X-API-Key: {key}', f'localhost:{port}/status'], capture_output=True, text=True).stdout)
    p.terminate(); p.wait()
    n = s['night'] or {}
    return n, open(f'{D}/engine.log').read()
today = datetime.datetime.now(common.BKK).date().isoformat()
tomorrow = (datetime.datetime.now(common.BKK) + datetime.timedelta(days=1)).date().isoformat()
def m_enabled_today(r):
    r[0].update(enabled='1', dry_run='1', date=today, start='23:59:00'); r[1]['enabled'] = '0'
def m_disabled(r):
    r[0].update(enabled='0', dry_run='1', date=today, start='23:59:00'); r[1]['enabled'] = '0'
def m_tomorrow(r):
    r[0].update(enabled='1', dry_run='1', date=tomorrow, start='20:55'); r[1]['enabled'] = '0'
n, lg = start('M2a', 18823, m_enabled_today, prev_status='loaded')
check('M2', n.get('armed') and n.get('status') == 'armed' and 'AUTO-ARM on start' in lg, f"enabled row for today, earlier state 'loaded' -> ARMED (status={n.get('status')})")
n, lg = start('M2b', 18824, m_disabled)
check('M2', not n.get('armed') and 'not armed (plan row disabled' in lg, f"disabled row -> not armed ({n.get('code')} {n.get('status')})")
n, lg = start('M2c', 18825, m_disabled, prev_status='loaded')
check('M2', not n.get('armed'), 'disabled row with earlier state -> not armed')
n, lg = start('M2d', 18826, m_tomorrow)
check('M2', not n.get('armed') and 'is not today' in lg, f"enabled row for tomorrow -> not armed ({n.get('date')})")
n, lg = start('M2e', 18827, m_enabled_today, prev_status='disarmed')
check('M2', not n.get('armed') and n.get('status') == 'disarmed', 'manually disarmed row -> stays disarmed')
n, lg = start('M2f', 18828, m_enabled_today, prev_status='done')
check('M2', not n.get('armed') and n.get('code') != '691125', f"done row -> skipped, not re-armed (loaded {n.get('code')} armed={n.get('armed')})")
print('== M3 chat_id discovery + test message', flush=True)
D = '/tmp/rrt_M3'
subprocess.run(['python3', f'{T}/setup_sim.py', D, '3600'], check=True, capture_output=True)
wj(f'{D}/config.json', lambda c: (c['api'].update(port=18829), c.update(global_dry_run=True)))
open(f'{D}/webhook_url', 'w').write(''); open(f'{D}/telegram_token', 'w').write('SIMTOKEN123:abc')
n0 = len(GOT)
p = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, stdout=open(f'{D}.out', 'w'), stderr=subprocess.STDOUT, env=ENV)
time.sleep(9); p.terminate(); p.wait()
cid = open(f'{D}/telegram_chat_id').read().strip() if os.path.exists(f'{D}/telegram_chat_id') else ''
check('M3', cid == '4242' and oct(os.stat(f'{D}/telegram_chat_id').st_mode & 0o777) == '0o600', f'chat_id discovered and saved 0600 ({cid})')
new = GOT[n0:]
check('M3', len(new) == 1 and new[0]['chat_id'] == '4242' and new[0]['text'].startswith('🧪 ข้อความทดสอบ (ไม่ใช่การไลฟ์)'), f'one Thai test message sent ({len(new)})')
print('ALL PASS' if ok_all else 'SOME FAIL')
