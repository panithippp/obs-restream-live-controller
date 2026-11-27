"""Builds a demo state (fake Restream + engine --sim) and takes the v3.5 GUI screenshots into $SHOTS_OUT."""
import sys, os, json, time, subprocess, shutil, re, urllib.request
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run_sim_rs35.py')).read()
head = src.split("print('== 1 migration / registry')")[0]
head = head.replace("D = '/tmp/rrs35'", "D = '/tmp/rrs35shot'")
exec(head)
OUT = os.environ.get('SHOTS_OUT') or os.path.join(__import__('tempfile').gettempdir(), 'rerun_gui35_shots'); os.makedirs(OUT, exist_ok=True)
def shot(name, *steps, crop=None):
    env = dict(os.environ)
    if crop: env['CROP'] = crop
    subprocess.run(['python3', f'{HERE}/gui_shot.py', f'http://127.0.0.1:{EP}/', f'{OUT}/{name}', *steps], env=env, check=True)
admin(op='live', user='u2', on=True); admin(op='enable', user='u2', channel=2002, on=True); admin(op='enable', user='u2', channel=2003, on=True)
# second account connected through the OAuth flow, mapped, NOT active
c, r = req('POST', '/restream/accounts', {'label': 'อลิซ (ช่องของฉัน)', 'client_id': 'client-id-AAAA1111', 'client_secret': fake_restream.CLIENTS['client-id-AAAA1111'][0]})
aid = r['id']
c, cu = req('POST', '/restream/accounts/connect', {'id': aid}); urllib.request.urlopen(cu['url'], timeout=20)
req('POST', '/restream/accounts/mapping', {'id': aid, 'show_id': 'show-u1-0000aaaa-0000', 'channels': {'yt_main': 1001, 'yt_second': 1002, 'fb': 1003}})
time.sleep(5)
nav = lambda t: f"document.querySelector('nav button[data-t=\"{t}\"]').click()"
shot('01_live_status_panel.png', 'sleep:6', nav('live'), 'sleep:6', crop='#rspcard')
shot('02_settings_restream_accounts.png', nav('set'), 'sleep:2', "document.querySelector('#rscard details').open=true", crop='#rscard')
shot('03_settings_mapping_dropdowns.png', nav('set'), 'sleep:2', f"rsMap('{aid}')", 'sleep:3', crop='#rscard')
shot('04_settings_howto.png', nav('set'), 'sleep:2', "document.querySelectorAll('#rscard details details')[0].open=true", crop='#rscard')
# idle: stream off, channels off
admin(op='live', user='u2', on=False)
for ch in (2001, 2002, 2003): admin(op='enable', user='u2', channel=ch, on=False)
time.sleep(8)
shot('05_live_status_panel_idle.png', 'sleep:6', nav('live'), 'sleep:6', crop='#rspcard')
# switch to alice, live: panel for the new active account
req('POST', '/restream/accounts/activate', {'id': aid, 'confirm': 'SWITCH'})
admin(op='live', user='u1', on=True); time.sleep(5)
shot('06_live_status_panel_new_account.png', 'sleep:6', nav('live'), 'sleep:6', crop='#rspcard')
req('POST', '/restream/accounts/activate', {'id': 'current', 'confirm': 'SWITCH'})
stop_engine()
print('shots done')
