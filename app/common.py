"""Shared helpers: paths, Bangkok time, atomic 0600 writes, cross-platform file lock, logging.
Pure stdlib, Python 3.8+ (macOS system python 3.9, Windows python.org 3.x)."""
import os, sys, json, time, datetime, threading, tempfile, platform
from pathlib import Path

BKK = datetime.timezone(datetime.timedelta(hours=7), 'Asia/Bangkok')
IS_WIN = os.name == 'nt'
IS_MAC = sys.platform == 'darwin'
APP_DIR = Path(__file__).resolve().parent


def default_data_dir():
    env = os.environ.get('RERUN_APP_DIR')
    if env:
        return Path(env)
    home = Path(os.environ.get('USERPROFILE') or Path.home()) if IS_WIN else Path.home()
    return home / 'GrokOBS' / 'app'


DATA = default_data_dir()


def set_data_dir(p):
    global DATA
    DATA = Path(p)
    DATA.mkdir(parents=True, exist_ok=True)
    return DATA


def now():
    return datetime.datetime.now(BKK)


def now_ts():
    return time.time()


def iso(ts=None):
    d = datetime.datetime.fromtimestamp(ts if ts is not None else time.time(), BKK)
    return d.isoformat(timespec='seconds')


def hms(ts=None):
    return datetime.datetime.fromtimestamp(ts if ts is not None else time.time(), BKK).strftime('%H:%M:%S')


def parse_iso(s):
    return datetime.datetime.fromisoformat(s).timestamp()


def at_bkk(date_str, hhmm):
    """'2026-11-26', '20:55' (or '20:55:00') -> epoch seconds (Asia/Bangkok)."""
    parts = [int(x) for x in hhmm.split(':')]
    while len(parts) < 3:
        parts.append(0)
    y, m, d = [int(x) for x in date_str.split('-')]
    return datetime.datetime(y, m, d, parts[0], parts[1], parts[2], tzinfo=BKK).timestamp()


def atomic_write(path, data, mode=0o644):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        data = data.encode('utf-8')
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name + '.', dir=str(path.parent))
    try:
        os.write(fd, data)
        os.close(fd)
        if not IS_WIN:
            os.chmod(tmp, mode)
        for i in range(20):  # Windows: target may be briefly open by a reader
            try:
                os.replace(tmp, str(path))
                break
            except PermissionError:
                if i == 19:
                    raise
                time.sleep(0.1)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def write_json(path, obj, mode=0o644):
    atomic_write(path, json.dumps(obj, ensure_ascii=False, indent=1) + '\n', mode)


def read_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception:
        return default


def read_text(path, default=''):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except FileNotFoundError:
        return default


class FileLock:
    """Exclusive inter-process lock (fcntl on POSIX, msvcrt on Windows)."""

    def __init__(self, path, blocking=True):
        self.path = str(path)
        self.blocking = blocking
        self.f = None

    def acquire(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, 'a+')
        if IS_WIN:
            import msvcrt
            while True:
                try:
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
                    return True
                except OSError:
                    if not self.blocking:
                        self.f.close(); self.f = None
                        return False
                    time.sleep(0.2)
        else:
            import fcntl
            try:
                fcntl.flock(self.f, fcntl.LOCK_EX | (0 if self.blocking else fcntl.LOCK_NB))
                return True
            except OSError:
                self.f.close(); self.f = None
                return False

    def release(self):
        if not self.f:
            return
        try:
            if IS_WIN:
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_UN)
        finally:
            self.f.close(); self.f = None

    def __enter__(self):
        self.acquire(); return self

    def __exit__(self, *a):
        self.release()


_log_lock = threading.Lock()
_log_path = [None]
_log_hooks = []


def set_log(path):
    _log_path[0] = str(path)


