"""v3.8 FACTORY RESET - return the app to the state of a brand-new install, keeping only the ACTION (stream) templates.

Never runs automatically. Two ways in (both need the typed phrase  FACTORY RESET):
  * CLI (app stopped):   python3 factoryreset.py --data <DATA_DIR> [--dry-run] [--confirm "FACTORY RESET"] [--keep-restream-creds]
  * GUI: ตั้งค่า -> ตั้งค่าขั้นสูง -> คืนค่าโรงงาน (POST /factory-reset; refused while a night is live)
Order: inventory -> FULL BACKUP (tar.gz, mode 0600, written NEXT TO the data dir, never inside it) -> verify the backup -> wipe.
If the backup cannot be written and verified nothing is deleted.

KEPT : <data>/templates/streams/*.json (action templates) + built-in defaults (they live in the code).
WIPED: tape database (tapes_local.json + backups, stream_list.csv/xlsx), plan.csv, schedules, text patterns
       (templates.json, text_templates.json), video_locations.csv, SSH profiles/keys/known_hosts/cache, Restream accounts + tokens
       (restream_accounts*, restream_backup_*, and the legacy credential dir <home>/GrokOBS/.restream or config restream.cred_dir),
       Telegram token/chat id, webhook url/secret, OBS connection profiles + scenes, api_key (a new login key is created at the next start),
       config.json (defaults apply again), nights/ + share_*.txt, outbox*, logs, engine state files.
       v3.9 OBS-direct data: destinations.json, platform/ (account metadata), secrets/ (OAuth tokens, Page token, TikTok key; plus the matching
       macOS Keychain items "rerun-app-direct-*" when they were stored there).
NEVER TOUCHED: OBS plugin config files (obs-multi-rtmp.json, Aitum), the Google/Facebook accounts themselves (revoke the app there if wanted), video / cover files anywhere (also files inside SSH locations), OBS, Restream itself, the OBS lock directory,
       the backup archives made by this tool.
"""
import os, sys, io, json, time, shutil, tarfile, argparse
from pathlib import Path

PHRASE = 'FACTORY RESET'
KEEP_TOP = {'templates'}                      # <data>/templates/streams is kept (see _keep)
CACHE_DIR_NAMES = {'ssh_cache'}               # copies of remote files: re-creatable, excluded from the backup archive (can be many GB)
CATEGORIES = [  # (match, thai label)
    (('tapes_local.json', 'tapes_local.json.bak-', 'tapedb_audit.log', 'stream_list.csv', 'stream_list.xlsx'), 'ฐานข้อมูลเทป'),
    (('plan.csv', 'schedules.json'), 'แผนไลฟ์/ตารางไลฟ์'),
    (('templates.json', 'text_templates.json'), 'แม่แบบข้อความ (กลับเป็นค่ามาตรฐาน)'),
    (('video_locations.csv',), 'ที่เก็บวิดีโอ'),
    (('ssh', 'ssh_profiles.json', 'ssh_cache'), 'ที่เก็บ SSH (โปรไฟล์ กุญแจ แคช)'),
    (('restream_accounts', 'restream_backup_'), 'บัญชี/โทเคน Restream'),
    (('destinations.json', 'platform', 'secrets'), 'OBS ตรง: ปลายทาง บัญชี YouTube/Facebook/TikTok และรหัสลับ (v3.9)'),
    (('telegram_', 'outbox_tg'), 'Telegram'),
    (('webhook_', 'notify_last', 'outbox'), 'Webhook/การแจ้งเตือน'),
    (('obs_profiles.json', 'scenes.json'), 'การเชื่อมต่อ OBS / ฉาก'),
    (('api_key',), 'รหัสเข้าใช้หน้าเว็บ (สร้างใหม่ตอนเริ่มโปรแกรม)'),
    (('config.json',), 'ค่าตั้งค่า (กลับเป็นค่ามาตรฐาน)'),
    (('nights', 'share_', 'engine.json', 'heartbeat.json', 'logs', 'engine.log', 'copied_files.jsonl'), 'ประวัติคืนไลฟ์ ข้อความแชร์ ล็อก'),
]


class ResetError(Exception):
    def __init__(self, msg, th=None, code=400):
        super().__init__(msg)
        self.th, self.code = th or msg, code


def _category(name):
    for keys, th in CATEGORIES:
        if any(name == k or name.startswith(k) for k in keys):
            return th
    return 'ไฟล์อื่นของแอป'


def _size(p):
    p = Path(p)
    if p.is_symlink() or p.is_file():
        try:
            return p.lstat().st_size
        except OSError:
            return 0
    t = 0
    for dp, dn, fn in os.walk(p):
        for f in fn:
            try:
                t += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return t


