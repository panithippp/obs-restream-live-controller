"""v3.9 documentation screenshots for the OBS-direct mode ($SHOTS_OUT, default <tmp>/rerun_gui39_shots). Sample data only: simulated OBS (Aitum
world) + fake YouTube / Facebook servers. Reuses the Scn harness of run_sim_direct39.py (everything before its scenario table)."""
import sys, os, json, time, subprocess, threading
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
OUT = os.environ.get('SHOTS_OUT') or os.path.join(__import__('tempfile').gettempdir(), 'rerun_gui39_shots'); os.makedirs(OUT, exist_ok=True)
nav = lambda t: f"document.querySelector('nav button[data-t=\"{t}\"]').click()"
path = os.path.join(HERE, 'run_sim_direct39.py')
src = open(path, encoding='utf-8').read().split("S = {")[0]
g = {'__file__': path, '__name__': 'harness'}
import io, contextlib
with contextlib.redirect_stdout(io.StringIO()):
    exec(src, g)
Scn, YT_D, FB_D, TT_D, mk = g['Scn'], g['YT_D'], g['FB_D'], g['TT_D'], g['mk_world_targets']
subprocess.run(['pkill', '-f', 'tests/fake_youtube.py|tests/fake_facebook.py'], capture_output=True); time.sleep(0.5)
s = Scn('SHOT', 3, [dict(YT_D, label='YouTube ช่องหลัก'), dict(FB_D, label='Facebook เพจ'), dict(TT_D, label='TikTok')], 'aitum', mk('YT', 'FB', 'TT'), tiktok=True, lead=60)
s.fakes(); s.setup(); s.ingest()
p = subprocess.Popen(['python3', 'rerun_app.py', '--data', s.D, '--sim', 'run'], cwd=APP, stdout=open(s.D + '.out', 'w'), stderr=subprocess.STDOUT)
def shot(name, *steps, crop=None):
    env = dict(os.environ)
    if crop: env['CROP'] = crop
    subprocess.run(['python3', f'{HERE}/gui_shot.py', f'http://127.0.0.1:{s.port}/', f'{OUT}/{name}', *steps], env=env, check=True)
try:
    time.sleep(4); s.key = open(f'{s.D}/api_key').read().strip()
    s.api('POST', '/arm', {})
    shot('01_direct_settings.png', nav('set'), 'sleep:3', crop='#dircfg')
    shot('02_direct_ready.png', nav('set'), 'sleep:2', 'dirReady()', 'sleep:5', crop='#dircfg')
    shot('03_tiktok_prep.png', nav('set'), 'sleep:2', 'tkPrep()', 'sleep:3', crop='#pc_tk')
    shot('04_live_destinations.png', nav('live'), 'sleep:2')           # before the live (card appears because the night has dest_* steps)
    t0 = time.time()
    while time.time() - t0 < 140 and not ('dest_start {' in open(s.D + '.out').read()): time.sleep(1)
    time.sleep(6)
    shot('05_live_destinations_on_air.png', nav('live'), 'sleep:3', crop='#dircard')
    shot('06_live_tab.png', nav('live'), 'sleep:3')
finally:
    s.stop_ing = True; p.terminate(); time.sleep(1)
    for q in s.procs: q.terminate()
    subprocess.run(['pkill', '-f', 'rerun_app.py --data'], capture_output=True)
print('screenshots in', OUT, sorted(os.listdir(OUT)))
