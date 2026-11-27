import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""Sims for stream templates / scenes / schedules / startup (26 Nov 2026).
 F1 generic template end-to-end, DRY-RUN       -> every step logs DRY, zero OBS/Restream write calls
 F2 generic template end-to-end, REAL vs sim   -> correct order: ON after StartStream, OFF confirmed before StopStream, record, restore
 G  scene editor: create/duplicate + apply dry (no writes) + apply real (CreateScene/CreateInput; Windows text kind)
 H  rerun template timeline == builtin engine timeline (default timing)
 I  template validation rejects unsafe templates; schedule expansion; startup auto-arm (global dry-run -> logs only)
"""
import sys, os, json, time, subprocess, copy, csv, datetime, shutil
APP = _R('app'); T = _R('tests')
sys.path.insert(0, APP)
import common
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}", flush=True)
def wj(p, f):
    w = json.load(open(p)); f(w); json.dump(w, open(p, 'w'))
def curl(port, key, method, path, body=None):
    a = ['curl', '-s', '-X', method, '-H', f'X-API-Key: {key}', f'http://127.0.0.1:{port}{path}']
    if body is not None:
        a[4:4] = ['-H', 'Content-Type: application/json', '--data-binary', json.dumps(body, ensure_ascii=False)]
    r = subprocess.run(a, capture_output=True, text=True).stdout
    try:
        return json.loads(r)
    except Exception:
        return r

FAST = {"title": "fast generic (sim)", "engine": "flow", "steps": [
  {"id": "token", "type": "token_check", "at": {"T": -20}, "params": {}},
  {"id": "backup", "type": "backup_obs", "at": {"T": -15}, "params": {"sources": ["Media Source", "Text (GDI+)", "Image"]}},
  {"id": "cover", "type": "set_image_source", "at": {"T": -15}, "params": {"source": "Image", "file": "{cover}"}},
  {"id": "text", "type": "set_text_source", "at": {"T": -15}, "params": {"source": "Text (GDI+)", "text": "{scroll_text}", "trailing_spaces": 3}},
  {"id": "media", "type": "set_media_source", "at": {"T": -15}, "params": {"source": "Media Source", "file": "{video}"}},
  {"id": "titles", "type": "set_title_desc", "at": {"T": -15}, "params": {"title": "{title}", "description": "{description}"}},
  {"id": "preflight", "type": "check", "at": {"T": -10}, "params": {"checks": ["obs_reachable", "obs_idle", "channels_all_off"], "on_fail": "stop"}},
  {"id": "go_live", "type": "start_stream", "at": {"T": 0}, "params": {"scene": "IMAGE with Audio"}},
  {"id": "rec_on", "type": "start_record", "at": {"after": "go_live", "offset": 0}, "params": {}},
  {"id": "on", "type": "channels_on", "at": {"T": 0}, "params": {"wait_signal_s": 15}},
  {"id": "share", "type": "collect_links", "at": {"T": 5}, "params": {"giveup_s": 40}},
  {"id": "play", "type": "switch_scene", "at": {"T": 12}, "params": {"scene": "VDO", "start_media": "Media Source", "play_limit_s": 8}},
  {"id": "back", "type": "wait_media_end", "at": {"end": 0}, "params": {"source": "Media Source", "then_scene": "IMAGE with Audio"}},
  {"id": "off", "type": "channels_off", "at": {"end": 4}, "params": {}},
  {"id": "stop", "type": "stop_stream", "at": {"end": 8}, "params": {}},
  {"id": "rec_off", "type": "stop_record", "at": {"after": "stop", "offset": 1}, "params": {}},
  {"id": "recheck", "type": "recheck_off", "at": {"after": "stop", "offset": 3}, "params": {}},
  {"id": "restore", "type": "restore_obs", "at": {"after": "recheck", "offset": 1}, "params": {}},
  {"id": "bye", "type": "notify", "at": {"after": "restore", "offset": 0}, "params": {"message": "จบ {title}"}}]}

def setup(name, port, lead=30, dry='0', template='gen_fast', extra_cfg=None):
    D = f'/tmp/rrf_{name}'
    subprocess.run(['python3', f'{T}/setup_sim.py', D, str(lead)], check=True, capture_output=True)
    def c(cfg):
        cfg['api']['port'] = port
        for k, v in (extra_cfg or {}).items():
            cfg[k] = v
    wj(f'{D}/config.json', c)
    open(f'{D}/webhook_url', 'w').write('')
    common.set_data_dir(D)
    import catalog, flow
    os.makedirs(f'{D}/templates/streams', exist_ok=True)
    json.dump(dict(FAST, name='gen_fast'), open(f'{D}/templates/streams/gen_fast.json', 'w'), ensure_ascii=False)
    rows = catalog.load_plan()
    rows[0].update(template=template, code=f'GEN{name}', title='ทดสอบแม่แบบ {code}', description='ทดสอบ', scroll_text='ข้อความวิ่ง {date}',
                   dry_run=dry, enabled='1', tape_code='690320')
    rows[1]['enabled'] = '0'
    catalog.save_plan(rows)
    w = {'stream': False, 'stream_at': None, 'scene': 'IMAGE with Audio', 'media_at': None,
         'inputs': {'Text (GDI+)': {'text': 'ORIG'}, 'Image': {'file': '/orig.jpg'}, 'Media Source': {'local_file': '/orig.mp4'}},
         'channels': {}, 'auth_ok': True}
    json.dump(w, open(f'{D}/sim_world.json', 'w'))
    return D

def run_engine(D, port, until='DONE', timeout=150, arm=True):
    out = open(f'{D}.out', 'w')
    p = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, stdout=out, stderr=subprocess.STDOUT)
    time.sleep(3); key = open(f'{D}/api_key').read().strip()
    if arm:
        curl(port, key, 'POST', '/arm', {})
    t0 = time.time()
    while time.time() - t0 < timeout:
        if until in open(f'{D}.out').read():
            time.sleep(2); break
        time.sleep(0.5)
    return p, key

def calls(D):
    p = f'{D}/sim_calls.jsonl'
    return [json.loads(l) for l in open(p)] if os.path.exists(p) else []

import threading
res = {}
DIRS = {}
def F(name, port, dry):
    D = DIRS[name]
    p, key = run_engine(D, port, until=' DONE')
    st = curl(port, key, 'GET', '/status')
    p.terminate(); time.sleep(0.5)
    res[name] = (D, open(f'{D}.out').read(), calls(D), st)
DIRS['F1'] = setup('F1', 18801, dry='1'); DIRS['F2'] = setup('F2', 18802, dry='0')
th = [threading.Thread(target=F, args=a) for a in (('F1', 18801, '1'), ('F2', 18802, '0'))]
[t.start() for t in th]

# ---- H (no engine needed)
print('== H rerun template timeline == builtin', flush=True)
import engine as EN, flow
common.set_data_dir('/tmp/rrf_H'); shutil.rmtree('/tmp/rrf_H', ignore_errors=True); os.makedirs('/tmp/rrf_H')
class FakeSelf: tm = common.DEFAULT_CONFIG['timing']
st = {'T': 0.0, 't_end': 3900.0, 'steps': {s: {'due': None} for s in EN.STEPS}}
st['steps']['stopstream']['at_ts'] = None
EN.Engine.compute_dues(FakeSelf(), st)
builtin = {k: v['due'] for k, v in st['steps'].items()}
tl, end = flow.nominal_times(flow.load_template('rerun'), media_s=3600)  # end = T+300+3600 = 3900, same as builtin t_end
m = {'obs_setup': 'obs_setup_media'}
diff = {k: (builtin[k], tl.get(m.get(k, k))) for k in EN.STEPS if builtin[k] != tl.get(m.get(k, k))}
check('H', not diff, f'all 15 builtin steps have the same offset in rerun.json (diff={diff})')
check('H', flow.validate(flow.load_template('rerun'))['errors'] == [], 'rerun.json validates')
check('H', flow.load_template('rerun').get('engine') == 'builtin', 'rerun nights keep running on the proven builtin engine')

# ---- I validation + schedules
print('== I validation / schedules / startup', flush=True)
bad = copy.deepcopy(FAST); [s.update(at={'end': 2}) for s in bad['steps'] if s['id'] == 'stop']
check('I', any('before channels_off' in e for e in flow.validate(bad)['errors']), 'stop_stream before channels_off is rejected')
bad2 = copy.deepcopy(FAST); bad2['steps'] = [s for s in bad2['steps'] if s['id'] != 'off']
check('I', any('channels_off' in e for e in flow.validate(bad2)['errors']), 'channels_on/stop_stream without channels_off is rejected')
bad3 = copy.deepcopy(FAST); bad3['steps'][0]['at'] = {'after': 'nope'}
check('I', any('unknown step' in e for e in flow.validate(bad3)['errors']), 'unknown after-reference is rejected')
bad4 = copy.deepcopy(FAST); [s.update(at={'T': -30}) for s in bad4['steps'] if s['id'] == 'off']
check('I', any('channels_off is scheduled before channels_on' in e for e in flow.validate(bad4)['errors']), 'channels_off before channels_on is rejected')
import schedules
schedules.save([{'id': 'W1', 'name': 'จันทร์-ศุกร์', 'template': 'generic_live', 'enabled': True, 'dry_run': True, 'start': '07:00',
                 'repeat': {'type': 'weekly', 'days': [0, 4]}, 'values': {'title': 'ไลฟ์เช้า {date}'}},
                {'id': 'O1', 'name': 'ครั้งเดียว', 'template': 'generic_live', 'enabled': False, 'start': '09:30', 'date': '2026-12-03', 'values': {'title': 'x'}}])
rows = schedules.expand(14, datetime.date(2026, 11, 26))
wd = sorted({datetime.date.fromisoformat(r['date']).weekday() for r in rows if r['schedule_id'] == 'W1'})
check('I', wd == [0, 4] and len([r for r in rows if r['schedule_id'] == 'W1']) == 4, f'weekly Mon+Fri over 14 days -> 4 runs {[r["code"] for r in rows if r["schedule_id"]=="W1"]}')
check('I', [r['code'] for r in rows if r['schedule_id'] == 'O1'] == ['O1-691203'], 'one-off run expanded with code O1-691203')
check('I', schedules.validate({'id': 'R1', 'template': 'rerun', 'start': '20:55', 'repeat': {'type': 'daily'}, 'values': {}}) != [], 'rerun schedule without tape_code rejected')

# startup auto-arm, global dry-run on: armed but logs only
D = setup('I1', 18803, lead=25, dry='0', template='gen_fast', extra_cfg={'global_dry_run': True})
p, key = run_engine(D, 18803, until='FIRE go_live', timeout=60, arm=False)
log = open(f'{D}.out').read(); p.terminate()
check('I', 'STARTUP default_template=rerun auto_arm_on_start=True' in log and 'armed=True' in log, 'startup auto-armed the next enabled run without a manual arm')
check('I', 'DRY-RUN: would' in log and not [c for c in calls(D) if c['call'] in ('StartStream', 'ChannelPatch', 'SetInputSettings', 'StopStream')],
      'global_dry_run=true -> auto-armed run only logs (no OBS/Restream writes)')
D = setup('I2', 18804, lead=200, dry='1', extra_cfg={'startup': {'default_template': 'rerun', 'auto_arm_on_start': False, 'auto_schedule_from_plan': True}})
p, key = run_engine(D, 18804, until='engine start', timeout=15, arm=False); time.sleep(2)
log = open(f'{D}.out').read(); p.terminate()
check('I', 'auto_arm_on_start=False' in log and 'armed=False' in log, 'auto_arm_on_start=false -> loaded but not armed')

# ---- G scenes
print('== G scene editor', flush=True)
D = setup('G', 18805, lead=3000)
p, key = run_engine(D, 18805, until='engine start', timeout=15, arm=False)
sd = {'name': 'TALK', 'sources': [{'name': 'Talk BG', 'kind': 'image', 'settings': {'file': '{cover}'}, 'transform': {'positionX': 0, 'positionY': 0}},
                                  {'name': 'Talk Text', 'kind': 'text', 'settings': {'text': 'สวัสดี {code}'}},
                                  {'name': 'Talk Web', 'kind': 'browser', 'settings': {'url': 'https://example.com', 'width': 1920, 'height': 1080}},
                                  {'name': 'Media Source', 'kind': 'media', 'settings': {'local_file': '{video}'}}]}
r1 = curl(18805, key, 'POST', '/scenes', sd)
r2 = curl(18805, key, 'POST', '/scenes/duplicate', {'name': 'TALK', 'new_name': 'TALK2'})
r3 = curl(18805, key, 'POST', '/scenes', {'name': 'BAD', 'sources': [{'name': 'x', 'kind': 'nope'}]})
check('G', r1.get('ok') and 'TALK2' in r2.get('scenes', []) and not r3.get('ok'), 'create + duplicate ok, invalid kind rejected')
n0 = len(calls(D))
wj(f'{D}/config.json', lambda c: c.update(global_dry_run=True))   # API reads cfg at start: dry by request flag instead
dry = curl(18805, key, 'POST', '/scenes/apply', {'name': 'TALK', 'real': False})
check('G', dry.get('ok') and dry.get('dry') and len([c for c in calls(D)[n0:] if c['call'] in ('CreateScene', 'CreateInput', 'SetInputSettings')]) == 0,
      f"dry apply logs only: {[x.get('request') for x in dry.get('requests', [])]}")
real = curl(18805, key, 'POST', '/scenes/apply', {'name': 'TALK', 'real': True})
cs = [c['call'] for c in calls(D)[n0:]]
check('G', real.get('ok') and not real.get('dry') and 'CreateScene' in cs and cs.count('CreateInput') == 3 and 'SetInputSettings' in cs,
      f'real apply (sim OBS): {cs}')
again = curl(18805, key, 'POST', '/scenes/apply', {'name': 'TALK', 'real': True})
check('G', 'CreateScene' not in [x.get('request') for x in again.get('requests', [])], 'second apply updates (no duplicate CreateScene/CreateInput)')
curl(18805, key, 'POST', '/obs/profiles', {'name': 'OBS-PC', 'host': '127.0.0.1', 'port': 4456, 'password': 'x', 'path_host': 'windows'})
curl(18805, key, 'POST', '/obs/profiles/active', {'name': 'OBS-PC'})
curl(18805, key, 'POST', '/scenes', {'name': 'WIN', 'sources': [{'name': 'Win Text', 'kind': 'text', 'settings': {'text': 'x'}}]})
win = curl(18805, key, 'POST', '/scenes/apply', {'name': 'WIN', 'real': False})
kinds = [x['data'].get('inputKind') for x in win.get('requests', []) if x.get('request') == 'CreateInput']
check('G', 'text_gdiplus_v3' in kinds and win.get('obs_kind') == 'windows', f'OBS-PC (Windows) profile -> GDI+ text kind {kinds}')
p.terminate()
os.makedirs(f'{T}/evidence', exist_ok=True); open(f'{T}/evidence/sim_flow_G_scene.json', 'w').write(json.dumps({'dry': dry, 'real': real, 'windows': win}, ensure_ascii=False, indent=1))

[t.join() for t in th]
for name in ('F1', 'F2'):
    D, log, cl, st = res[name]
    print(f'== {name} generic template end-to-end ({"DRY" if name == "F1" else "REAL vs simulator"})', flush=True)
    check(name, f'RUN GEN{name} (gen_fast) DONE' in log, 'run finished')
    n = json.load(open(f'{D}/nights/GEN{name}/state.json'))
    stat = {k: v['status'] for k, v in n['steps'].items()}
    check(name, all(v == 'done' for v in stat.values()), f'all 19 steps done {stat if any(v != "done" for v in stat.values()) else ""}')
    writes = [c for c in cl if c['call'] in ('StartStream', 'StopStream', 'ChannelPatch', 'SetInputSettings', 'StartRecord', 'StopRecord', 'SetCurrentProgramScene', 'EventPatch', 'ChannelMeta')]
    if name == 'F1':
        check(name, not writes, f'dry-run: zero write calls ({len(writes)})')
        check(name, log.count('DRY-RUN: would') >= 12, f"{log.count('DRY-RUN: would')} DRY log lines")
    else:
        seq = [c['call'] + ('_ON' if c.get('active') else '_OFF' if c['call'] == 'ChannelPatch' else '') for c in writes]
        i = lambda x: seq.index(x) if x in seq else -1
        ri = lambda x: len(seq) - 1 - seq[::-1].index(x) if x in seq else -1
        check(name, i('StartStream') >= 0 and i('ChannelPatch_ON') > i('StartStream'), 'channels ON after StartStream')
        check(name, ri('ChannelPatch_ON') < i('ChannelPatch_OFF') < i('StopStream'), 'last ON < first OFF < StopStream')
        check(name, i('StartRecord') > i('StartStream') and i('StopRecord') > i('StopStream'), 'record started/stopped')
        check(name, 'LINKS READY' in log and 'GEN' in open(f'{D}/share_GENF2.txt').read() if os.path.exists(f'{D}/share_GENF2.txt') else False, 'links collected, share text written')
        w = json.load(open(f'{D}/sim_world.json'))
        check(name, w['inputs']['Text (GDI+)']['text'] == 'ORIG' and w['inputs']['Image']['file'] == '/orig.jpg', 'OBS sources restored at the end')
        check(name, all(c.get('active') is False for c in w['channels'].values()) and not w['stream'], 'world: all channels OFF, stream stopped')
        check(name, 'ทดสอบแม่แบบ GENF2' in json.dumps(n['resolved'], ensure_ascii=False), 'variables expanded in title ({code})')
    open(f'{T}/evidence/sim_flow_{name}.out', 'w').write(log)
print('ALL PASS' if ok_all else 'SOME FAIL')