def cred_dirs(data):
    """Restream credential directories OUTSIDE the data dir that belong to this install."""
    out = []
    try:
        cfg = json.load(open(Path(data) / 'config.json', encoding='utf-8'))
    except Exception:
        cfg = {}
    cd = ((cfg.get('restream') or {}).get('cred_dir') or '').strip()
    home = Path(os.environ.get('USERPROFILE') or Path.home()) if os.name == 'nt' else Path.home()
    cands = [Path(os.path.expanduser(cd))] if cd else [home / 'GrokOBS' / '.restream']
    for c in cands:
        try:
            if c.is_dir() and Path(data).resolve() not in c.resolve().parents and c.resolve() != Path(data).resolve():
                out.append(c)
        except OSError:
            pass
    return out


def inventory(data, include_restream=True):
    data = Path(data)
    items, kept = [], []
    if data.is_dir():
        for p in sorted(data.iterdir(), key=lambda x: x.name):
            if p.name in KEEP_TOP and p.is_dir():
                kept.append({'path': str(p / 'streams'), 'th': 'แม่แบบแอ็กชัน (เก็บไว้)', 'size': _size(p / 'streams') if (p / 'streams').is_dir() else 0})
                for q in sorted(p.iterdir(), key=lambda x: x.name):       # anything else under templates/ is wiped
                    if q.name != 'streams':
                        items.append({'path': str(q), 'th': _category(q.name), 'size': _size(q), 'kind': 'dir' if q.is_dir() else 'file'})
                continue
            if p.name == 'engine.lock':
                continue                                   # the single-instance lock file itself stays (no data in it)
            items.append({'path': str(p), 'th': _category(p.name), 'size': _size(p), 'kind': 'dir' if p.is_dir() else 'file'})
    if include_restream:
        for c in cred_dirs(data):
            items.append({'path': str(c), 'th': 'บัญชี/โทเคน Restream (โฟลเดอร์เดิมนอกโฟลเดอร์ข้อมูล)', 'size': _size(c), 'kind': 'dir', 'outside': True})
    return {'data_dir': str(data), 'remove': items, 'keep': kept, 'bytes': sum(i['size'] for i in items)}


def backup_path(data):
    data = Path(data)
    return data.parent / f'{data.name}.factory_reset_backup_{time.strftime("%Y%m%d-%H%M%S")}.tar.gz'


def make_backup(data, items, dest=None):
    """Full backup of everything that will be wiped (plus the kept action templates, for completeness). Mode 0600. Verified."""
    data = Path(data)
    dest = Path(dest) if dest else backup_path(data)
    n = 1
    while dest.exists():
        dest = dest.with_name(dest.name.replace('.tar.gz', f'-{n}.tar.gz')); n += 1
    old = os.umask(0o077)
    try:
        with tarfile.open(dest, 'w:gz') as tf:
            names = []
            for p in sorted(data.iterdir(), key=lambda x: x.name):
                if p.name in CACHE_DIR_NAMES:
                    continue                                   # re-creatable copies of remote files (can be many GB)
                tf.add(str(p), arcname=f'data/{p.name}', recursive=True)
                names.append(p.name)
            for i, it in enumerate(i for i in items if i.get('outside')):
                tf.add(it['path'], arcname=f'outside/{i}_{Path(it["path"]).name}', recursive=True)
            man = json.dumps({'made': time.strftime('%Y-%m-%d %H:%M:%S'), 'data_dir': str(data), 'top_level': names,
                              'note': 'ssh_cache excluded (copies of remote files); video/cover files are never part of the data dir'}, ensure_ascii=False, indent=1).encode()
            ti = tarfile.TarInfo('MANIFEST.json'); ti.size = len(man); ti.mtime = int(time.time()); ti.mode = 0o600
            tf.addfile(ti, io.BytesIO(man))
    finally:
        os.umask(old)
    os.chmod(dest, 0o600)
    with tarfile.open(dest, 'r:gz') as tf:                     # verify: readable, has the manifest
        names = tf.getnames()
    if 'MANIFEST.json' not in names:
        raise ResetError('backup verification failed', 'ตรวจไฟล์สำรองไม่ผ่าน — ยังไม่ลบอะไรเลย', 500)
    return dest


def restore_hint(dest, data):
    return f'tar -xzf "{dest}" -C /tmp/restore_x   # แล้วคัดลอก data/* กลับไปที่ "{data}" ขณะปิดแอป'


def running(data):
    """True when an engine process holds <data>/engine.lock (CLI must not wipe a running app)."""
    lk = Path(data) / 'engine.lock'
    if not lk.exists():
        return False
    try:
        import fcntl
        with open(lk, 'a+') as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(f, fcntl.LOCK_UN)
    except ImportError:
        return False
    return False


def _rm(p):
    p = Path(p)
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(p)