def log(*a):
    line = hms() + ' ' + ' '.join(str(x) for x in a)
    with _log_lock:
        try:
            print(line, flush=True)
        except Exception:
            pass
        if _log_path[0]:
            try:
                with open(_log_path[0], 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
            except Exception:
                pass
        for h in _log_hooks:
            try:
                h(line)
            except Exception:
                pass


DEFAULT_CONFIG = {
    'host_name': platform.node(),
    'host_role': 'standby',          # 'active' = the ONE host that runs nights and refreshes the token
    'token_refresher': False,        # becomes True only on the active host at cutover
    'global_dry_run': True,          # safety: True until cutover is approved
    'tz': 'Asia/Bangkok (+07:00)',
    'obs': {
        'host': '127.0.0.1', 'port': 4455,
        'password_file': '',          # '' = OBS default per OS
        'scene_image': 'IMAGE with Audio', 'scene_vdo': 'VDO',
        'media_source': 'Media Source', 'text_source': 'Text (GDI+)', 'image_source': 'Image',
        'text_trailing_spaces': 15,
        'launch_cmd': '',             # '' = per-OS default (open -a OBS / obs64.exe)
        'quit_at_end': True,
        # v3.8 - OBS on another machine: see README "OBS on another machine"
        'cache_obs_path': '',         # the SSH cache folder (<data>/ssh_cache) as the OBS machine sees it ('' = not shared)
        'drop': {'app_path': '', 'obs_path': ''},   # "OBS drop folder": a folder on the OBS machine that this machine can write to
                                                    # (app_path = how WE reach it, e.g. a mounted share; obs_path = how OBS sees it)
        'probe_in_dry': True,         # run the OBS-side file check (throw-away disabled input) also in dry-run nights
        'probe_always': False,        # also probe when OBS runs on this machine
        'probe_wait_s': 8,            # how long OBS gets to report the file length before it counts as "cannot open"
    },
    'restream': {
        'show_id': '00000000-0000-0000-0000-000000000000',
        'channels': {'yt_main': 10000001, 'yt_second': 10000002, 'fb': 10000003},
        'cred_dir': '',               # '' = <GrokOBS>/.restream
        'auto_text': True,            # PATCH channel-meta + the ONE upcoming show event at T-30
    },
    'timing': {
        'tick_s': 5, 'obs_lock_lead_s': 1900, 'arm_ticks': 3, 'precise_s': 0.25,
        'obs_setup_before_s': 1800, 'text_before_s': 1800, 'preflight_before_s': 600,
        'token_refresh_before_s': 2100, 'token_refresh_before_end_s': 1200,
        'vdo_after_s': 300, 'force_on_after_s': 90, 'share_partial_after_s': 210,
        'links_giveup_after_s': 600, 'hold_s': 180, 'stop_after_off_s': 120,
        'recheck_after_stop_s': 60, 'start_late_limit_s': 900,
        'channel_poll_idle_s': 300, 'channel_poll_live_s': 30, 'token_auto_refresh_before_s': 900,
    },
    'api': {'port': 8765, 'bind': '127.0.0.1', 'lan': False},
    'ssh': {'cache_dir': '', 'cache_max_gb': 50},   # v3.6 SSH storage: local cache for files copied from SSH locations
    'direct': {                       # v3.9 OBS-direct mode (no Restream): see README "OBS direct"
        'provider': 'restream',       # 'restream' (default) | 'obs_direct'  (the GUI switches startup.default_template accordingly)
        'multi': 'builtin',           # 'builtin' = OBS single stream | 'aitum' = Aitum Multistream (websocket vendor) | 'multi_rtmp_sync' = obs-multi-rtmp sync-start
        'wait_start_s': 90,           # how long dest_start waits for every destination to report running
        'use_keychain': False,        # macOS: keep secrets in the Keychain instead of <data>/secrets (0600)
        'youtube': {'privacy': 'public', 'auto_start': True, 'auto_stop': True, 'made_for_kids': False, 'latency': 'normal',
                    'api_base': 'https://www.googleapis.com', 'auth_url': 'https://accounts.google.com/o/oauth2/v2/auth',
                    'token_url': 'https://oauth2.googleapis.com/token', 'resolution': '1080p', 'frame_rate': '30fps'},
        'facebook': {'graph_base': 'https://graph.facebook.com/v25.0', 'key_mode': 'api', 'privacy': 'EVERYONE'},   # key_mode 'api' | 'persistent'
        'tiktok': {'approved': False, 'key_ttl_s': 7200, 'title_max': 32, 'intro_max': 150},
    },
    'catalog': '',                    # '' = <data>/stream_list.csv (or .xlsx)
    'startup': {
        'default_template': 'rerun',      # template for plan.csv rows with an empty template column
        'auto_arm_on_start': True,        # on app start load the next run and arm it if enabled=1 (dry-run still logs only)
        'auto_schedule_from_plan': True,  # include plan.csv rows in the run list (schedules.json is always included)
    },
}


def deep_merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    cfg = deep_merge(DEFAULT_CONFIG, read_json(DATA / 'config.json', {}) or {})
    return cfg


def save_config(cfg):
    write_json(DATA / 'config.json', cfg, 0o600)


def grokobs_dir():
    """~/GrokOBS (Windows %USERPROFILE%\\GrokOBS); holds .restream/ shared with channels_off.py."""
    home = Path(os.environ.get('USERPROFILE') or Path.home()) if IS_WIN else Path.home()
    return home / 'GrokOBS'
