"""Schedules: one-off or recurring runs of any stream template, stored in <data>/schedules.json.
 {"id": "S1", "name": "ไลฟ์เช้า", "template": "generic_live", "enabled": true, "dry_run": true,
  "start": "07:00", "date": "2026-12-01"                      # one-off
  | "repeat": {"type": "daily"} | {"type": "weekly", "days": [0, 4]},  # Mon=0 .. Sun=6
  "from": "2026-12-01", "until": "2027-01-31",
  "values": {"title": "...", "description": "...", "scroll_text": "...", "cover": "...", "video": "...",
             "tape_code": "", "play_limit_s": 0, "restore_obs": 1}}
Runs are expanded for the next N days into plan-like rows (code = <id>-<BE yymmdd>)."""
import json, re, datetime
import common
from common import atomic_write, read_json

ID_RE = re.compile(r'^[A-Za-z0-9_]{1,16}$')
WD_TH = ['จ', 'อ', 'พ', 'พฤ', 'ศ', 'ส', 'อา']


def _p():
    return common.DATA / 'schedules.json'


def load():
    return read_json(_p()) or []


def save(rows):
    atomic_write(_p(), json.dumps(rows, ensure_ascii=False, indent=1))


def validate(s):
    import flow
    errs = []
    if not ID_RE.match(str(s.get('id', ''))):
        errs.append('id: letters/digits/_ (max 16)')
    try:
        flow.load_template(s.get('template') or 'rerun')
    except Exception as e:
        errs.append(f'template: {e}')
    if not re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?', s.get('start') or ''):
        errs.append('start must be HH:MM')
    rep = s.get('repeat') or {}
    if not rep and not s.get('date'):
        errs.append('one-off schedule needs a date (or set repeat)')
    for k in ('date', 'from', 'until'):
        if s.get(k):
            try:
                datetime.date.fromisoformat(s[k])
            except ValueError:
                errs.append(f'{k} must be YYYY-MM-DD')
    if rep and rep.get('type') not in ('daily', 'weekly'):
        errs.append('repeat.type must be daily or weekly')
    if rep.get('type') == 'weekly' and not all(isinstance(d, int) and 0 <= d <= 6 for d in rep.get('days') or [None]):
        errs.append('repeat.days must be weekday numbers 0 (Mon) .. 6 (Sun)')
    if (s.get('template') or 'rerun') == 'rerun' and not re.fullmatch(r'\d{6}', str((s.get('values') or {}).get('tape_code') or '')):
        errs.append('rerun template needs values.tape_code (6 digits)')
    return errs


def upsert(s):
    errs = validate(s)
    if errs:
        return {'ok': False, 'errors': errs}
    rows = [r for r in load() if r.get('id') != s['id']]
    rows.append(s); save(rows)
    return {'ok': True, 'id': s['id']}


def delete(sid):
    save([r for r in load() if r.get('id') != sid])
    return {'ok': True}


def dates(s, start, days):
    rep = s.get('repeat') or {}
    lo = max(start, datetime.date.fromisoformat(s['from'])) if s.get('from') else start
    hi = start + datetime.timedelta(days=days)
    if s.get('until'):
        hi = min(hi, datetime.date.fromisoformat(s['until']))
    if not rep:
        d = datetime.date.fromisoformat(s['date'])
        return [d] if lo - datetime.timedelta(days=1) <= d <= hi else []
    out, d = [], lo - datetime.timedelta(days=1)
    while d <= hi:
        if rep['type'] == 'daily' or d.weekday() in (rep.get('days') or []):
            out.append(d)
        d += datetime.timedelta(days=1)
    return out


def expand(days=14, today=None):
    import catalog
    today = today or datetime.datetime.now(common.BKK).date()
    rows = []
    for s in load():
        for d in dates(s, today, days):
            v = s.get('values') or {}
            rows.append({'date': d.isoformat(), 'start': s['start'], 'code': f"{s['id']}-{catalog.be_code(d.isoformat())}",
                         'tape_code': str(v.get('tape_code') or ''), 'title': v.get('title', ''), 'description': v.get('description', ''),
                         'scroll_text': v.get('scroll_text', ''), 'cover': v.get('cover', ''), 'video': v.get('video', ''),
                         'enabled': '1' if s.get('enabled') else '0', 'dry_run': '0' if s.get('dry_run') is False else '1',
                         'note': f"schedule {s['id']} {s.get('name', '')}", 'play_limit_s': str(v.get('play_limit_s') or ''),
                         'restore_obs': str(v.get('restore_obs') or ''), 'template': s.get('template') or 'rerun',
                         'schedule_id': s['id'], 'values': v})
    return rows
