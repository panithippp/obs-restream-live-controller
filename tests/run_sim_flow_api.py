import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""J: API calls that used builtin step names must work on a template (flow) run: arm another code, start_now, switch OBS profile, delete plan row."""
import sys, json, time, subprocess
sys.argv = [sys.argv[0]]
exec(open(_R('tests', 'run_sim_flow.py')).read().split('import threading')[0])
D = setup('J', 18806, lead=3000, dry='1')
import catalog
rows = catalog.load_plan(); rows[1].update(enabled='1', template='', code='RR2', dry_run='1'); catalog.save_plan(rows)
p, key = run_engine(D, 18806, until='engine start', timeout=15, arm=False); time.sleep(1)
s = curl(18806, key, 'GET', '/status'); check('J', s['night']['template'] == 'gen_fast', 'flow run loaded at startup')
r = curl(18806, key, 'POST', '/obs/profiles/active', {'name': ''}); check('J', 'error' not in r, f'switch OBS profile with flow run loaded: {r}')
r = curl(18806, key, 'POST', '/action/start_now', {'real': False, 'lead_s': 600}); check('J', r.get('ok'), f'start_now on flow run: {r}')
r = curl(18806, key, 'POST', '/arm', {'code': 'RR2', 'dry_run': True}); check('J', r.get('ok') and r['night']['code'] == 'RR2', f'arm another (rerun) code while flow run loaded: {str(r)[:120]}')
r = curl(18806, key, 'POST', '/arm', {'code': 'GENJ', 'dry_run': True}); check('J', r.get('ok'), 'arm back to the flow run')
r = curl(18806, key, 'DELETE', '/plan?code=RR2'); check('J', 'error' not in r, f'delete plan row: {r}')
p.terminate()
print('ALL PASS' if ok_all else 'SOME FAIL')
