"""v3.8 - copy a video/cover into the "OBS drop folder" when OBS runs on another machine and no path mapping reaches the file.

config obs.drop = {"app_path": "<folder on THIS machine that is the OBS machine's folder, e.g. a mounted SMB share>",
                   "obs_path": "<the same folder as the OBS machine sees it, e.g. D:\\OBS_INBOX>"}
Files go to <app_path>/<video_dir>/<name> and <app_path>/<cover_dir>/<name> (defaults: video, cover). catalog.obs_map_info() then returns the obs_path copy automatically
(how = 'drop'). Source files are only READ. A copy is written as <name>.part, size-verified, then renamed; an existing identical copy
is reused. Never deletes anything. One job at a time; progress via status()."""
import os, shutil, threading, time
from pathlib import Path
import common, catalog

_JOB = {'state': 'idle'}
_LOCK = threading.Lock()
CHUNK = 8 * 1024 * 1024


def drop_cfg():
    d = (common.load_config().get('obs', {}) or {}).get('drop') or {}
    return {'app_path': (d.get('app_path') or '').strip(), 'obs_path': (d.get('obs_path') or '').strip(),
            'video_dir': catalog.drop_dir_name('video', d), 'cover_dir': catalog.drop_dir_name('cover', d)}


def status():
    with _LOCK:
        return dict(_JOB)


def _plan(tape_code, kinds):
    items = []
    for k in kinds:
        m = catalog.find_media(tape_code, k)
        p = m.get('path') or ''
        if p and not p.startswith('ssh://') and os.path.isfile(p):
            items.append({'kind': k, 'src': p, 'size': os.path.getsize(p), 'loc': m.get('location') or ''})
        else:
            items.append({'kind': k, 'src': p, 'error_th': 'ไม่พบไฟล์ต้นทาง' + (' (ไฟล์บน SSH ต้องดึงเข้าแคชก่อน)' if p.startswith('ssh://') else '')})
    return items


def start(tape_code, kinds=('video', 'cover')):
    """-> dict (ok/error). Runs in a background thread; poll status()."""
    d = drop_cfg()
    if not d['app_path'] or not d['obs_path']:
        return {'ok': False, 'error': 'drop folder not configured', 'error_th': 'ยังไม่ได้ตั้งโฟลเดอร์ฝั่ง OBS (ตั้ง app_path/obs_path ก่อน)'}
    root = Path(d['app_path'])
    if not root.is_dir():
        return {'ok': False, 'error': 'drop folder not found', 'error_th': f'ไม่พบโฟลเดอร์ปลายทาง {root} (เมานต์/แชร์ไว้หรือยัง?)'}
    items = _plan(tape_code, kinds)
    todo = [i for i in items if 'error_th' not in i]
    if not todo:
        return {'ok': False, 'error': 'nothing to copy', 'error_th': items[0].get('error_th') if items else 'ไม่มีไฟล์'}
    need = sum(i['size'] for i in todo)
    try:
        free = shutil.disk_usage(str(root)).free
    except Exception:
        free = None
    if free is not None and free < need + 200 * 1024 * 1024:
        return {'ok': False, 'error': 'not enough space', 'error_th': f'พื้นที่ปลายทางไม่พอ (ว่าง {free / 1e9:.1f} GB ต้องการ {need / 1e9:.1f} GB)'}
    with _LOCK:
        if _JOB.get('state') == 'running':
            return {'ok': False, 'error': 'busy', 'error_th': 'กำลังคัดลอกอยู่'}
        _JOB.clear(); _JOB.update(state='running', tape=tape_code, total=need, done=0, started=time.time(), files=[], errors=[])
    threading.Thread(target=_run, args=(todo, root, d), daemon=True).start()
    return {'ok': True, 'files': [{'kind': i['kind'], 'name': Path(i['src']).name, 'size': i['size']} for i in todo], 'total': need,
            'skipped': [i for i in items if 'error_th' in i]}


def _target(i, root, d):
    """-> (dst Path, 'exists' | 'new'). Never an existing different file: tries <name>, then '<stem> (size N)<ext>', else raises."""
    dst_dir = root / catalog.drop_dir_name(i['kind'], d)
    for nm in catalog.drop_names(i['src']):
        dst = dst_dir / nm
        if dst.exists():
            if dst.is_file() and dst.stat().st_size == i['size']:
                return dst, 'exists'
            continue
        return dst, 'new'
    raise FileExistsError(f"files named like {Path(i['src']).name} already exist in {dst_dir} with other sizes - not overwriting")


def _run(todo, root, d):
    import copylog
    try:
        for i in todo:
            try:
                dst, how = _target(i, root, d)
                dst.parent.mkdir(parents=True, exist_ok=True)
                if how == 'exists':
                    with _LOCK:
                        _JOB['done'] += i['size']; _JOB['files'].append({'kind': i['kind'], 'name': dst.name, 'result': 'already there (same size) - not copied again'})
                    continue
                tmp = dst.with_name(dst.name + '.part')
                if tmp.exists():
                    tmp.unlink()          # our own unfinished temp file from an earlier try (never a user file)
                with open(i['src'], 'rb') as f, open(tmp, 'wb') as o:
                    while True:
                        b = f.read(CHUNK)
                        if not b:
                            break
                        o.write(b)
                        with _LOCK:
                            _JOB['done'] += len(b)
                    o.flush(); os.fsync(o.fileno())
                if tmp.stat().st_size != i['size']:
                    tmp.unlink()
                    raise IOError(f"size mismatch for {dst.name}")
                if dst.exists():          # appeared meanwhile: never overwrite
                    tmp.unlink()
                    raise FileExistsError(f'{dst.name} appeared while copying - not overwriting')
                os.replace(tmp, dst)
                rec = copylog.record('obs_drop', i['src'], i['loc'], dst, i['size'], note='คัดลอกไว้ให้ OBS ที่อยู่เครื่องอื่นเปิดไฟล์ได้' + ('' if dst.name == Path(i['src']).name else ' (ชื่อเดิมมีไฟล์อื่นอยู่แล้ว จึงใช้ชื่อที่มีขนาดต่อท้าย)'))
                with _LOCK:
                    _JOB['files'].append({'kind': i['kind'], 'name': dst.name, 'result': 'copied', 'dest': str(dst), 'free_after': rec['free_after'],
                                          'obs_path': catalog._join_obs(catalog._norm_prefix(d['obs_path']), catalog.drop_dir_name(i['kind'], d) + '/' + dst.name)})
            except Exception as e:
                copylog.record('obs_drop', i['src'], i['loc'], root / catalog.drop_dir_name(i['kind'], d) / Path(i['src']).name, i['size'], status='error', error=f'{type(e).__name__}: {str(e)[:120]}')
                raise
        with _LOCK:
            _JOB['state'] = 'done'; _JOB['finished'] = time.time()
    except Exception as e:
        with _LOCK:
            _JOB['state'] = 'error'; _JOB['errors'].append(f'{type(e).__name__}: {str(e)[:120]}'); _JOB['finished'] = time.time()
