"""v3.7 tape database editor (GUI menu "ฐานข้อมูลเทป"). Extends the existing storage instead of forking it:

  * stream_list.xlsx/.csv stays read-only (never written).
  * New tapes     -> a full record in tapes_local.json (same columns as stream_list, Source 'app')   [texttpl.add_record path]
  * Edited tapes  -> an *edit record* in tapes_local.json that holds only the changed columns ('_edit': true);
                     catalog.load_catalog applies it on top of the xlsx row, so the engine, the text templates and the
                     plan editor all see the edited values. Setting a column back to its stream_list value drops it.
  * Every write goes through catalog.save_local_tapes (timestamped backup first, atomic write).
  * Nothing here ever deletes or modifies a video / cover file; "delete" only removes records.
"""
import os, re, json, time, hashlib, datetime
from pathlib import Path
import common, catalog, texttpl

CODE_COL = catalog.CODE_COL
# GUI field -> database column (editable ones)
FIELDS = {'topic': 'Short title', 'type': 'Type', 'duration': 'Length', 'description': 'Description',
          'video': 'Video file path', 'cover': 'Cover path', 'note': 'Notes'}
DATE_FIELDS = {'date_th': 'Recording date (Thai)', 'day': 'Day'}
LABEL_TH = {'topic': 'หัวข้อ (Short title)', 'type': 'ประเภท', 'duration': 'ความยาว', 'description': 'คำอธิบาย (เนื้อหา)',
            'video': 'ไฟล์วิดีโอ', 'cover': 'ไฟล์ปก', 'note': 'หมายเหตุ', 'date_th': 'วันที่บันทึก (ข้อความไทย)', 'day': 'วัน (ย่อ)'}
THAI_MONTHS = ['มกราคม', 'กุมภาพันธ์', 'มีนาคม', 'เมษายน', 'พฤษภาคม', 'มิถุนายน', 'กรกฎาคม', 'สิงหาคม', 'กันยายน', 'ตุลาคม', 'พฤศจิกายน', 'ธันวาคม']
THAI_DAYS = ['จันทร์', 'อังคาร', 'พุธ', 'พฤหัสบดี', 'ศุกร์', 'เสาร์', 'อาทิตย์']
EN_DAYS = ['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN']
MAX_DESC = 20000


class TapeError(Exception):
    def __init__(self, msg, th=None, code=400, extra=None):
        super().__init__(msg)
        self.th, self.code, self.extra = th or msg, code, extra or {}


# ---------------------------------------------------------------- date <-> code (Buddhist-year yymmdd)
def code_to_date(code):
    """'691010' -> date(2026,10,10). yy>=40 -> BE 25yy, else BE 26yy (so 00-39 = 2600-2639 = 2057-2096)."""
    if not re.fullmatch(r'\d{6}', code or ''):
        raise ValueError('code must be 6 digits yymmdd (BE)')
    yy, mm, dd = int(code[:2]), int(code[2:4]), int(code[4:])
    be = (2500 if yy >= 40 else 2600) + yy
    return datetime.date(be - 543, mm, dd)          # ValueError for impossible dates


def date_to_code(iso):
    d = datetime.date.fromisoformat(iso)
    return f'{(d.year + 543) % 100:02d}{d.month:02d}{d.day:02d}'


def date_fields(code):
    d = code_to_date(code)
    be = d.year + 543
    return {'code': code, 'iso': d.isoformat(), 'be_year': be,
            'date_th': f'วัน{THAI_DAYS[d.weekday()]}ที่ {d.day} {THAI_MONTHS[d.month - 1]} พ.ศ.{be}',
            'day': f'{EN_DAYS[d.weekday()]} ({THAI_DAYS[d.weekday()]})'}


def date_info(code='', iso=''):
    if iso:
        code = date_to_code(iso)
    return date_fields(code)


# ---------------------------------------------------------------- reading
def _base():
    return catalog.load_catalog(overlay=False)[0]


def _local():
    return catalog.load_local_tapes()


def _clean(row):
    return {k: v for k, v in row.items() if not k.startswith('_')}


def _norm_len(dur):
    dur = (dur or '').strip().upper()
    if not dur:
        return ''
    h, m = catalog.length_hm_from(dur)
    return (f'{h}H{m:02d}M' if h else f'{m}M') if m is not None else dur


