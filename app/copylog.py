"""v3.8 - one place that records and announces every file the app copies by itself (SSH cache fetch, copy to the OBS drop folder).

Each record: when, kind (ssh_fetch|obs_drop), status (done|error|replaced-stale), file (name created), source (full path/URL),
source_location (label), dest_folder, dest (full path), size, free_after (bytes left on the destination disk), note.
Stored append-only in <data>/copied_files.jsonl (0600; last 1000 kept), shown in the GUI list "ไฟล์ที่คัดลอก" + toast and sent to
Telegram (event 'copied') when Telegram is configured. Nothing here deletes or overwrites a file."""
import json, os, time, shutil, threading
import common
from common import log, iso

_LOCK = threading.Lock()
_NOTIFIER = None
KEEP = 1000


def set_notifier(nt):
    global _NOTIFIER
    _NOTIFIER = nt


def _file():
    return common.DATA / 'copied_files.jsonl'


def free_bytes(folder):
    try:
        return shutil.disk_usage(str(folder)).free
    except Exception:
        return None


def record(kind, source, source_location, dest, size, status='done', note='', error=''):
    from pathlib import Path
    dest = Path(dest)
    rec = {'ts': time.time(), 'at': iso(), 'kind': kind, 'status': status, 'file': dest.name, 'source': str(source), 'source_location': source_location or '',
           'dest_folder': str(dest.parent), 'dest': str(dest), 'size': size, 'free_after': free_bytes(dest.parent), 'note': note, 'error': error}
    with _LOCK:
        p = _file()
        try:
            lines = p.read_text(encoding='utf-8').splitlines() if p.is_file() else []
        except OSError:
            lines = []
        lines.append(json.dumps(rec, ensure_ascii=False))
        common.atomic_write(p, '\n'.join(lines[-KEEP:]) + '\n', 0o600)
    log('file copied' if status != 'error' else 'file copy failed', kind, dest.name)
    if _NOTIFIER is not None:
        try:
            _NOTIFIER.tg_send('copied', '', **rec)
        except Exception:
            pass
    return rec


def recent(limit=100, since=0.0):
    p = _file()
    out = []
    try:
        for ln in p.read_text(encoding='utf-8').splitlines():
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if r.get('ts', 0) > since:
                out.append(r)
    except OSError:
        pass
    return out[-limit:][::-1]


def fmt_th(r):
    gb = lambda b: 'ไม่ทราบ' if b is None else (f'{b / 1e9:.2f} GB' if b >= 1e8 else f'{b / 1e6:.1f} MB')
    head = {'done': '📁 คัดลอกไฟล์แล้ว', 'replaced-stale': '📁 คัดลอกไฟล์แล้ว (แทนไฟล์แคชเก่าที่ไม่ครบ)', 'error': '⚠️ คัดลอกไฟล์ไม่สำเร็จ'}.get(r.get('status'), '📁 คัดลอกไฟล์')
    lines = [head,
             f"ไฟล์: {r.get('file')}",
             f"จาก: {r.get('source_location') or '-'}  ({r.get('source')})",
             f"ไปที่โฟลเดอร์: {r.get('dest_folder')}",
             f"ชื่อไฟล์ที่สร้าง: {r.get('file')}",
             f"ขนาด: {gb(r.get('size'))}",
             f"พื้นที่ว่างที่เหลือ: {gb(r.get('free_after'))}"]
    if r.get('note'):
        lines.append(r['note'])
    if r.get('error'):
        lines.append('สาเหตุ: ' + r['error'])
    lines.append('(ไม่ได้เขียนทับหรือลบไฟล์ต้นฉบับ)')
    return '\n'.join(lines)
