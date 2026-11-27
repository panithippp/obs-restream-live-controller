"""Demo state (fake SSH server + engine --sim) -> v3.6 GUI screenshots in $SHOTS_OUT."""
import sys, os, json, time
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run_sim_ssh36.py')).read()
head = src.split("try:\n    print('== 1 local folder picker')")[0].replace("D = '/tmp/rrs36'", "D = '/tmp/rrs36shot'").replace("ROOT = '/tmp/rrs36_ssh/home'", "ROOT = '/tmp/rrs36shot_ssh/home'").replace("'/tmp/rrs36_ssh", "'/tmp/rrs36shot_ssh").replace('EP, SP = 18970, 18971', 'EP, SP = 18972, 18973')
exec(head)
OUT = os.environ.get('SHOTS_OUT') or os.path.join(__import__('tempfile').gettempdir(), 'rerun_gui36_shots'); os.makedirs(OUT, exist_ok=True)
def shot(name, *steps, crop=None):
    env = dict(os.environ)
    if crop: env['CROP'] = crop
    subprocess.run(['python3', f'{HERE}/gui_shot.py', f'http://127.0.0.1:{EP}/', f'{OUT}/{name}', *steps], env=env, check=True)
nav = lambda t: f"document.querySelector('nav button[data-t=\"{t}\"]').click()"
try:
    media = D + '_media'
    c, hk = req('POST', '/ssh/hostkey', {'host': '127.0.0.1', 'port': SP}); fp = hk['fingerprints'][0]['fp']
    c, p = req('POST', '/ssh/profiles', {'label': 'NAS ห้องเทป', 'host': '127.0.0.1', 'port': SP, 'user': 'tester', 'mode': 'key', 'password': PW, 'hostkey_token': hk['token'], 'accepted_fp': fp})
    pid = p['id']
    req('POST', '/locations', [{'priority': '1', 'label': 'NAS ssh', 'path': f'ssh://{pid}/videos', 'host': 'any', 'kind': 'video', 'enabled': '1', 'note': 'ที่เก็บผ่าน SSH'},
        {'priority': '2', 'label': 'sim videos', 'path': f'{media}/VDO', 'host': 'any', 'kind': 'video', 'enabled': '1', 'note': ''},
        {'priority': '1', 'label': 'sim covers', 'path': f'{media}/Cover', 'host': 'any', 'kind': 'cover', 'enabled': '1', 'note': ''}])
    shot('01_action_queue_default.png', nav('flow'), 'sleep:3', crop='#fl_queue')
    shot('02_action_settings_editor.png', nav('flow'), 'sleep:2', "flowMode('edit')", 'sleep:3', crop='#fl_edit')
    shot('03_locations_with_pick_buttons.png', nav('loc'), 'sleep:2', crop='#loc')
    shot('04_folder_picker_local.png', nav('loc'), 'sleep:2', "fpOpen(1)", 'sleep:2', crop='#loc')
    shot('05_ssh_menu_add_hostkey.png', nav('loc'), 'sleep:2', 'sshToggle()', 'sleep:2',
         "$('ss_label').value='NAS สำรอง';$('ss_host').value='127.0.0.1';$('ss_port').value='%d';$('ss_user').value='tester'" % SP, 'sshScan()', 'sleep:3', "$('ss_ok').checked=true", crop='#sshcard')
    shot('06_ssh_remote_folder_picker.png', nav('loc'), 'sleep:2', f"sshToggle();sleep=0;sshLoad()", 'sleep:2', f"sshPick('{pid}')", 'sleep:2', "fpLoad('/videos')", 'sleep:2', crop='#loc')
    shot('07_find_tape_remote_needs_fetch.png', nav('loc'), 'sleep:2', "$('findtape').value='690320';findTape()", 'sleep:3', crop='#loc')
    c, j = req('POST', '/ssh/fetch', {'id': pid, 'path': '/videos/' + VF}); time.sleep(3)
    shot('08_find_after_fetch_and_cache.png', nav('loc'), 'sleep:2', "$('findtape').value='690320';findTape();sshToggle()", 'sleep:3', crop='#loc')
    shot('09_ssh_cache_list.png', nav('loc'), 'sleep:2', 'sshToggle()', 'sleep:3', crop='#sshcard')
finally:
    proc.terminate(); proc.wait(10); stop_sshd()
print('shots done')