def _current_fields(row):
    """Editable values of a (merged) catalog row."""
    f = {k: str(row.get(col) or '') for k, col in FIELDS.items()}
    for k in ('video', 'cover'):
        if f[k].upper().startswith('NOT FOUND'):
            f[k] = ''
    f.update({k: str(row.get(col) or '') for k, col in DATE_FIELDS.items()})
    return f


def _hash(code, row):
    f = _current_fields(row) if row else {}
    return hashlib.sha1(json.dumps([code, f, (row or {}).get('Source')], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _row(code):
    cat, _ = catalog.load_catalog()
    return cat.get(code)


def entry(code):
    """Everything the editor needs for one tape (merged row, original stream_list values, media found, flags)."""
    if not re.fullmatch(r'\d{6}', code or ''):
        raise TapeError('bad code', 'รหัสต้องเป็นเลข 6 หลัก (ปปดดวว พ.ศ.)')
    row = _row(code)
    if row is None:
        raise TapeError(f'tape {code} not in database', 'ไม่พบเทปนี้ในฐานข้อมูล', 404)
    base = _base().get(code)
    cur = _current_fields(row)
    try:
        df = date_fields(code)
    except ValueError:
        df = None
    media = {k: catalog.find_media(code, k) for k in ('video', 'cover')}
    return {'code': code, 'exists': True, 'source': row.get('Source') or 'stream_list', 'edited_cols': row.get('_edited_cols') or [],
            'in_stream_list': base is not None, 'fields': cur,
            'original': _current_fields(base) if base is not None else None,
            'status': row.get('Status', ''), 'times_streamed': row.get('Times already streamed', ''), 'last_live': row.get('Last live date', ''),
            'restream_title': row.get('Restream title', ''),
            'date': df, 'date_consistent': bool(df) and df['date_th'] == cur['date_th'] and df['day'] == cur['day'],
            'videos': media['video']['candidates'], 'covers': media['cover']['candidates'],
            'media_warnings': media['video']['warnings'] + media['cover']['warnings'],
            'detected_length': _detect_len(cur['video'] or media['video']['path']), 'hash': _hash(code, row)}


def _detect_len(path):
    h, m = catalog.length_hm_from(os.path.basename(path or ''))
    return (f'{h}H{m:02d}M' if h else f'{m}M') if m is not None else ''


def new_entry(code='', iso=''):
    """Defaults for a new tape; the code and the date are derived from each other."""
    if iso:
        code = date_to_code(iso)
    if code and _row(code):
        raise TapeError('exists', f'รหัส {code} มีอยู่แล้ว — เปิดแก้ไขแทน', 409)
    df = date_fields(code) if code else None
    media = {k: catalog.find_media(code, k) for k in ('video', 'cover')} if code else None
    return {'code': code, 'exists': False, 'date': df, 'fields': {k: '' for k in list(FIELDS) + list(DATE_FIELDS)},
            'videos': media['video']['candidates'] if media else [], 'covers': media['cover']['candidates'] if media else [],
            'media_warnings': (media['video']['warnings'] + media['cover']['warnings']) if media else []}


def listing(q='', source='all', year='', offset=0, limit=30, sort='code_desc'):
    cat, src = catalog.load_catalog()
    q = (q or '').strip().lower()
    rows = []
    for code, r in cat.items():
        s = r.get('Source') or 'stream_list'
        if source == 'edited' and s != 'stream_list+edit':
            continue
        if source == 'app' and s != 'app':
            continue
        if source == 'changed' and s == 'stream_list':
            continue
        if source == 'nodesc' and (r.get('Description') or '').strip():
            continue
        if year and not code.startswith(str(year)):
            continue
        if q:
            hay = ' '.join(str(r.get(k) or '') for k in ('Short title', 'Recording date (Thai)', 'Type', 'Description', 'Notes', 'Day')).lower()
            if q not in code and q not in hay:
                continue
        b = texttpl._row_brief(code, r)
        b['edited'] = s != 'stream_list'
        b['edited_cols'] = r.get('_edited_cols') or []
        rows.append(b)
    rev = sort != 'code_asc'
    rows.sort(key=lambda x: x['tape_code'], reverse=rev)
    years = sorted({c[:2] for c in cat}, reverse=True)
    return {'source': src, 'total': len(rows), 'offset': int(offset), 'rows': rows[int(offset):int(offset) + int(limit)], 'years': years,
            'counts': {'all': len(cat), 'edited': sum(1 for r in cat.values() if r.get('Source') == 'stream_list+edit'),
                       'app': sum(1 for r in cat.values() if r.get('Source') == 'app')}}


# ---------------------------------------------------------------- validation + diff
def _bad_chars(s):
    return '\0' in s


def _validate(code, new, fields, is_new, cur_row, cur=None):
    errs, warns = [], []
    if not re.fullmatch(r'\d{6}', code or ''):
        errs.append('รหัสเทปต้องเป็นเลข 6 หลัก (ปปดดวว ปี พ.ศ. 2 หลัก)')
        return errs, warns
    try:
        d = code_to_date(code)
        if d > datetime.date.today() + datetime.timedelta(days=1):
            warns.append(f'วันที่ {d.isoformat()} อยู่ในอนาคต — ตรวจรหัสอีกครั้ง')
    except ValueError:
        errs.append('รหัสเทปไม่ใช่วันที่ที่มีจริง (เช่น เดือน 13 หรือวัน 31 ของเดือนที่มี 30 วัน)')
    if not (new.get('topic') or '').strip():
        errs.append('ต้องมีหัวข้อ (Short title)')
    for k, mx in (('topic', 200), ('type', 120), ('note', 500)):
        v = new.get(k) or ''
        if '\n' in v or '\r' in v:
            errs.append(f'{LABEL_TH[k]}: ห้ามขึ้นบรรทัดใหม่')
        if len(v) > mx:
            errs.append(f'{LABEL_TH[k]}: ยาวเกิน {mx} ตัวอักษร')
        if _bad_chars(v):
            errs.append(f'{LABEL_TH[k]}: มีอักขระที่ไม่อนุญาต')
    dur = new.get('duration') or ''
    if dur and not re.fullmatch(r'(\d+H)?\d+M', dur.upper()):
        errs.append('ความยาวต้องเป็นรูปแบบ 1H23M หรือ 45M')
    elif dur:
        h, m = catalog.length_hm_from(dur.upper())
        if 'H' in dur.upper() and m >= 60:
            errs.append('ความยาว: นาทีต้องน้อยกว่า 60 เมื่อมีชั่วโมง (เช่น 1H05M)')
    desc = new.get('description') or ''
    if len(desc) > MAX_DESC:
        errs.append(f'คำอธิบายยาวเกิน {MAX_DESC} ตัวอักษร')
    if _bad_chars(desc):
        errs.append('คำอธิบายมีอักขระที่ไม่อนุญาต')
    if not desc.strip():
        warns.append('ไม่มีคำอธิบาย — ระบบจะสร้างคำอธิบายอัตโนมัติจากแม่แบบ (description_generated)')
    if re.match(r'^\s*RERUN\d{6}', desc):
        warns.append('คำอธิบายขึ้นต้นด้วย RERUN<รหัส> อยู่แล้ว — แม่แบบจะเติม “RERUN{code}” ให้เอง ควรตัดออกเพื่อไม่ให้ซ้ำ')
    for k, exts, th in (('video', catalog.VIDEO_EXT, 'ไฟล์วิดีโอ'), ('cover', catalog.IMAGE_EXT, 'ไฟล์ปก')):
        v = new.get(k) or ''
        if not v or (cur is not None and not is_new and v == (cur.get(k) or '')):
            continue                       # only check paths the user is changing (old stream_list paths stay as they are)
        if '\n' in v or '\r' in v or _bad_chars(v) or len(v) > 1024:
            errs.append(f'{th}: พาธไม่ถูกต้อง')
            continue
        if not v.lower().endswith(exts):
            errs.append(f'{th}: นามสกุลต้องเป็น {", ".join(exts)}')
            continue
        if v.startswith('ssh://'):
            import sshstore
            pid, rp = sshstore.split_ssh_path(v)
            if not pid:
                errs.append(f'{th}: พาธ ssh:// ไม่ถูกต้อง')
            elif not sshstore.cache_path(pid, rp).is_file():
                warns.append(f'{th}: อยู่บนเซิร์ฟเวอร์ SSH และยังไม่ได้ดึงมาที่เครื่อง — OBS จะเล่นไม่ได้จนกว่าจะดึงไฟล์ (ที่เก็บวิดีโอ → ดึงไฟล์)')
        elif not os.path.isabs(v) and not re.match(r'^[A-Za-z]:[\\/]', v):
            errs.append(f'{th}: ต้องเป็นพาธเต็ม (ขึ้นต้นด้วย / หรือ C:\\)')
        elif not os.path.isfile(v):
            warns.append(f'{th}: ไม่พบไฟล์นี้บนเครื่องนี้ ({v}) — จะยังใช้เล่นจริงไม่ได้ที่เครื่องนี้')
        if not os.path.basename(v.replace('\\', '/')).startswith(f'RERUN{code}'):
            warns.append(f'{th}: ชื่อไฟล์ไม่ได้ขึ้นต้นด้วย RERUN{code} — ตัวค้นหาอัตโนมัติจะไม่เจอ (แต่ไฟล์ที่เลือกไว้ในฐานข้อมูลถูกใช้ก่อนเสมอ)')
    if cur_row is not None and not is_new:
        df = date_fields(code) if not errs else None
        if df and (df['date_th'] != (cur_row.get('Recording date (Thai)') or '') or df['day'] != (cur_row.get('Day') or '')) and 'date_th' not in fields:
            warns.append('ข้อความวันที่ในฐานข้อมูลไม่ตรงกับรหัสเทป — กด “ปรับข้อความวันที่ให้ตรงรหัส” เพื่อแก้')
    return errs, warns


def _proposal(code, fields):
    """Compute the change set for saving `fields` (dict of GUI field names) on tape `code`."""
    fields = {k: (v if isinstance(v, str) else ('' if v is None else str(v))) for k, v in (fields or {}).items() if k in FIELDS or k in DATE_FIELDS or k == 'fix_date'}
    row = _row(code)
    base = _base().get(code)
    is_new = row is None
    if is_new:
        cur = {k: '' for k in list(FIELDS) + list(DATE_FIELDS)}
    else:
        cur = _current_fields(row)
    new = dict(cur)

    def norm(k, v):
        v = (v or '').replace('\r\n', '\n').replace('\r', '\n')
        if k == 'description':
            return v.strip('\n ').rstrip()
        v = v.strip()
        return _norm_len(v) if k == 'duration' else v
    for k, v in fields.items():
        if k in FIELDS:
            n = norm(k, v)
            new[k] = cur[k] if n == norm(k, cur[k]) else n       # untouched text is never rewritten (no spurious diffs)
    if is_new or fields.get('fix_date'):
        try:
            df = date_fields(code)
            new['date_th'], new['day'] = df['date_th'], df['day']
        except ValueError:
            pass
    errs, warns = _validate(code, new, fields, is_new, row, cur)
    changes = []
    order = ['date_th', 'day', 'topic', 'type', 'duration', 'description', 'video', 'cover', 'note']
    for k in order:
        if (cur.get(k) or '') != (new.get(k) or ''):
            changes.append({'field': k, 'label': LABEL_TH[k], 'old': cur.get(k) or '', 'new': new.get(k) or ''})
    kind = 'new' if is_new else ('edit-app' if (row.get('Source') == 'app') else 'edit-xlsx')
    h = hashlib.sha1(json.dumps([code, kind, new], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    return {'code': code, 'is_new': is_new, 'kind': kind, 'changes': changes, 'errors': errs, 'warnings': warns, 'new': new, 'current': cur,
            'row': row, 'base': base, 'base_hash': _hash(code, row) if row else None, 'proposal_hash': h}


def diff(code, fields):
    p = _proposal(code, fields)
    return {'code': code, 'is_new': p['is_new'], 'kind': p['kind'], 'changes': p['changes'], 'errors': p['errors'], 'warnings': p['warnings'],
            'ok': not p['errors'] and bool(p['changes']), 'unchanged': not p['changes'] and not p['errors'],
            'base_hash': p['base_hash'], 'proposal_hash': p['proposal_hash'],
            'will_backup': (common.DATA / catalog.LOCAL_DB).is_file(),
            'note_th': {'new': 'เพิ่มเทปใหม่ในฐานข้อมูลของแอป (ไม่แตะไฟล์ stream_list)', 'edit-xlsx': 'บันทึกเป็น “ส่วนที่แก้ไข” ทับค่าจาก stream_list (ไฟล์ stream_list ไม่ถูกแก้ ย้อนกลับได้)',
                        'edit-app': 'แก้รายการที่เพิ่มในแอป'}[p['kind']]}


def _record_for_save(p, code):
    new, base = p['new'], p['base']
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    if p['kind'] in ('new', 'edit-app'):
        old = {}
        if p['kind'] == 'edit-app':
            old = next((r for r in _local() if str(r.get(CODE_COL)) == code and not r.get('_edit')), {})
        rec = dict(old)
        for k, col in list(FIELDS.items()) + list(DATE_FIELDS.items()):
            rec[col] = new[k]
        rec[CODE_COL] = code
        rec.setdefault('Added', now)
        rec.setdefault('Status', 'added in app')
        rec['Edited'] = now
        return rec
    # edit-xlsx: store only columns that differ from the stream_list row
    orig = _current_fields(base)
    old = next((r for r in _local() if str(r.get(CODE_COL)) == code and r.get('_edit')), {})
    rec = {CODE_COL: code, '_edit': True}
    for k, col in list(FIELDS.items()) + list(DATE_FIELDS.items()):
        if new[k] != orig[k]:
            rec[col] = new[k]
    if len(rec) <= 2:
        return None                                    # everything equals stream_list again -> drop the edit record
    rec['Edited'] = now
    return rec


def _audit(action, code, detail):
    try:
        with open(common.DATA / 'tapedb_audit.log', 'a', encoding='utf-8') as f:
            f.write(json.dumps({'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'action': action, 'code': code, **detail}, ensure_ascii=False) + '\n')
    except OSError:
        pass


def save(code, fields, proposal_hash='', base_hash=None, confirm=False):
    if confirm is not True:
        raise TapeError('confirm required', 'ต้องยืนยันการบันทึก (ดูความต่างแล้วกดยืนยัน)', 400)
    p = _proposal(code, fields)
    if p['errors']:
        raise TapeError('validation failed', 'ข้อมูลยังไม่ถูกต้อง: ' + '; '.join(p['errors']), 400, {'errors': p['errors'], 'warnings': p['warnings']})
    if not proposal_hash or proposal_hash != p['proposal_hash'] or (base_hash or None) != p['base_hash']:
        raise TapeError('stale confirmation', 'ข้อมูลเปลี่ยนไปตั้งแต่ตอนดูความต่าง (หรือยังไม่ได้ดูความต่าง) — ดูความต่างอีกครั้งก่อนบันทึก', 409, {'proposal_hash': p['proposal_hash']})
    if not p['changes']:
        return {'ok': True, 'unchanged': True, 'code': code}
    rec = _record_for_save(p, code)
    local = [r for r in _local() if not (str(r.get(CODE_COL)) == code and bool(r.get('_edit')) == (p['kind'] == 'edit-xlsx'))]
    if rec is not None:
        local.append(rec)
    bak = catalog.save_local_tapes(local)
    _audit('save', code, {'kind': p['kind'], 'fields': [c['field'] for c in p['changes']], 'backup': bak.name if bak else None})
    return {'ok': True, 'code': code, 'kind': p['kind'], 'changed': [c['field'] for c in p['changes']], 'backup': bak.name if bak else None,
            'entry': entry(code)}


def delete(code, confirm_text=''):
    """Strong-confirm delete: confirm_text must be exactly 'DELETE <code>'. Removes only database records; stream_list rows
    can only be reverted to their original values; video/cover files are never touched."""
    if confirm_text != f'DELETE {code}':
        raise TapeError('confirm text mismatch', f'พิมพ์ยืนยันให้ตรง: DELETE {code}', 400)
    row = _row(code)
    if row is None:
        raise TapeError('not found', 'ไม่พบเทปนี้', 404)
    local = _local()
    keep = [r for r in local if str(r.get(CODE_COL)) != code]
    if len(keep) == len(local):
        raise TapeError('in stream_list', 'เทปนี้อยู่ในไฟล์ stream_list (แอปไม่แก้/ลบไฟล์นั้น) และยังไม่มีส่วนที่แก้ไขในแอปให้ย้อนกลับ', 409)
    bak = catalog.save_local_tapes(keep)
    reverted = code in _base()
    _audit('delete' if not reverted else 'revert', code, {'backup': bak.name if bak else None})
    return {'ok': True, 'code': code, 'removed': len(local) - len(keep), 'reverted_to_stream_list': reverted,
            'backup': bak.name if bak else None, 'files_untouched': True}


# ---------------------------------------------------------------- preview
def _live_code(live_code=''):
    if re.fullmatch(r'\d{6}', live_code or ''):
        return live_code
    try:
        rows = [r for r in catalog.load_plan() if r.get('date') and r['date'] >= datetime.date.today().isoformat() and r.get('enabled', '1') not in ('0', 'false')]
        rows.sort(key=lambda r: r['date'])
        if rows:
            return rows[0].get('code') or catalog.be_code(rows[0]['date'])
    except Exception:
        pass
    return catalog.be_code(datetime.datetime.now(common.BKK).date().isoformat())


def preview(code, fields, live_code=''):
    p = _proposal(code, fields) if re.fullmatch(r'\d{6}', code or '') else None
    if p is None:
        raise TapeError('bad code', 'รหัสเทปต้องเป็นเลข 6 หลัก')
    row = dict(p['row'] or {})
    for k, col in list(FIELDS.items()) + list(DATE_FIELDS.items()):
        row[col] = p['new'][k]
    video = p['new']['video']
    if not video:
        video = (catalog.find_media(code, 'video').get('path') or '')
    elif video.startswith('ssh://'):
        import sshstore
        pid, rp = sshstore.split_ssh_path(video)
        cp = sshstore.cache_path(pid, rp) if pid else None
        video = str(cp) if cp and cp.is_file() else video
    lc = _live_code(live_code)
    r = catalog.render_texts(lc, code, row, video)
    r.update(live_code=lc, tape_code=code, errors=p['errors'], warnings=p['warnings'], changes=len(p['changes']),
             length_source='ชื่อไฟล์วิดีโอ' if (video and catalog.length_hm_from(os.path.basename(video))[1] is not None) else ('ฐานข้อมูล' if p['new']['duration'] else ''))
    return r


# ---------------------------------------------------------------- backups
def backups():
    out = []
    for f in sorted(common.DATA.glob(catalog.LOCAL_DB + '.bak-*'), reverse=True)[:100]:
        try:
            n = len(json.load(open(f, encoding='utf-8')))
        except Exception:
            n = None
        out.append({'name': f.name, 'size': f.stat().st_size, 'modified': int(f.stat().st_mtime), 'records': n})
    return {'dir': str(common.DATA), 'file': catalog.LOCAL_DB, 'backups': out}


def restore(name, confirm_text=''):
    if not re.fullmatch(re.escape(catalog.LOCAL_DB) + r'\.bak-[0-9\-]+', name or ''):
        raise TapeError('bad backup name', 'ชื่อไฟล์สำรองไม่ถูกต้อง')
    if confirm_text != 'RESTORE':
        raise TapeError('confirm', 'พิมพ์ยืนยัน RESTORE', 400)
    f = common.DATA / name
    if not f.is_file():
        raise TapeError('not found', 'ไม่พบไฟล์สำรอง', 404)
    rows = json.load(open(f, encoding='utf-8'))
    if not isinstance(rows, list):
        raise TapeError('bad backup', 'ไฟล์สำรองเสีย')
    bak = catalog.save_local_tapes(rows)      # the current file is backed up first
    _audit('restore', '-', {'from': name, 'backup_of_current': bak.name if bak else None})
    return {'ok': True, 'restored': name, 'records': len(rows), 'backup_of_current': bak.name if bak else None}


# ---------------------------------------------------------------- thumbnails (read-only, allow-listed)
THUMB_MAX = 15 * 1024 * 1024
CTYPE = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png'}


def _allowed_roots():
    import sshstore
    roots = []
    for loc in catalog.load_locations():
        p = (loc.get('path') or '')
        if p and not p.startswith('ssh://'):
            roots.append(os.path.realpath(p))
    roots.append(os.path.realpath(str(sshstore.cache_dir())))
    return roots


def thumb(path):
    """Return (bytes, content-type) for a cover image: must be an image file inside a configured location, the ssh cache,
    or the cover chosen for a tape in the database."""
    if not path or '\0' in path or len(path) > 1024:
        raise TapeError('bad path', 'พาธไม่ถูกต้อง')
    ext = os.path.splitext(path)[1].lower()
    if ext not in CTYPE:
        raise TapeError('not an image', 'ไม่ใช่ไฟล์รูป (jpg/png)')
    rp = os.path.realpath(path)
    ok = any(rp == r or rp.startswith(r + os.sep) for r in _allowed_roots())
    if not ok:
        cat, _ = catalog.load_catalog()
        ok = any(os.path.realpath(str(v.get('Cover path') or '')) == rp for v in cat.values() if v.get('Cover path'))
    if not ok:
        raise TapeError('outside allowed folders', 'ดูตัวอย่างได้เฉพาะไฟล์ในที่เก็บที่ตั้งค่าไว้', 403)
    if not os.path.isfile(rp):
        raise TapeError('not found', 'ไม่พบไฟล์', 404)
    if os.path.getsize(rp) > THUMB_MAX:
        raise TapeError('too large', 'ไฟล์ใหญ่เกินไปสำหรับตัวอย่าง', 413)
    return open(rp, 'rb').read(), CTYPE[ext]
