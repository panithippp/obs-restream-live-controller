import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""L: OBS host single-controller lock (v3.2).
 L1 two processes contend: holder (obslock run = old-system wrapper) vs second -> second refused (exit 3, Thai msg)
 L2 stale recovery: dead pid / expired lease are taken over; fresh foreign lease is refused
 L3 force release: fresh lease needs FORCE, stale needs RELEASE
 L4 in-process serialization: 6 threads writing through LockedOBS never overlap; reads need no lease
 L5 app vs old system: while old-system holds, GUI/API writes -> 409 Thai with holder; reads (/status, /obs/test, screenshot) OK
 L6 app live session: start_now real -> engine holds lock; manual obs_setup refused (own live); old-system refused;
    app killed -> stale lease recovered by old-system
 L7 dry-run app never takes the lock; /obs/lock/release API (RELEASE/FORCE)
"""
import sys, os, json, time, subprocess, threading, signal, socket
sys.argv = [sys.argv[0]]
exec(open(_R('tests', 'run_sim_flow.py')).read().split('import threading')[0])
import obslock
OL = f'{APP}/obslock.py'

def cli(ld, *a, wait=True):
    env = dict(os.environ, GROKOBS_LOCK_DIR=ld)
    if wait:
        r = subprocess.run(['python3', OL, *a], capture_output=True, text=True, env=env)
        return r.returncode, (r.stdout + r.stderr)
    return subprocess.Popen(['python3', OL, *a], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

# ---------------- L1..L3 pure lock
print('== L1 two processes contend', flush=True)
LD = '/tmp/rrl_locks'; shutil.rmtree(LD, ignore_errors=True); os.environ['GROKOBS_LOCK_DIR'] = LD
h = cli(LD, 'run', '--owner', 'old-system:live_691199.py', '--purpose', 'RERUN691199 live', '--ttl', '20', '--', 'sleep', '6', wait=False)
time.sleep(1)
rc, o = cli(LD, 'acquire', '--owner', 'rerun-app@other', '--purpose', 'manual obs_setup')
check('L1', rc == 3 and 'old-system:live_691199.py' in o, f'second process refused while first holds (rc={rc})')
rc2, o2 = cli(LD, 'run', '--owner', 'old-system:set691199.py', '--', 'true')
check('L1', rc2 == 3 and 'กำลังถูกควบคุมโดย' in o2, 'second wrapped script refused with Thai message: ' + o2.strip()[:150])
st = obslock.status('localhost', 4455)
check('L1', st['held'] and st['owner'] == 'old-system:live_691199.py' and st['key'] == '127.0.0.1_4455', 'status shows holder; localhost == 127.0.0.1')
h.wait(15)
check('L1', not obslock.status('127.0.0.1', 4455)['held'], 'holder released lease when its command ended')
rc, o = cli(LD, 'run', '--owner', 'old-system', '--', 'true')
check('L1', rc == 0, 'next controller acquires after release')

print('== L2 stale recovery', flush=True)
lp = os.path.join(LD, 'obs_127.0.0.1_4455.lock')
dead = subprocess.Popen(['true']); dead.wait()
now = time.time()
json.dump({'owner': 'crashed-script', 'pid': dead.pid, 'hostname': socket.gethostname(), 'purpose': 'x', 'since': now, 'heartbeat': now, 'expires': now + 999}, open(lp, 'w'))
check('L2', obslock.status('127.0.0.1', 4455)['stale'] == 'holder process gone', 'dead pid detected as stale')
ok, l = obslock.acquire('127.0.0.1', 4455, 'me', 'take over', 30)
check('L2', ok and l['owner'] == 'me', 'dead-pid lease taken over')
json.dump({'owner': 'other-pc', 'pid': 1, 'hostname': 'OBS-PC', 'purpose': 'x', 'since': now - 900, 'heartbeat': now - 500, 'expires': now - 1}, open(lp, 'w'))
ok, l = obslock.acquire('127.0.0.1', 4455, 'me', 'take over', 30)
check('L2', ok, 'expired lease (other computer) taken over')
json.dump({'owner': 'other-pc', 'pid': 1, 'hostname': 'OBS-PC', 'purpose': 'live', 'since': now, 'heartbeat': now, 'expires': now + 120}, open(lp, 'w'))
ok, l = obslock.acquire('127.0.0.1', 4455, 'me', 'try', 30)
check('L2', not ok and l['owner'] == 'other-pc', 'fresh foreign lease is NOT taken')

print('== L3 force release', flush=True)
r = obslock.force_release('127.0.0.1', 4455, 'RELEASE')
check('L3', not r['ok'], 'fresh lease: confirm RELEASE refused')
r = obslock.force_release('127.0.0.1', 4455, 'FORCE')
check('L3', r['ok'] and r['was'] == 'live', 'confirm FORCE releases a live holder')
check('L3', 'FORCE-RELEASE' in open(os.path.join(LD, 'obs_locks.log')).read(), 'force release logged')

print('== L4 in-process serialization', flush=True)
from obsws import LockedOBS
class Slow:
    def __init__(s): s.cfg = {'host': '127.0.0.1', 'port': 4455}; s.active = 0; s.max = 0; s.n = 0; s.m = threading.Lock()
    def _w(s):
        with s.m: s.active += 1; s.max = max(s.max, s.active); s.n += 1
        time.sleep(0.1)
        with s.m: s.active -= 1
        return True
    def set_scene(s, x): return s._w()
    def call(s, req, d=None): return s._w()
    def stream_status(s): return {'outputActive': False}
inner = Slow(); lo = LockedOBS(inner, owner='rerun-app@sim')
ths = [threading.Thread(target=f) for f in [lambda: lo.set_scene('A'), lambda: lo.call('SetInputSettings', {}), lambda: lo.call('GetVersion'),
                                            lambda: lo.set_scene('B'), lambda: lo.call('StartRecord'), lambda: lo.call('GetStreamStatus')]]
[t.start() for t in ths]; [t.join() for t in ths]
check('L4', inner.n == 6 and inner.max == 1, f'6 concurrent requests ran one at a time (max parallel={inner.max})')
check('L4', obslock.status('127.0.0.1', 4455)['owner'] == 'rerun-app@sim', 'writes took the lease')
lo.release(); json.dump({'owner': 'old-system', 'pid': 1, 'hostname': 'x', 'purpose': 'live', 'since': now, 'heartbeat': time.time(), 'expires': time.time() + 60}, open(lp, 'w'))
r = lo.stream_status(); g = lo.call('GetVersion')
check('L4', r == {'outputActive': False} and g is True, 'reads allowed while another controller holds')
try:
    lo.set_scene('X'); refused = False
except obslock.OBSLocked as e:
    refused = 'old-system' in str(e)
check('L4', refused, 'write raises OBSLocked naming the holder')
os.remove(lp)

# ---------------- app (each sim app uses its own <data>/locks)
os.environ.pop('GROKOBS_LOCK_DIR', None)
print('== L5 app vs old system', flush=True)
D = setup('L', 18808, lead=3000, dry='0')
ALD = f'{D}/locks'
p, key = run_engine(D, 18808, until='engine start', timeout=15, arm=False); time.sleep(1)
s = curl(18808, key, 'GET', '/status')
check('L5', s['obs_lock'] and not s['obs_lock']['held'] and s['global_dry_run'] is False, f"/status has obs_lock (free) — global_dry_run={s['global_dry_run']}")
old = cli(ALD, 'run', '--owner', 'old-system:live_691199.py', '--purpose', 'RERUN691199 live', '--', 'sleep', '12', wait=False); time.sleep(1)
s = curl(18808, key, 'GET', '/status')
check('L5', s['obs_lock']['held'] and s['obs_lock']['other_holds'] and s['obs_lock']['owner'].startswith('old-system'), 'status shows old-system holds')
n0 = len(calls(D))
r = curl(18808, key, 'POST', '/action/obs_setup', {'real': True})
check('L5', r.get('error') == 'obs_locked' and 'old-system:live_691199.py' in r.get('error_th', ''), 'GUI obs_setup refused: ' + str(r.get('error_th'))[:160])
r = curl(18808, key, 'POST', '/action/obs_restore', {'real': True}); check('L5', r.get('error') == 'obs_locked', 'obs_restore refused')
r = curl(18808, key, 'POST', '/action/stop', {'real': True}); check('L5', r.get('error') == 'obs_locked', 'stop refused (old-system owns this OBS)')
r = curl(18808, key, 'POST', '/action/start_now', {'real': True, 'lead_s': 600}); check('L5', r.get('error') == 'obs_locked', 'start_now real refused')
r = curl(18808, key, 'POST', '/scenes/apply', {'name': 'RERUN layout', 'real': True}); check('L5', r.get('error') == 'obs_locked', f'scene apply real refused: {str(r)[:80]}')
w = [c for c in calls(D)[n0:] if c.get('op') not in ('stream_status', 'media_status', 'current_scene', 'input_settings', 'snapshot', 'screenshot', 'GetVersion')]
check('L5', not [c for c in calls(D)[n0:] if str(c).find('SetInput') >= 0 or str(c).find('set_scene') >= 0 or str(c).find('stop_stream') >= 0], 'no OBS write reached OBS while refused')
r = curl(18808, key, 'POST', '/action/screenshot', {}); check('L5', r.get('ok'), 'screenshot (read) still allowed')
r = curl(18808, key, 'POST', '/obs/test', {}); check('L5', isinstance(r, dict), '/obs/test (read) answers')
r = curl(18808, key, 'POST', '/action/preflight', {}); check('L5', r.get('error') != 'obs_locked' and 'checks' in r, 'preflight (reads only) still allowed')
old.wait(20)
r = curl(18808, key, 'POST', '/action/obs_setup', {'real': True}); check('L5', r.get('error') not in ('obs_locked',) and 'error_th' not in r, f'after old-system finished, app write allowed: {str(r)[:90]}')
rc, o = cli(ALD, 'run', '--owner', 'old-system:set691199.py', '--', 'true')
check('L5', rc == 3 and 'rerun-app@' in o, 'old-system now refused while app holds short ad-hoc lease')
st = curl(18808, key, 'GET', '/obs/lock'); check('L5', st['held'] and st['mine'] and 0 < st['expires_in_s'] <= 30, f"ad-hoc lease is short ({st['expires_in_s']}s)")

print('== L6 app live session', flush=True)
r = curl(18808, key, 'POST', '/action/start_now', {'real': True, 'lead_s': 600}); check('L6', r.get('ok') and r.get('dry_run') is False, f'start_now real: {str(r)[:100]}')
time.sleep(2.5)
st = curl(18808, key, 'GET', '/obs/lock'); check('L6', st['held'] and st['mine'] and 'live (engine)' in st['purpose'] and st['expires_in_s'] > 100, f"engine holds session lock: {st['purpose']}")
r = curl(18808, key, 'POST', '/action/obs_setup', {'real': True}); check('L6', r.get('error') == 'obs_busy_live', 'manual obs_setup during own live refused: ' + str(r.get('error_th'))[:120])
rc, o = cli(ALD, 'run', '--owner', 'old-system:live_691199.py', '--', 'true'); check('L6', rc == 3, 'old-system refused during app live')
s = curl(18808, key, 'GET', '/status'); check('L6', s['obs_lock']['mine'], 'status pill: held by this app')
p.send_signal(signal.SIGKILL); p.wait(); time.sleep(0.5)
os.environ['GROKOBS_LOCK_DIR'] = ALD
st = obslock.status('127.0.0.1', 4455); check('L6', st['stale'] == 'holder process gone', 'app killed -> lease marked stale')
rc, o = cli(ALD, 'run', '--owner', 'old-system:live_691199.py', '--', 'true'); check('L6', rc == 0, 'stale lease recovered by old-system')

print('== L7 dry app + force release API', flush=True)
os.environ.pop('GROKOBS_LOCK_DIR', None)
D2 = setup('L7', 18812, lead=3000, dry='1', extra_cfg={'global_dry_run': True})
p2, key2 = run_engine(D2, 18812, until='engine start', timeout=15, arm=False); time.sleep(1)
r = curl(18812, key2, 'POST', '/action/start_now', {'real': True, 'lead_s': 600}); check('L7', r.get('ok') and r.get('dry_run') is True, 'start_now in global dry-run -> dry')
time.sleep(3)
r = curl(18812, key2, 'POST', '/action/obs_setup', {'real': True}); time.sleep(1)
st = curl(18812, key2, 'GET', '/obs/lock'); check('L7', not st['held'] and not os.path.exists(f'{D2}/locks/obs_127.0.0.1_4455.lock'), 'dry-run app never took the lock')
now = time.time()
json.dump({'owner': 'old-system', 'pid': 1, 'hostname': 'OBS-PC', 'purpose': 'live', 'since': now, 'heartbeat': now, 'expires': now + 120}, open(f'{D2}/locks/obs_127.0.0.1_4455.lock', 'w'))
r = curl(18812, key2, 'POST', '/obs/lock/release', {}); check('L7', 'confirm' in r.get('error', ''), 'release without confirm -> 400')
r = curl(18812, key2, 'POST', '/obs/lock/release', {'confirm': 'RELEASE'}); check('L7', r.get('ok') is False, 'fresh lock: RELEASE refused')
r = curl(18812, key2, 'POST', '/obs/lock/release', {'confirm': 'FORCE'}); check('L7', r.get('ok') and not r['obs_lock']['held'], 'FORCE released')
r = subprocess.run(['curl', '-s', '-X', 'POST', 'http://127.0.0.1:18812/obs/lock/release', '--data-binary', '{"confirm":"FORCE"}'], capture_output=True, text=True).stdout
check('L7', 'X-API-Key' in r, 'release needs API key')
check('L7', 'FORCE-RELEASE' in open(f'{D2}/locks/obs_locks.log').read() and 'OBS LOCK force-release' in open(f'{D2}/engine.log').read(), 'force release logged (lock log + engine log)')
p2.terminate()
print('ALL PASS' if ok_all else 'SOME FAIL')