def wipe_keychain(data):
    """Delete the Keychain items of secrets that were stored there (only those listed in <data>/secrets/*). Returns the count."""
    import subprocess, secretstore
    n, b = 0, secretstore._sec_bin()
    d = Path(data) / 'secrets'
    if not b or not d.is_dir():
        return 0
    for f in sorted(d.iterdir()):
        try:
            m = (json.load(open(f, encoding='utf-8')).get('_meta') or {})
        except Exception:
            continue
        if m.get('backend') == 'keychain' and secretstore.NAME_RE.match(f.name):
            subprocess.run([b, 'delete-generic-password', '-a', f.name, '-s', secretstore._svc(f.name)], capture_output=True, timeout=20)
            n += 1
    return n


def run(data, confirm, include_restream=True, dry_run=False, in_process=False, backup_dest=None):
    """Perform (or with dry_run only describe) the reset. `in_process` = called by the running app (engine.lock is ours)."""
    data = Path(data)
    if confirm != PHRASE:
        raise ResetError('confirm phrase mismatch', f'ต้องพิมพ์ยืนยันให้ตรง: {PHRASE}', 400)
    if not data.is_dir():
        raise ResetError('data dir not found', 'ไม่พบโฟลเดอร์ข้อมูล', 404)
    if not in_process and running(data):
        raise ResetError('app is running', 'โปรแกรมกำลังทำงานอยู่ — หยุดบริการก่อน หรือใช้ปุ่มในหน้าเว็บ (ตั้งค่า → ตั้งค่าขั้นสูง)', 409)
    inv = inventory(data, include_restream)
    if dry_run:
        return dict(inv, dry_run=True, wiped=0)
    dest = make_backup(data, inv['remove'], backup_dest)
    wiped, errors = 0, []
    try:
        kc = wipe_keychain(data)
    except Exception as e:
        kc = 0; errors.append({'path': 'keychain', 'error': type(e).__name__})
    for it in inv['remove']:
        try:
            _rm(it['path']); wiped += 1
        except OSError as e:
            errors.append({'path': it['path'], 'error': str(e)})
    # scratch dirs the app expects are re-created on demand at the next start
    (data / 'templates' / 'streams').mkdir(parents=True, exist_ok=True)
    rep = dict(inv, dry_run=False, wiped=wiped, keychain_deleted=kc, errors=errors, backup=str(dest), backup_bytes=dest.stat().st_size, restore_hint=restore_hint(dest, data))
    try:
        with open(data / 'factory_reset.log', 'a', encoding='utf-8') as f:
            f.write(json.dumps({'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'wiped': wiped, 'backup': str(dest), 'errors': len(errors)}, ensure_ascii=False) + '\n')
    except OSError:
        pass
    return rep


RUNTIME = ('heartbeat.json', 'engine.json', 'engine.log', 'notify_last.json', 'telegram_last.json', 'nights', 'outbox', 'outbox_tg',
           'outbox_sent', 'outbox_tg_sent', 'config.json', 'api_key')


def sweep(data):
    """Second pass right before the app process exits (background threads may have re-created runtime files)."""
    for n in RUNTIME:
        try:
            _rm(Path(data) / n)
        except OSError:
            pass


def by_category(items):
    out = {}
    for i in items:
        c = out.setdefault(i['th'], {'th': i['th'], 'count': 0, 'bytes': 0})
        c['count'] += 1; c['bytes'] += i['size']
    return list(out.values())


def main(argv=None):
    ap = argparse.ArgumentParser(description='RERUN app FACTORY RESET (keeps only the action templates). Stop the app first.')
    ap.add_argument('--data', required=True, help='the app data dir (default install: ~/GrokOBS/app)')
    ap.add_argument('--dry-run', action='store_true', help='only list what would be removed')
    ap.add_argument('--confirm', default='', help=f'type "{PHRASE}" (otherwise you are asked)')
    ap.add_argument('--keep-restream-creds', action='store_true', help='do not wipe the Restream credential dir outside the data dir')
    a = ap.parse_args(argv)
    inv = inventory(a.data, not a.keep_restream_creds)
    print(f'DATA DIR: {inv["data_dir"]}')
    print('WILL REMOVE:')
    for i in inv['remove']:
        print(f'  - {i["path"]}  [{i["th"]}]  {i["size"] / 1e6:.1f} MB')
    print('WILL KEEP (action templates):')
    for i in inv['keep']:
        print(f'  + {i["path"]}')
    print('Video / cover files are never touched. A full backup is written first next to the data dir.')
    if a.dry_run:
        print('(dry run - nothing changed)'); return 0
    confirm = a.confirm or input(f'Type  {PHRASE}  to continue: ').strip()
    try:
        rep = run(a.data, confirm, not a.keep_restream_creds)
    except ResetError as e:
        print('REFUSED:', e); return 2
    print(f'DONE. Backup: {rep["backup"]} ({rep["backup_bytes"] / 1e6:.1f} MB, mode 0600). Removed {rep["wiped"]} item(s).')
    if rep['errors']:
        print('ERRORS:', rep['errors'])
    print('Start the app again: it creates a new api_key + default config. To undo:', rep['restore_hint'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
