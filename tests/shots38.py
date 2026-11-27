"""v3.8 documentation screenshots for GETTING_STARTED_TH.md ($SHOTS_OUT, default <tmp>/rerun_gui38_shots).
Everything is sample data: a FRESH empty app (no sim) for the first-run screens, a simulated OBS/Restream instance for the rest."""
import sys, os, json, time, subprocess, shutil, glob, urllib.request, urllib.error, zlib, struct
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
sys.path.insert(0, APP)
OUT = os.environ.get('SHOTS_OUT') or os.path.join(__import__('tempfile').gettempdir(), 'rerun_gui38_shots'); os.makedirs(OUT, exist_ok=True)
nav = lambda t: f"document.querySelector('nav button[data-t=\"{t}\"]').click()"
ROOT = '/tmp/demo38'; shutil.rmtree(ROOT, ignore_errors=True)
procs = []

def png(path, w=640, h=360, c=(40, 90, 160)):
    raw = b''.join(b'\x00' + bytes(((x * 255 // w) if k == 0 else (c[k] if y % 40 > 3 else 255)) for x in range(w) for k in range(3)) for y in range(h))
    def ch(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))

class App:
    def __init__(self, data, port, sim, home=None):
        self.D, self.EP, self.sim, self.home = data, port, sim, home
    def start(self):
        a = ['python3', 'rerun_app.py', '--data', self.D] + (['--sim'] if self.sim else []) + ['--port', str(self.EP), 'run']
        self.p = subprocess.Popen(a, cwd=APP, stdout=open(self.D + '.out', 'a'), stderr=subprocess.STDOUT, env=dict(os.environ, **({'HOME': self.home} if self.home else {}))); procs.append(self.p)
        for _ in range(80):
            time.sleep(0.5)
            try:
                if urllib.request.urlopen(f'http://127.0.0.1:{self.EP}/health', timeout=2).status == 200: break
            except Exception: pass
        self.key = open(f'{self.D}/api_key').read().strip()
    def stop(self):
        self.p.terminate(); self.p.wait(10)
    def req(self, method, path, body=None):
        r = urllib.request.Request(f'http://127.0.0.1:{self.EP}{path}', method=method, headers={'Content-Type': 'application/json', 'X-API-Key': self.key}, data=json.dumps(body).encode() if body is not None else None)
        try:
            resp = urllib.request.urlopen(r, timeout=60); data = resp.read(); code = resp.status
        except urllib.error.HTTPError as e:
            data = e.read(); code = e.code
        t = data.decode(); return code, (json.loads(t) if t[:1] in '{[' else t)
    def shot(self, name, *steps, crop=None):
        env = dict(os.environ)
        if crop: env['CROP'] = crop
        subprocess.run(['python3', f'{HERE}/gui_shot.py', f'http://127.0.0.1:{self.EP}/', f'{OUT}/{name}', *steps], env=env, check=True)

def set_cfg(D, **kw):
    p = f'{D}/config.json'; c = json.load(open(p))
    for k, v in kw.items():
        if isinstance(v, dict): c.setdefault(k, {}).update(v)
        else: c[k] = v
    json.dump(c, open(p, 'w'))

try:
    # ------------------------------------------------------------------ A. fresh install, nothing configured
    DA = f'{ROOT}/GrokOBS/app'; os.makedirs(DA)
    subprocess.run(['python3', 'rerun_app.py', '--data', DA, 'init'], cwd=APP, check=True, capture_output=True)
    set_cfg(DA, host_name='my-computer', api={'port': 19010})
    media = f'{ROOT}/Tapes'; os.makedirs(f'{media}/VDO'); os.makedirs(f'{media}/Cover')
    png(f'{media}/Cover/RERUN691031 SAT ตัวอย่างหัวข้อ.png')
    open(f'{media}/VDO/RERUN691031 SAT ตัวอย่างหัวข้อ 1H15M.mp4', 'wb').write(b'0' * 4000)
    A = App(DA, 19010, False, home='/Users/user'); A.start()
    A.shot('01_first_open.png', nav('live'), 'sleep:3')
    A.shot('04_mode_card.png', nav('set'), 'sleep:3', crop='#modecard')
    A.shot('09_tapedb_empty.png', nav('tdb'), 'sleep:3', crop='#tdb')
    import catalog, common
    common.set_data_dir(DA)
    catalog.save_locations([{'priority': '1', 'label': 'External drive (videos)', 'path': f'{media}/VDO', 'host': 'any', 'kind': 'video', 'enabled': '1', 'note': 'example'},
                            {'priority': '1', 'label': 'External drive (covers)', 'path': f'{media}/Cover', 'host': 'any', 'kind': 'cover', 'enabled': '1', 'note': ''}])
    A.shot('05_locations_picker.png', nav('loc'), 'sleep:3', 'fpOpen(0)', 'sleep:3', crop='#loc')
    A.shot('06_ssh_card.png', nav('loc'), 'sleep:2', 'sshToggle()', 'sleep:2', crop='#sshcard')
    A.shot('10_tapedb_new_tape.png', nav('tdb'), 'sleep:2', 'tdbNew()', 'sleep:1', "$('tdb_date').value='2026-10-31';tdbDateChg()", 'sleep:3',
           "$('tdb_topic').value='ตัวอย่างหัวข้อแรกของฉัน';$('tdb_type').value='การสอน';$('tdb_desc').value='เทปบันทึกการสอน \"ตัวอย่างหัวข้อแรกของฉัน\" (ข้อมูลตัวอย่าง)';tdbDirty()", 'sleep:3', crop='#tdb_ed')
    f = {'topic': 'ตัวอย่างหัวข้อแรกของฉัน', 'type': 'การสอน', 'description': 'เทปบันทึกการสอน "ตัวอย่างหัวข้อแรกของฉัน" (ข้อมูลตัวอย่าง)', 'duration': '1H15M',
         'video': f'{media}/VDO/RERUN691031 SAT ตัวอย่างหัวข้อ 1H15M.mp4', 'cover': f'{media}/Cover/RERUN691031 SAT ตัวอย่างหัวข้อ.png'}
    c, d = A.req('POST', '/tapedb/diff', {'code': '691031', 'fields': f}); A.req('POST', '/tapedb/save', {'code': '691031', 'fields': f, 'proposal_hash': d['proposal_hash'], 'base_hash': d['base_hash'], 'confirm': True})
    A.shot('11_text_patterns.png', nav('tpl'), 'sleep:3', crop='#tpl')
    A.shot('15_factory_reset.png', nav('set'), 'sleep:2', "document.getElementById('frcard').open=true;frPlan()", 'sleep:3', crop='#frcard')
    A.stop()

    # ------------------------------------------------------------------ B. Restream accounts (fake Restream) - reuse the v3.5 harness
    src = open(os.path.join(HERE, 'run_sim_rs35.py')).read()
    head = src.split("print('== 1 migration / registry')")[0].replace("D = '/tmp/rrs35'", "D = '/tmp/rrs38rs'")
    g = {'__file__': os.path.join(HERE, 'run_sim_rs35.py'), '__name__': 'rs'}
    exec(head, g)
    D_, EP_, req_, stop_engine = g['D'], g['EP'], g['req'], g['stop_engine']
    def shotB(name, *steps, crop=None):
        env = dict(os.environ)
        if crop: env['CROP'] = crop
        subprocess.run(['python3', f'{HERE}/gui_shot.py', f'http://127.0.0.1:{EP_}/', f'{OUT}/{name}', *steps], env=env, check=True)
    c, r = req_('POST', '/restream/accounts', {'label': 'ช่องของฉัน (ตัวอย่าง)', 'client_id': 'client-id-AAAA1111', 'client_secret': g['fake_restream'].CLIENTS['client-id-AAAA1111'][0]})
    aid = r['id']
    c, cu = req_('POST', '/restream/accounts/connect', {'id': aid}); urllib.request.urlopen(cu['url'], timeout=20)
    time.sleep(3)
    shotB('02_restream_add_account.png', nav('set'), 'sleep:2', "document.querySelector('#rscard details').open=true;document.querySelectorAll('#rscard details details')[0].open=true", crop='#rscard')
    shotB('03_restream_mapping.png', nav('set'), 'sleep:2', f"rsMap('{aid}')", 'sleep:3', crop='#rscard')
    stop_engine()

    # ------------------------------------------------------------------ C. simulated OBS on ANOTHER machine, sample tapes
    DC = f'{ROOT}/sim/GrokOBS/app'
    subprocess.run(['python3', f'{HERE}/setup_sim.py', DC, '75'], check=True, capture_output=True)
    set_cfg(DC, host_name='my-computer', api={'port': 19011}); set_cfg(DC, obs={'probe_wait_s': 2})
    common.set_data_dir(DC)
    import obsprofiles
    obsprofiles.upsert('OBS-PC', '127.0.0.1', 4455, 'x', 'windows'); obsprofiles.set_active('OBS-PC')
    mediaC = DC + '_media'; inbox = f'{ROOT}/OBS_INBOX'; os.makedirs(inbox)
    VID = glob.glob(f'{mediaC}/VDO/*/*.mp4')[0]
    json.dump({'stream': False, 'stream_at': None, 'scene': 'IMAGE with Audio', 'media_at': None, 'inputs': {}, 'channels': {}, 'auth_ok': True, 'obs_view': {}}, open(f'{DC}/sim_world.json', 'w'))
    C = App(DC, 19011, True); C.start()
    C.req('POST', '/obs/mapping', {'cache_obs_path': ''})
    tape = '690320'
    C.shot('07_obs_other_machine.png', nav('loc'), 'sleep:3', f"$('om_tape').value='{tape}';omReach()", 'sleep:6', crop='#obscard')
    C.req('POST', '/obs/mapping', {'drop': {'app_path': inbox, 'obs_path': 'E:\\OBS_INBOX'}})
    w = json.load(open(f'{DC}/sim_world.json')); w['obs_view'] = {'E:/OBS_INBOX': inbox}; json.dump(w, open(f'{DC}/sim_world.json', 'w'))
    C.req('POST', '/obs/copy', {'tape': tape}); time.sleep(4)
    C.shot('08_copied_files.png', nav('loc'), 'sleep:4', crop='#cpcard')
    C.shot('08b_copy_toast.png', nav('loc'), 'sleep:3', "toast('📁 คัดลอกแล้ว: RERUN691031 SAT ตัวอย่างหัวข้อ 1H15M.mp4\\nจาก: External drive (videos)\\nไปที่: E:\\\\OBS_INBOX\\\\video\\nขนาด 1.2 GB · ว่างเหลือ 86.4 GB')", 'sleep:1', crop='#toast')
    C.shot('07b_obs_check_ok_after_copy.png', nav('loc'), 'sleep:3', f"$('om_tape').value='{tape}';omReach();omLoad()", 'sleep:6', crop='#obscard')
    C.shot('12_plan_form.png', nav('plan'), 'sleep:3', crop='#plan')
    C.shot('13_actions_queue.png', nav('flow'), 'sleep:3', crop='#flow')
    C.req('POST', '/action/start_now', {'real': False, 'lead_s': 20}); time.sleep(50)
    C.shot('14_live_dryrun.png', nav('live'), 'sleep:4')
    C.stop()
finally:
    for p in procs:
        if p.poll() is None: p.terminate()
    subprocess.run(['pkill', '-f', 'rerun_app.py --data /tmp/demo38']); subprocess.run(['pkill', '-f', 'rrs38rs'])
print('shots done ->', OUT)
