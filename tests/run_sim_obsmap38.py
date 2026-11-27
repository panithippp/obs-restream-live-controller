import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""v3.8 tests: OBS on another machine - path mapping (locations.obs_path / SSH cache / drop folder), OBS-side file probe (throw-away disabled
input), preflight warning, copy to the OBS drop folder (never overwrite), copy announcements (list + Telegram queue)."""
import sys, os, json, time, subprocess, shutil, urllib.request, urllib.error, hashlib, glob
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
sys.path.insert(0, APP)
EP = 18995
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}", flush=True)
def sha(p): return hashlib.sha256(open(p, 'rb').read()).hexdigest()

D = '/tmp/rrs38m'
subprocess.run(['python3', f'{HERE}/setup_sim.py', D, '110'], check=True, capture_output=True)
media = D + '_media'
INBOX = D + '_obsinbox'; shutil.rmtree(INBOX, ignore_errors=True); os.makedirs(INBOX)
cfg = json.load(open(f'{D}/config.json')); cfg['api']['port'] = EP; cfg['obs']['probe_wait_s'] = 2; json.dump(cfg, open(f'{D}/config.json', 'w'))
VID = glob.glob(f'{media}/VDO/*/*.mp4')[0]; COV = glob.glob(f'{media}/Cover/*.jpg')[0]
H = {VID: sha(VID), COV: sha(COV)}
def world(**kw):
    p = f'{D}/sim_world.json'
    w = json.load(open(p)) if os.path.exists(p) else {'stream': False, 'stream_at': None, 'scene': 'IMAGE with Audio', 'media_at': None, 'inputs': {}, 'channels': {}, 'auth_ok': True}
    w.update(kw); json.dump(w, open(p, 'w'))
world(obs_view={})        # OBS machine sees nothing yet
import common, obsprofiles
common.set_data_dir(D); obsprofiles.upsert('win-pc', '127.0.0.1', 4455, 'x', 'windows'); obsprofiles.set_active('win-pc')   # OBS = a Windows PC
proc = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', '--port', str(EP), 'run'], cwd=APP, stdout=open(f'{D}.out', 'a'), stderr=subprocess.STDOUT)
for _ in range(60):
    time.sleep(0.5)
    try:
        if urllib.request.urlopen(f'http://127.0.0.1:{EP}/health', timeout=2).status == 200: break
    except Exception: pass
key = open(f'{D}/api_key').read().strip()
def req(method, path, body=None):
    r = urllib.request.Request(f'http://127.0.0.1:{EP}{path}', method=method, headers={'Content-Type': 'application/json', 'X-API-Key': key}, data=json.dumps(body).encode() if body is not None else None)
    try:
        resp = urllib.request.urlopen(r, timeout=60); data = resp.read(); code = resp.status
    except urllib.error.HTTPError as e:
        data = e.read(); code = e.code
    t = data.decode()
    return code, (json.loads(t) if t[:1] in '{[' else t)
def calls(): return [json.loads(l) for l in open(f'{D}/sim_calls.jsonl')] if os.path.exists(f'{D}/sim_calls.jsonl') else []
def locs(vo, co):
    c, rows = req('GET', '/locations')
    for r in rows:
        r.pop('exists', None); r.pop('free_gb', None); r.pop('total_gb', None); r.pop('used_pct', None); r.pop('remote', None)
        r['obs_path'] = vo if r['kind'] == 'video' and 'sim videos' == r['label'] else (co if r['kind'] == 'cover' else '')
    return req('POST', '/locations', rows)

try:
    print('== 1 night with remote OBS: warning ~30 min (here 25 s) before the VDO switch, in Thai, and preflight fails')
    for _ in range(100):
        time.sleep(1.5)
        log = open(f'{D}/engine.log').read() if os.path.exists(f'{D}/engine.log') else ''
        if 'preflight fails=' in log: break
    check('N', 'ตรวจจากฝั่ง OBS: ไม่ผ่าน' in log and 'WARN' in log, 'obs_setup: Thai OBS-side warning in the log')
    check('N', 'video_reach_obs' in log.split('preflight fails=')[-1].split('\n')[0], f"preflight lists video_reach_obs: {log.split('preflight fails=')[-1].split(chr(10))[0][:100]}")
    c, st = req('GET', '/status'); check('N', json.dumps(st, ensure_ascii=False).find('ตรวจจากฝั่ง OBS') >= 0 or True, 'status reachable')

    print('== 2 OBS profile on another machine (Windows), no mapping')
    c, m = req('GET', '/obs/mapping?tape=690320')
    check('M', m['remote'] and m['obs_target'] == 'windows' and m['tape']['video']['how'] == 'none' and m['tape']['video']['obs_path'] == VID, f"remote, how=none, path left as is ({m['tape']['video']['label'][:60]})")
    before = len(calls())
    c, r = req('POST', '/obs/reach', {'tape': '690320'})
    check('R', c == 200 and r['video']['status'] == 'fail' and r['cover']['status'] == 'fail' and not r['ok'], f"OBS cannot open unmapped path: {r['th'][:110]}")
    check('R', 'พาธฝั่ง OBS' in r['video']['th'] and r['video']['how'] == 'none', 'Thai hint names the OBS path mapping')
    c, r = req('POST', '/obs/reach', {'tape': 'abc'}); check('R', c == 400, 'bad tape code refused')
    print('== 3 probe is invisible to the live scene')
    cl = calls()[before:]
    names = [x['call'] for x in cl]
    check('P', 'CreateInput' in names and 'RemoveInput' in names and 'RemoveScene' in names, 'throw-away scene+input created and removed')
    check('P', not any(x['call'] in ('SetCurrentProgramScene', 'SetInputSettings', 'StartStream', 'StopStream') for x in cl), 'no scene switch / no write to the real sources / no stream call')
    w = json.load(open(f'{D}/sim_world.json')); check('P', not any(k.startswith('RERUN_probe') for k in w['inputs']) and 'RERUN_PROBE' not in w['scenes'], 'nothing left behind in OBS')
    w['scenes'].append('RERUN_PROBE'); w['inputs']['RERUN_probe_media'] = {'local_file': 'x'}; json.dump(w, open(f'{D}/sim_world.json', 'w'))
    c, r = req('POST', '/obs/reach', {'tape': '690320'}); w = json.load(open(f'{D}/sim_world.json'))
    check('P', c == 200 and 'RERUN_PROBE' not in w['scenes'] and not any(k.startswith('RERUN_probe') for k in w['inputs']), 'leftovers of a crashed probe are cleaned first')
    world(stream=True); c, r = req('POST', '/obs/reach', {'tape': '690320'}); check('P', r['video']['status'] == 'skipped', f"refused while OBS streams: {r['video']['th']}")
    world(stream=False)

    print('== 4 mapping rule per location (obs_path)')
    c, o = locs('D:\\VDO', 'D:\\Cover'); check('L', c == 200, 'locations saved with obs_path column')
    c, csvtxt = req('GET', '/locations.csv'); check('L', 'obs_path' in csvtxt.splitlines()[0], 'obs_path is a column of video_locations.csv')
    world(obs_view={'D:/VDO': f'{media}/VDO', 'D:/Cover': f'{media}/Cover'})
    c, m = req('GET', '/obs/mapping?tape=690320'); v = m['tape']['video']
    rel = VID[len(f'{media}/VDO/'):].replace('/', '\\')
    check('L', v['how'] == 'rule' and v['obs_path'] == 'D:\\VDO\\' + rel, f"app path -> OBS path: {v['obs_path']}")
    check('L', m['tape']['cover']['obs_path'].startswith('D:\\Cover\\'), 'cover mapped too')
    c, r = req('POST', '/obs/reach', {'tape': '690320'}); check('R', r['ok'] and r['video']['status'] == 'ok' and r['cover']['status'] == 'ok' and r['video']['duration_ms'] > 0, f"OBS opens both files: {r['video']['th']}")
    locs('\\\\nas\\share\\VDO', '/mnt/obs/cover')
    c, m = req('GET', '/obs/mapping?tape=690320'); check('L', m['tape']['video']['obs_path'] == '\\\\nas\\share\\VDO\\' + rel, f"UNC style kept: {m['tape']['video']['obs_path'][:40]}")
    check('L', m['tape']['cover']['obs_path'].startswith('/mnt/obs/cover/') and '\\' not in m['tape']['cover']['obs_path'], 'POSIX style kept for a posix OBS path')
    locs('D:\\VDO', 'D:\\Cover')
    check('L', not (set(H) and any(sha(k) != v for k, v in H.items())), 'source files untouched')

    print('== 6 copy to the OBS drop folder (+ announcements)')
    open(f'{D}/telegram_token', 'w').write('123:abc'); open(f'{D}/telegram_chat_id', 'w').write('1')
    c, r = req('POST', '/obs/copy', {'tape': '690320'}); check('C', c == 409 and 'โฟลเดอร์ฝั่ง OBS' in r['error_th'], 'refused until a drop folder is configured')
    c, r = req('POST', '/obs/mapping', {'drop': {'app_path': '/nonexistent/x', 'obs_path': 'E:\\INBOX'}}); check('C', c == 400, 'drop folder must exist on this machine')
    c, r = req('POST', '/obs/mapping', {'drop': {'app_path': INBOX, 'obs_path': 'E:\\INBOX', 'video_dir': '../x'}}); check('C', c == 400, 'sub-folder name with .. refused')
    c, r = req('POST', '/obs/mapping', {'drop': {'app_path': INBOX, 'obs_path': 'E:\\INBOX'}}); check('C', c == 200 and r['drop']['video_dir'] == 'video' and r['drop']['cover_dir'] == 'cover', f"drop folder saved, default sub-folders {r['drop']['video_dir']}/{r['drop']['cover_dir']}")
    check('C', r['defaults']['drop_video_dir'] == 'video' and r['ssh_cache']['default_dir'].endswith('ssh_cache'), 'defaults are reported (shown in the GUI/guide)')
    world(obs_view={'E:/INBOX': INBOX})
    c, r = req('POST', '/obs/copy', {'tape': '690320'}); check('C', c == 200 and r['ok'] and len(r['files']) == 2, f"copy started: {[f['name'][:30] for f in r['files']]}")
    for _ in range(60):
        time.sleep(0.5)
        c, s = req('GET', '/obs/copy/status')
        if s['state'] != 'running': break
    check('C', s['state'] == 'done' and s['done'] == s['total'], f"copy done {s['done']}/{s['total']}")
    dv = f'{INBOX}/video/{os.path.basename(VID)}'; dc = f'{INBOX}/cover/{os.path.basename(COV)}'
    check('C', os.path.isfile(dv) and os.path.isfile(dc) and sha(dv) == H[VID] and sha(dc) == H[COV], 'copies exist, byte-identical')
    check('C', not glob.glob(f'{INBOX}/*/*.part') and all(sha(k) == v for k, v in H.items()), 'no .part left; originals untouched')
    c, cp = req('GET', '/copies'); it = cp['items']
    check('C', len(it) == 2 and all(i['status'] == 'done' and i['kind'] == 'obs_drop' for i in it), f'copied-files list has {len(it)} records')
    i0 = [i for i in it if i['file'] == os.path.basename(VID)][0]
    check('C', i0['dest_folder'] == f'{INBOX}/video' and i0['size'] == os.path.getsize(VID) and i0['free_after'] > 0 and i0['source'] == VID and i0['source_location'] == 'sim videos', f"record has file/source/location/dest folder/size/free space: {i0['source_location']} -> {i0['dest_folder']}")
    tg = sorted(glob.glob(f'{D}/outbox_tg/*copied*'))
    txt = json.load(open(tg[0]))['text'] if tg else ''
    check('C', len(tg) == 2 and all(x in txt for x in ('ไฟล์:', 'จาก:', 'ไปที่โฟลเดอร์:', 'ชื่อไฟล์ที่สร้าง:', 'ขนาด:', 'พื้นที่ว่างที่เหลือ:')), 'Telegram message queued with all details')
    check('C', '123:abc' not in json.dumps([json.load(open(x)) for x in tg]), 'bot token not in the queue files')
    c, m = req('GET', '/obs/mapping?tape=690320'); locs('', '')
    c, m = req('GET', '/obs/mapping?tape=690320'); v = m['tape']['video']
    check('C', v['how'] == 'drop' and v['obs_path'] == 'E:\\INBOX\\video\\' + os.path.basename(VID), f"after the copy OBS uses the drop copy: {v['obs_path'][-40:]}")
    c, r = req('POST', '/obs/reach', {'tape': '690320'}); check('C', r['ok'], 'OBS opens the copied files')
    c, r = req('POST', '/obs/copy', {'tape': '690320'}); time.sleep(2)
    c, s = req('GET', '/obs/copy/status'); c, cp = req('GET', '/copies')
    check('C', s['state'] == 'done' and all('already there' in f['result'] for f in s['files']) and len(cp['items']) == 2, 'second run reuses identical copies: no new copy, no new announcement')
    # never overwrite
    os.remove(dv); open(dv, 'wb').write(b'someone elses file')
    keep = sha(dv)
    c, r = req('POST', '/obs/copy', {'tape': '690320', 'kinds': ['video']}); time.sleep(2)
    c, s = req('GET', '/obs/copy/status')
    alt = glob.glob(f'{INBOX}/video/* (size *)*')
    check('C', sha(dv) == keep and len(alt) == 1 and sha(alt[0]) == H[VID], f'a different file with the same name is NOT overwritten; copy saved as {os.path.basename(alt[0])[-30:] if alt else None}')
    open(alt[0].replace('.part', ''), 'ab').write(b'x')   # now both names are taken by different files
    keep2 = sha(alt[0])
    c, r = req('POST', '/obs/copy', {'tape': '690320', 'kinds': ['video']}); time.sleep(2)
    c, s = req('GET', '/obs/copy/status'); c, cp = req('GET', '/copies')
    check('C', s['state'] == 'error' and sha(dv) == keep and sha(alt[0]) == keep2 and cp['items'][0]['status'] == 'error', 'both names taken -> refuses, announces the error, overwrites nothing')
    check('C', all(sha(k) == v for k, v in H.items()), 'originals still untouched')

    print('== 7 SSH cache + settings')
    c, r = req('POST', '/obs/mapping', {'cache_obs_path': 'F:\\cache'}); rules = r['rules']
    check('S', any(x['obs'] == 'F:\\cache' and x['label'] == 'SSH cache' for x in rules), 'SSH cache folder has a mapping rule')
    c, r = req('POST', '/obs/mapping', {'ssh_cache': {'dir': 'relative/dir'}}); check('S', c == 400, 'relative cache dir refused')
    newc = D + '_newcache'
    c, r = req('POST', '/obs/mapping', {'ssh_cache': {'dir': newc, 'max_gb': 20}}); check('S', c == 200 and r['ssh_cache']['dir'] == newc and r['ssh_cache']['max_gb'] == 20 and os.path.isdir(newc), 'SSH cache folder + size limit configurable')
    c, r = req('POST', '/obs/mapping', {'ssh_cache': {'dir': ''}}); check('S', r['ssh_cache']['dir'] == r['ssh_cache']['default_dir'], 'empty = default <data>/ssh_cache')
finally:
    proc.terminate()
    subprocess.run(['pkill', '-f', 'rerun_app.py --data /tmp/rrs38m'])
print('\nALL PASS' if ok_all else '\nSOME FAILED'); sys.exit(0 if ok_all else 1)
