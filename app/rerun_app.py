#!/usr/bin/env python3
"""RERUN controller — one program per streaming host (Mac or Windows).
  rerun_app.py init        create data dir with safe defaults (standby, dry-run), seeds
  rerun_app.py run         engine + API/GUI + webhook notifier (single instance)
  rerun_app.py supervise   restart `run` if it ever exits (Windows task / generic)
  rerun_app.py preview CODE   print the rendered texts for a planned night
  rerun_app.py find TAPE      search video locations
Options: --data DIR (default ~/GrokOBS/app or %USERPROFILE%\\GrokOBS\\app), --sim (fake OBS/Restream)
Never prints tokens or secrets. Never shuts down a computer. Never creates Restream events."""
import sys, os, argparse, threading, signal, time, json, shutil, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import common, catalog
from common import log, write_json, atomic_write, read_text



def ensure_login_key_icon():
    """Create the Desktop 'RERUN Login Key' icon if it is missing. macOS only; failures are silent."""
    if sys.platform != 'darwin':
        return
    dest = Path.home() / 'Desktop' / 'RERUN Login Key.command'
    if dest.exists():
        return
    script = Path(__file__).resolve().parent / 'tools' / 'make_login_key_icon.sh'
    if not script.is_file():
        return
    try:
        subprocess.run(['/bin/bash', str(script)], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    except Exception:
        pass


def cmd_init(a):
    d = common.DATA
    d.mkdir(parents=True, exist_ok=True)
    if not (d / 'config.json').exists():
        common.save_config(common.DEFAULT_CONFIG)
    for name in ('webhook_url', 'webhook_secret'):
        p = d / name
        if not p.exists():
            atomic_write(p, '', 0o600)
    from server import api_key
    api_key()
    ensure_login_key_icon()
    if not (d / 'video_locations.csv').exists():
        catalog.save_locations(catalog.DEFAULT_LOCATIONS)
    if not (d / 'templates.json').exists():
        catalog.save_templates(catalog.DEFAULT_TEMPLATES)
    print('initialised', d)


def cmd_run(a):
    lk = common.FileLock(common.DATA / 'engine.lock', blocking=False)
    if not lk.acquire():
        print('another engine instance holds', common.DATA / 'engine.lock'); sys.exit(3)
    common.set_log(common.DATA / 'engine.log')
    ensure_login_key_icon()
    cfg = common.load_config()
    if a.port:
        cfg['api']['port'] = a.port
    import rsaccounts
    racc = rsaccounts.init(cfg)
    racc.apply(cfg)            # v3.5: overlay the ACTIVE Restream account's show/channels/cred_dir in memory (config.json untouched)
    if a.sim:
        import sim
        obs, rs = sim.FakeOBS(cfg['obs']), sim.FakeRestream(cfg)
    else:
        from obsws import OBSClient
        from restream import Restream
        obs, rs = OBSClient(cfg['obs']), Restream(cfg, cfg.get('host_name') or 'host')
    if a.sim and not os.environ.get('GROKOBS_LOCK_DIR'):
        os.environ['GROKOBS_LOCK_DIR'] = str(common.DATA / 'locks')   # simulator never touches the real locks
    if cfg.get('obs_lock_dir') and not os.environ.get('GROKOBS_LOCK_DIR'):
        os.environ['GROKOBS_LOCK_DIR'] = os.path.expanduser(cfg['obs_lock_dir'])
    from obsws import LockedOBS
    obs = LockedOBS(obs)     # one controller per OBS host (cross-process lock) + one request at a time
    from notify import Notifier
    from engine import Engine
    from server import serve
    nt = Notifier(cfg.get('host_name') or 'host')
    eng = Engine(cfg, obs, rs, nt, sim=a.sim)
    stop = threading.Event()

    def bye(*_):
        log('signal received; stopping (state is persisted, restart resumes)')
        eng.stop_ev.set(); stop.set()
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGINT, bye)
    racc.bind(eng)
    threading.Thread(target=racc.keepalive_loop, args=(stop,), daemon=True).start()
    srv = serve(eng, cfg)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=nt.run, args=(stop,), daemon=True).start()
    eng.run()
    srv.shutdown()


def cmd_supervise(a):
    args = [sys.executable, str(Path(__file__).resolve()), '--data', str(common.DATA), 'run'] + (['--sim'] if a.sim else [])
    fails = 0
    while True:
        t0 = time.time()
        rc = subprocess.call(args)
        if rc == 3:   # another instance already running
            time.sleep(30); continue
        fails = fails + 1 if time.time() - t0 < 60 else 0
        time.sleep(min(60, 2 * (fails + 1)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--data', default='')
    ap.add_argument('--sim', action='store_true')
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('cmd', choices=['init', 'run', 'supervise', 'preview', 'find'])
    ap.add_argument('arg', nargs='?')
    a = ap.parse_args()
    if a.data:
        common.set_data_dir(a.data)
    common.DATA.mkdir(parents=True, exist_ok=True)
    if a.cmd == 'init':
        cmd_init(a)
    elif a.cmd == 'run':
        cmd_run(a)
    elif a.cmd == 'supervise':
        cmd_supervise(a)
    elif a.cmd == 'preview':
        rows = [r for r in catalog.load_plan() if (r.get('code') or catalog.be_code(r['date'])) == a.arg]
        r = catalog.resolve_night(rows[0])
        for k in ('code', 'date', 'start', 'title', 'description', 'scroll_text', 'video_resolved', 'video_location',
                  'cover_resolved', 'cover_location', 'warnings'):
            print(f'--- {k}:\n{r[k]}')
        print('--- share (links pending):\n' + catalog.render_share(r, {}))
    elif a.cmd == 'find':
        print(json.dumps({'video': catalog.find_media(a.arg, 'video'), 'cover': catalog.find_media(a.arg, 'cover')},
                         ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
