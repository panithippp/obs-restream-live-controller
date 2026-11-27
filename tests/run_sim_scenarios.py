import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""Regression sims for the 26-Nov fixes (run in parallel, compressed timeline).
 A auth401_from_start : token 401 from before T, host not refresher -> token_pre recovers via last-resort refresh at once
 B disk_reread        : 401 mid-live with a newer tokens.json on disk -> re-read only, NO refresh
 C late_on_guard      : 401 + last-resort disabled until after vdo_end -> channels_on/links SKIPPED, never PATCH ON after OFF
 E title_revert       : channel-meta title reverts to an old RERUN title at go-live -> verify_titles re-PATCHes + readback
 D flip_back          : a channel flips back ON after StopStream -> recheck turns it OFF, finish waits for clean recheck
 all: in-progress event title wrong -> title_ok False + fixed by PATCH of the existing event (never create)
"""
import sys, os, json, time, subprocess, threading
APP = _R('app'); T = _R('tests')
sys.path.insert(0, APP)
def wj(p, f):
    w = json.load(open(p)); f(w); json.dump(w, open(p, 'w'))
def scenario(name, port, refresher, world_extra, cfg_extra, trigger):
    D = f'/tmp/rrs_{name}'
    subprocess.run(['python3', f'{T}/setup_sim.py', D, '14'], check=True, capture_output=True)
    def c(cfg):
        cfg['api']['port'] = port; cfg['token_refresher'] = refresher; cfg['restream'].update(cfg_extra)
    wj(f'{D}/config.json', c)
    open(f'{D}/webhook_url', 'w').write('')
    import csv
    rows = list(csv.DictReader(open(f'{D}/plan.csv', encoding='utf-8')))
    rows[0].update(title='ทดสอบระบบ', description='ทดสอบระบบ', scroll_text='ทดสอบระบบ', play_limit_s='20', restore_obs='1')
    rows[1]['enabled'] = '0'
    code = subprocess.run(['python3', '-c', f"import sys;sys.path.insert(0,'{APP}');import common,catalog,json;common.set_data_dir('{D}');catalog.save_plan(json.loads(sys.argv[1]))", json.dumps(rows)], capture_output=True)
    w = {'stream': False, 'stream_at': None, 'scene': 'IMAGE with Audio', 'media_at': None,
         'inputs': {'Text (GDI+)': {'text': 'ORIG'}, 'Image': {'file': '/orig.jpg'}, 'Media Source': {'local_file': '/orig.mp4', 'restart_on_activate': True}},
         'channels': {}, 'auth_ok': True, 'event_title': 'RERUN691125 old title'}
    w.update(world_extra); json.dump(w, open(f'{D}/sim_world.json', 'w'))
    out = open(f'/tmp/rrs_{name}.out', 'w')
    p = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, stdout=out, stderr=subprocess.STDOUT)
    time.sleep(3); key = open(f'{D}/api_key').read().strip()
    subprocess.run(['curl', '-s', '-X', 'POST', '-H', f'X-API-Key: {key}', '-d', '{"dry_run":false}', f'localhost:{port}/arm'], capture_output=True)
    t0 = time.time(); fired = set()
    while time.time() - t0 < 170:
        log = open(f'/tmp/rrs_{name}.out').read()
        trigger(D, log, fired)
        if 'DONE' in log: time.sleep(2); break
        time.sleep(0.5)
    p.terminate()
    log = open(f'/tmp/rrs_{name}.out').read()
    calls = [json.loads(l) for l in open(f'{D}/sim_calls.jsonl')] if os.path.exists(f'{D}/sim_calls.jsonl') else []
    return D, log, calls
def tr_none(D, log, fired): pass
def tr_B(D, log, fired):
    if 'FIRE links' in log and 'B' not in fired:
        fired.add('B'); wj(f'{D}/sim_world.json', lambda w: w.update(auth_ok=False, disk_fresh=True))
def tr_C(D, log, fired):
    if 'FIRE vdo_end' in log and 'C' not in fired:
        fired.add('C'); wj(f'{D}/sim_world.json', lambda w: w.update(auth_ok=True))
def tr_D(D, log, fired):
    if 'after StopStream' in log and 'D' not in fired:
        fired.add('D'); wj(f'{D}/sim_world.json', lambda w: w['channels'].setdefault('10000002', {}).update(active=True))
res = {}
def run(*a):
    res[a[0]] = scenario(*a)
ths = [threading.Thread(target=run, args=a) for a in [
    ('A', 18781, False, {'auth_ok': False}, {}, tr_none),
    ('B', 18782, False, {}, {}, tr_B),
    ('C', 18783, False, {'auth_ok': False}, {'last_resort_on_401': False}, tr_C),
    ('D', 18784, False, {}, {}, tr_D),
    ('E', 18785, True, {'revert_meta_on_live': True}, {}, tr_none)]]
[t.start() for t in ths]; [t.join() for t in ths]
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}")
for n in 'ABCDE':
    D, log, calls = res[n]
    pon = [c for c in calls if c.get('call') == 'ChannelPatch' and c.get('active')]
    poff = [c for c in calls if c.get('call') == 'ChannelPatch' and c.get('active') is False]
    print(f'== {n}')
    check(n, 'NIGHT' in log and 'DONE' in log, 'night finished')
    check(n, 'restore OBS sources' in log, 'OBS restored')
    lastoff = max([c.get('t', 0) for c in poff] or [0]); laston = max([c.get('t', 0) for c in pon] or [0])
    if n == 'A':
        check(n, any(c.get('call') == 'TokenRefresh' and c.get('last_resort') for c in calls), 'last-resort refresh used')
        check(n, 'token_pre: token recovered' in log, 'recovered at token_pre (before T)')
        check(n, 'title_ok=False' in log and 'in-progress event title fixed' in log, 'event title detected wrong and fixed')
        check(n, 'LINKS READY' in log, 'links ready')
    if n == 'B':
        check(n, any(c.get('call') == 'TokenReread' for c in calls), 'disk re-read used')
        check(n, not any(c.get('call') == 'TokenRefresh' for c in calls), 'no refresh')
    if n == 'C':
        check(n, 'channels_on: end sequence already due/started -> SKIPPED' in log, 'channels_on skipped')
        check(n, not pon, 'no PATCH active=true at all')
    if n == 'D':
        check(n, 'recheck: channel(s) not OFF' in log and 'recheck: all 3 still OFF' in log, 'flip-back corrected and confirmed')
        il = log.index('recheck: all 3 still OFF'); check(n, log.find('FIRE finish') > il, 'finish after clean recheck')
    if n == 'E':
        check(n, "channel-meta" in log and 're-PATCH' in log, 'reverted channel-meta title detected and re-PATCHed')
        check(n, 'titles readback (channels_on) ok=True' in log, 'titles readback ok after fix')
    if n != 'C':
        check(n, laston < lastoff if pon else False, 'last ON before last OFF')
    open(f'{T}/evidence/sim7_{n}.out', 'w').write(log)
print('ALL PASS' if ok_all else 'SOME FAIL')
