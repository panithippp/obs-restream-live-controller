"""Text (wording) templates for the plan editor + the tape database (stream_list.xlsx + app overlay).

Text templates
  builtin  : the keys of templates.json (title, description, description_generated, scroll_text, share, cover_text)
             id "builtin:<key>" - saving one edits templates.json (a .bak is kept).
  library  : user templates in <data>/text_templates.json  [{id, field, name, text, scope}]
  field    : title | description | share | scroll_text | cover_text
  scope    : "rerun" (default; RERUN wording rules are enforced on save) | "any" (rules only warn)
Rules (user rule 23 Nov 2026): title, description and share text start with RERUN<code>;
the OBS scroll text starts with "เทปบันทึก" and has no RERUN code.

Database
  search(q)  : stream_list.xlsx rows + app overlay rows (tapes_local.json), by tape code, date, topic, type
  add_record : append a new tape to tapes_local.json (duplicate code -> refused; the xlsx is never written)
"""
import re, os, time, uuid, json
import common, catalog
from common import read_json, write_json, atomic_write

FIELDS = ('title', 'description', 'share', 'scroll_text', 'cover_text')
FIELD_TH = {'title': 'ชื่อไลฟ์', 'description': 'คำอธิบาย', 'share': 'ข้อความแชร์', 'scroll_text': 'ข้อความวิ่ง OBS',
            'cover_text': 'ข้อความบนปก'}
BUILTIN_FIELD = {'title': 'title', 'description': 'description', 'description_generated': 'description',
                 'scroll_text': 'scroll_text', 'share': 'share', 'cover_text': 'cover_text'}
BUILTIN_NAME = {'title': 'ชื่อไลฟ์ RERUN (มาตรฐาน)', 'description': 'คำอธิบาย RERUN จากฐานข้อมูล (มาตรฐาน)',
                'description_generated': 'คำอธิบาย RERUN สร้างจากหัวข้อ/ความยาว (เมื่อไม่มีคำอธิบายในฐานข้อมูล)',
                'scroll_text': 'ข้อความวิ่ง OBS (มาตรฐาน)', 'share': 'ข้อความแชร์ (มาตรฐาน)', 'cover_text': 'ข้อความบนปก'}
VAR_TH = {'code': 'รหัสไลฟ์ (ปปดดวว ของวันไลฟ์)', 'tape_code': 'รหัสเทป (วันบันทึก)', 'tape': 'รหัสเทป', 'topic': 'หัวข้อ',
          'date_th': 'วันที่บันทึก (ไทย)', 'day_th': 'วัน (ไทย)', 'type_th': 'ประเภท', 'length_hm': 'ความยาว (1H23M)',
          'length_th': 'ความยาว (ไทย)', 'duration': 'ความยาว', 'body': 'คำอธิบายในฐานข้อมูล', 'desc_footer': 'ท้ายคำอธิบาย (ลิงก์ช่อง)',
          'desc_first_para': 'ย่อหน้าแรกของคำอธิบาย', 'desc_first_para_nocode': 'ย่อหน้าแรก (ไม่มี RERUN)',
          'title': 'ชื่อไลฟ์', 'description': 'คำอธิบาย', 'scroll_text': 'ข้อความวิ่ง',
          'fb_link': 'ลิงก์ Facebook (เติมตอนไลฟ์)', 'yt_main_link': 'ลิงก์ YouTube ช่องหลัก (เติมตอนไลฟ์)',
          'yt_second_link': 'ลิงก์ YouTube ช่องที่สอง (เติมตอนไลฟ์)', 'date': 'วันที่ไลฟ์', 'start': 'เวลาเริ่ม'}
DERIVED = ('desc_first_para', 'desc_first_para_nocode', 'description', 'title', 'scroll_text')
BASE_VARS = ('topic', 'type_th', 'date_th', 'length_hm', 'length_th', 'body')
LIVE_VARS = ('fb_link', 'yt_main_link', 'yt_second_link')
VAR_RE = re.compile(r'\{([a-z_]+)\}')
ID_RE = re.compile(r'^[A-Za-z0-9_\-:]{1,48}$')


# ---------------------------------------------------------------- variable legend (v3.4)
# Which {variables} are really expanded where. Derived from catalog.tape_values / resolve_night (RERUN engine)
# and catalog.resolve_generic + flow.FlowRunner.vals (other lives). Nothing here is invented.
RERUN_BASE = ('code', 'tape_code', 'tape', 'topic', 'date_th', 'day_th', 'type_th', 'length_hm', 'length_th', 'duration', 'body', 'desc_footer')
RERUN_DERIVED = ('desc_first_para', 'desc_first_para_nocode')
RERUN_ALLOWED = {
    'title': RERUN_BASE,
    'description': RERUN_BASE,
    'scroll_text': RERUN_BASE + RERUN_DERIVED,
    'cover_text': RERUN_BASE + RERUN_DERIVED + ('title', 'description', 'scroll_text'),
    'share': RERUN_BASE + RERUN_DERIVED + ('title', 'description', 'scroll_text') + LIVE_VARS,
}
GENERIC_BASE = ('code', 'date', 'start', 'tape_code')
GENERIC_ALLOWED = {
    'title': GENERIC_BASE, 'description': GENERIC_BASE, 'scroll_text': GENERIC_BASE,
    'cover_text': GENERIC_BASE + ('title',), 'share': GENERIC_BASE + ('title', 'description') + LIVE_VARS,
}
VAR_GROUPS = [
    ('code', 'รหัสและวันที่ไลฟ์'), ('tape', 'ข้อมูลเทป (จากฐานข้อมูล)'), ('derived', 'ข้อความที่คำนวณจากข้อความอื่น'),
    ('live', 'เติมตอนไลฟ์จริง'), ('generic', 'เฉพาะไลฟ์ทั่วไป (ไม่ใช่ RERUN)')]
VAR_DOC = {
    'code': ('code', 'รหัสไลฟ์ (ปปดดวว)', 'วันที่ไลฟ์เป็น พ.ศ. 2 หลักท้าย + เดือน 2 หลัก + วัน 2 หลัก เช่น ไลฟ์วันที่ 30 พ.ย. 2569 = 691130 ใช้เป็น RERUN{code} นำหน้าชื่อและคำอธิบายเสมอ'),
    'date': ('code', 'วันที่ไลฟ์ (ค.ศ.-เดือน-วัน)', 'รูปแบบ YYYY-MM-DD ของวันที่ไลฟ์ เช่น 2026-11-30 (ใช้ได้เฉพาะไลฟ์ทั่วไป ไม่ใช่แม่แบบ RERUN)'),
    'start': ('code', 'เวลาเริ่มไลฟ์', 'เวลาเริ่มของคืนนั้น เช่น 20:55 (ใช้ได้เฉพาะไลฟ์ทั่วไป)'),
    'tape_code': ('tape', 'รหัสเทป (วันบันทึก ปปดดวว)', 'รหัส 6 หลักของเทปที่จะเล่น = วันที่อัดเทปแบบ พ.ศ. เหมือนรหัสไลฟ์ ตรงกับชื่อไฟล์วิดีโอ เช่น 690626'),
    'tape': ('tape', 'รหัสเทป (ชื่อย่อ)', 'ค่าเดียวกับ {tape_code}'),
    'topic': ('tape', 'หัวข้อเทป', 'คอลัมน์ "Short title" ของฐานข้อมูล stream_list (แก้คำผิดตามกฎ fixes แล้ว)'),
    'date_th': ('tape', 'วันที่บันทึก (ไทย)', 'วันที่อัดเทปเป็นข้อความไทย เช่น "วันศุกร์ที่ 26 มิถุนายน พ.ศ.2569"'),
    'day_th': ('tape', 'วันในสัปดาห์ (ไทย)', 'ตัดมาจาก {date_th} ส่วนก่อนคำว่า "ที่" เช่น "วันศุกร์"'),
    'type_th': ('tape', 'ประเภทเทป', 'เช่น "การสอน" จากคอลัมน์ Type'),
    'length_hm': ('tape', 'ความยาว (รูปแบบไฟล์)', 'อ่านจากชื่อไฟล์วิดีโอ (หรือฐานข้อมูล) เช่น 1H23M หรือ 45M'),
    'length_th': ('tape', 'ความยาว (ไทย)', 'เช่น "1 ชั่วโมง 23นาที" หรือ "45นาที"'),
    'duration': ('tape', 'ความยาว', 'ค่าเดียวกับ {length_hm}'),
    'body': ('tape', 'คำอธิบายเทปในฐานข้อมูล', 'คอลัมน์ Description ของฐานข้อมูล (ขึ้นต้น "เทปบันทึก…" ไม่มี RERUN)'),
    'desc_footer': ('tape', 'ท้ายคำอธิบาย (ลิงก์ Facebook/YouTube)', 'ข้อความท้ายคำอธิบายที่ตั้งไว้ในช่อง "ตั้งค่าขั้นสูง" ด้านล่าง'),
    'desc_first_para': ('derived', 'ย่อหน้าแรกของคำอธิบาย', 'ย่อหน้าแรกของคำอธิบายที่ได้จริง (มี RERUN{code} นำหน้า) ใช้ในข้อความแชร์'),
    'desc_first_para_nocode': ('derived', 'ย่อหน้าแรก (ตัด RERUN ออก)', 'เหมือน {desc_first_para} แต่ตัด RERUN<รหัส> ข้างหน้าออก ใช้เป็นข้อความวิ่ง OBS (ขึ้นต้น "เทปบันทึก")'),
    'title': ('derived', 'ชื่อไลฟ์ที่ได้', 'ชื่อไลฟ์หลังแทนค่าแล้ว ใช้ได้ในข้อความบนปกและข้อความแชร์'),
    'description': ('derived', 'คำอธิบายที่ได้', 'คำอธิบายหลังแทนค่าแล้ว ใช้ได้ในข้อความบนปกและข้อความแชร์'),
    'scroll_text': ('derived', 'ข้อความวิ่งที่ได้', 'ข้อความวิ่ง OBS หลังแทนค่าแล้ว ใช้ได้ในข้อความบนปกและข้อความแชร์'),
    'fb_link': ('live', 'ลิงก์ Facebook', 'ระบบเติมให้ตอนไลฟ์เมื่อได้ลิงก์จริง (ก่อนนั้นแสดงเป็น "(ลิงก์ยังไม่มา)") ใช้ได้เฉพาะข้อความแชร์'),
    'yt_main_link': ('live', 'ลิงก์ YouTube ช่องหลัก', 'เติมตอนไลฟ์ ใช้ได้เฉพาะข้อความแชร์'),
    'yt_second_link': ('live', 'ลิงก์ YouTube ช่องที่สอง', 'เติมตอนไลฟ์ ใช้ได้เฉพาะข้อความแชร์'),
}
for _k in ('date', 'start'):
    VAR_DOC[_k] = ('generic',) + VAR_DOC[_k][1:]
ALL_RERUN = set(RERUN_BASE) | set(RERUN_DERIVED) | {'title', 'description', 'scroll_text'} | set(LIVE_VARS)
ALL_GENERIC = set(GENERIC_BASE) | {'title', 'description'} | set(LIVE_VARS)
ALL_KNOWN = set(VAR_DOC)
DATE_CODE_HELP = [
    'รหัสวันที่ = ปี พ.ศ. 2 หลักท้าย + เดือน 2 หลัก + วัน 2 หลัก (ไม่มีขีด) เช่น 30 พ.ย. 2026 = พ.ศ. 2569 → 69 + 11 + 30 = 691130',
    '{code} คือรหัสของ “วันไลฟ์” ส่วน {tape_code} คือรหัสของ “วันที่อัดเทป” (ตรงกับชื่อไฟล์ เช่น 690626) ทั้งสองใช้รูปแบบเดียวกัน',
    'ชื่อไลฟ์ คำอธิบาย และข้อความแชร์ ต้องขึ้นต้นด้วย RERUN{code} (เช่น RERUN691130) · ข้อความวิ่ง OBS ต้องขึ้นต้นด้วย “เทปบันทึก” และห้ามมี RERUN',
]


def allowed_for(field, scope='rerun'):
    return set((RERUN_ALLOWED if scope != 'any' else GENERIC_ALLOWED).get(field, ()))


def check_vars(text, field, scope='rerun'):
    """Thai problems with the {variables} of a text: unknown names / names not expanded in this field."""
    ok = allowed_for(field, scope)
    unknown, unsupported = [], []
    for n in variables(text):
        if n in ok:
            continue
        (unsupported if n in ALL_KNOWN else unknown).append(n)
    msgs = []
    if unknown:
        msgs.append('ไม่รู้จักตัวแปร ' + ' '.join('{' + n + '}' for n in unknown) + ' — พิมพ์ผิดหรือเปล่า? เลือกจากปุ่ม “แทรกตัวแปร” จะไม่ผิด' +
                    ('' if scope != 'any' else ' (ถ้าเป็นค่าที่ตั้งเองในตาราง ให้แน่ใจว่ามีค่านั้นในตาราง)'))
    if unsupported:
        msgs.append('ตัวแปร ' + ' '.join('{' + n + '}' for n in unsupported) + ' ใช้ใน' + FIELD_TH.get(field, field) +
                    ' ไม่ได้ในการไลฟ์จริง (ระบบจะไม่แทนค่าให้)')
    return {'unknown': unknown, 'unsupported': unsupported, 'messages': msgs}


def _short(v, n=160):
    v = str(v if v is not None else '')
    return v if len(v) <= n else v[:n] + '…'


def variables_doc(date='', tape=''):
    """Legend for the GUI: every supported variable, where it works, and a live example."""
    import datetime
    today = datetime.datetime.now(common.BKK).date().isoformat()
    try:
        datetime.date.fromisoformat(date)
    except (TypeError, ValueError):
        date = today
    tape = tape or _sample_tape()
    code = catalog.be_code(date)
    vals, src, found = values_for(tape, code, '', {}, date)
    vals['start'] = '20:55'
    be = int(date[:4]) + 543
    out = []
    for name, (grp, label, desc) in VAR_DOC.items():
        ex = vals.get(name, '')
        if name in LIVE_VARS:
            ex = '(ลิงก์จริงเติมตอนไลฟ์)'
        out.append({'name': name, 'group': grp, 'label': label, 'desc': desc, 'example': _short(ex),
                    'rerun_fields': [f for f in FIELDS if name in RERUN_ALLOWED[f]],
                    'generic_fields': [f for f in FIELDS if name in GENERIC_ALLOWED[f]]})
    return {'date': date, 'code': code, 'tape_code': tape, 'tape_found': found, 'be_year': be,
            'date_code_example': f'{date} → พ.ศ. {be} → {str(be)[2:]} + {date[5:7]} + {date[8:10]} = {code}',
            'help': DATE_CODE_HELP, 'groups': [{'id': g, 'label': l} for g, l in VAR_GROUPS],
            'fields': {f: {'label': FIELD_TH[f], 'rerun': list(RERUN_ALLOWED[f]), 'generic': list(GENERIC_ALLOWED[f])} for f in FIELDS},
            'variables': out,
            'rules': ['ชื่อไลฟ์/คำอธิบาย/ข้อความแชร์ ขึ้นต้นด้วย RERUN' + code, 'ข้อความวิ่ง OBS ขึ้นต้นด้วย “เทปบันทึก” (ไม่มี RERUN<รหัส>)']}


def _name_taken(field, name, except_id=''):
    n = (name or '').strip().lower()
    return any(x['field'] == field and x['id'] != except_id and (x.get('name') or '').strip().lower() == n for x in list_templates())


def duplicate_template(tid, name=''):
    src = get_template(tid)
    name = (name or '').strip()[:80] or ((src.get('name') or tid) + ' (สำเนา)')
    if _name_taken(src['field'], name):
        return {'ok': False, 'errors': [f'มีแม่แบบชื่อ “{name}” อยู่แล้ว กรุณาตั้งชื่ออื่น']}
    lib = load_library()
    nid = f"{src['field']}_{uuid.uuid4().hex[:6]}"
    rec = {'id': nid, 'field': src['field'], 'name': name, 'text': src['text'], 'scope': src.get('scope') or 'rerun',
           'updated': common.iso()}
    atomic_write(_lib_path(), json.dumps(lib + [rec], ensure_ascii=False, indent=1))
    return {'ok': True, 'id': nid, 'name': name}


def rename_template(tid, name):
    name = (name or '').strip()[:80]
    if not name:
        return {'ok': False, 'errors': ['ชื่อแม่แบบว่าง']}
    if tid.startswith('builtin:'):
        return {'ok': False, 'errors': ['แม่แบบมาตรฐาน (★) เปลี่ยนชื่อไม่ได้ — ทำสำเนาแล้วตั้งชื่อใหม่ได้']}
    lib = load_library()
    cur = next((x for x in lib if x['id'] == tid), None)
    if not cur:
        return {'ok': False, 'errors': ['ไม่พบแม่แบบนี้']}
    if _name_taken(cur['field'], name, tid):
        return {'ok': False, 'errors': [f'มีแม่แบบชื่อ “{name}” อยู่แล้ว กรุณาตั้งชื่ออื่น']}
    cur['name'] = name; cur['updated'] = common.iso()
    atomic_write(_lib_path(), json.dumps(lib, ensure_ascii=False, indent=1))
    return {'ok': True, 'id': tid, 'name': name}


def form_options():
    """Choices for the GUI drop-downs (plan / schedule forms)."""
    import flow, schedules
    cat, src = catalog.load_catalog()
    tapes = []
    for code in sorted(cat, reverse=True):
        r = cat[code]
        vp = (r.get('Video file path') or '')
        tapes.append({'code': code, 'topic': r.get('Short title', ''), 'date_th': r.get('Recording date (Thai)', ''),
                      'length': r.get('Length', ''), 'times_streamed': r.get('Times already streamed', ''),
                      'last_live': r.get('Last live date', ''), 'type': r.get('Type', ''),
                      'db_video': bool(vp) and not vp.upper().startswith('NOT FOUND')})
    starts = ['20:55', '20:25']
    for r in list(catalog.load_plan()) + list(schedules.load()):
        s = (r.get('start') or '')[:5]
        if re.fullmatch(r'\d\d:\d\d', s) and s not in starts:
            starts.append(s)
    return {'tapes': tapes, 'tape_source': src, 'standard_starts': ['20:55', '20:25'], 'starts': starts,
            'stream_templates': flow.list_templates(), 'default_template': catalog.default_template(),
            'text_templates': [{'id': x['id'], 'field': x['field'], 'name': x['name'], 'builtin': x.get('builtin', False)}
                               for x in list_templates()],
            'plan_codes': [catalog.run_code(r) for r in catalog.load_plan()],
            'schedule_ids': [s.get('id') for s in schedules.load()]}


def _lib_path():
    return common.DATA / 'text_templates.json'


def load_library():
    return read_json(_lib_path(), []) or []


def variables(text):
    out = []
    for v in VAR_RE.findall(text or ''):
        if v not in out:
            out.append(v)
    return out


def list_templates(field=None):
    t = catalog.load_templates()
    out = []
    for k, f in BUILTIN_FIELD.items():
        if k in t and isinstance(t[k], str):
            out.append({'id': f'builtin:{k}', 'field': f, 'name': BUILTIN_NAME[k], 'text': t[k], 'builtin': True,
                        'scope': 'rerun', 'variables': variables(t[k])})
    for x in load_library():
        out.append(dict(x, builtin=False, variables=variables(x.get('text', ''))))
    return [x for x in out if not field or x['field'] == field]


def get_template(tid):
    for x in list_templates():
        if x['id'] == tid:
            return x
    raise KeyError(f'text template {tid} not found')


def check_rules(field, text, code):
    """RERUN wording rules on a rendered text. Returns a list of Thai/English messages."""
    w = []
    pre = 'RERUN' + (code or '')
    first = catalog.first_para(text)
    if field in ('title', 'description') and not text.startswith(pre):
        w.append(f'{FIELD_TH[field]} ต้องขึ้นต้นด้วย {pre} (must start with {pre})')
    if field == 'share' and not first.startswith(pre):
        w.append(f'ข้อความแชร์ต้องขึ้นต้นด้วย {pre} (share text must start with {pre})')
    if field == 'scroll_text':
        if not text.startswith('เทปบันทึก'):
            w.append('ข้อความวิ่งต้องขึ้นต้นด้วย "เทปบันทึก" (scroll text must start with เทปบันทึก)')
        if 'RERUN' in text:
            w.append('ข้อความวิ่งห้ามมี RERUN (scroll text must not contain RERUN)')
    return w


def _sample_tape():
    cat, _ = catalog.load_catalog()
    for code, r in cat.items():
        if (r.get('Description') or '').startswith('เทปบันทึก') and r.get('Short title'):
            return code
    return next(iter(cat), '')


def save_template(b):
    field = b.get('field')
    if field not in FIELDS:
        raise ValueError(f'field must be one of {FIELDS}')
    text = b.get('text') or ''
    if not text.strip():
        raise ValueError('text is empty')
    scope = b.get('scope') or 'rerun'
    # check the rules on a real sample render (RERUN wording rules)
    sample = render(text, field, {}, tape_code=b.get('sample_tape') or _sample_tape(), code='691231', scope=scope)
    errs = [] if scope == 'any' else list(sample['rule_warnings']) + list(sample['var_messages'])
    if not str(b.get('id') or '').startswith('builtin:') and _name_taken(field, b.get('name') or '', b.get('id') or ''):
        errs.append(f"มีแม่แบบชื่อ “{b.get('name')}” ในช่อง{FIELD_TH[field]}อยู่แล้ว กรุณาตั้งชื่ออื่น")
    if errs:
        return {'ok': False, 'errors': errs, 'sample': sample['text']}
    tid = b.get('id') or ''
    if tid.startswith('builtin:'):
        key = tid.split(':', 1)[1]
        if key not in BUILTIN_FIELD:
            raise ValueError('unknown builtin template')
        t = catalog.load_templates()
        p = common.DATA / 'templates.json'
        if p.exists():
            atomic_write(common.DATA / 'templates.json.bak', p.read_text(encoding='utf-8'))
        t[key] = text
        catalog.save_templates(t)
        return {'ok': True, 'id': tid, 'sample': sample['text'], 'warnings': list(sample['rule_warnings']) + list(sample['var_messages'])}
    lib = load_library()
    if not tid:
        tid = f'{field}_{uuid.uuid4().hex[:6]}'
    if not ID_RE.match(tid):
        raise ValueError('bad id')
    rec = {'id': tid, 'field': field, 'name': (b.get('name') or tid)[:80], 'text': text, 'scope': scope,
           'updated': common.iso() if hasattr(common, 'iso') else time.strftime('%Y-%m-%dT%H:%M:%S')}
    lib = [x for x in lib if x['id'] != tid] + [rec]
    atomic_write(_lib_path(), json.dumps(lib, ensure_ascii=False, indent=1))
    return {'ok': True, 'id': tid, 'sample': sample['text'], 'warnings': list(sample['rule_warnings']) + list(sample['var_messages'])}


def delete_template(tid):
    if tid.startswith('builtin:'):
        raise ValueError('builtin templates cannot be deleted (edit them instead)')
    lib = load_library()
    keep = [x for x in lib if x['id'] != tid]
    atomic_write(_lib_path(), json.dumps(keep, ensure_ascii=False, indent=1))
    return {'ok': True, 'deleted': len(lib) - len(keep)}


# ---------------------------------------------------------------- database
def _row_brief(code, r):
    return {'tape_code': code, 'date_th': r.get('Recording date (Thai)', ''), 'topic': r.get('Short title', ''),
            'type': r.get('Type', ''), 'length': r.get('Length', ''), 'times_streamed': r.get('Times already streamed', ''),
            'last_live': r.get('Last live date', ''), 'status': r.get('Status', ''),
            'has_description': bool((r.get('Description') or '').strip()), 'source': r.get('Source') or 'stream_list',
            'video_path': r.get('Video file path', ''), 'cover_path': r.get('Cover path', '')}


def search(q='', limit=30):
    cat, src = catalog.load_catalog()
    q = (q or '').strip()
    out = []
    for code, r in cat.items():
        hay = ' '.join(str(r.get(k) or '') for k in ('Recording date (Thai)', 'Short title', 'Type', 'Restream title', 'Day', 'Notes'))
        if not q or code.startswith(q) or q in code or q.lower() in hay.lower():
            out.append(_row_brief(code, r))
    out.sort(key=lambda x: (not x['tape_code'].startswith(q) if q else False, x['tape_code']), reverse=not q)
    return {'source': src, 'total': len(out), 'rows': out[:int(limit)]}


def tape(code):
    cat, _ = catalog.load_catalog()
    r = cat.get(code)
    if not r:
        raise KeyError(f'tape {code} not in database')
    v = catalog.find_media(code, 'video')
    c = catalog.find_media(code, 'cover')
    return dict(_row_brief(code, r), description=r.get('Description', ''),
                videos=v['candidates'], covers=c['candidates'], media_warnings=v['warnings'] + c['warnings'])


def videos(tape_code='', q='', limit=50):
    out = []
    if tape_code:
        out += [dict(x, kind='video') for x in catalog.find_media(tape_code, 'video')['candidates']]
    if q:
        for loc in catalog.active_locations('video'):
            for dp, dns, fns in os.walk(loc['path']):
                dns[:] = [d for d in dns if not d.startswith('.')]
                if dp.count(os.sep) - loc['path'].count(os.sep) >= 3:
                    dns[:] = []
                for f in fns:
                    if f.lower().endswith(catalog.VIDEO_EXT) and q.lower() in f.lower():
                        out.append({'path': os.path.join(dp, f), 'location': loc.get('label'), 'kind': 'video'})
                if len(out) >= limit:
                    break
    seen, uniq = set(), []
    for x in out:
        if x['path'] not in seen:
            seen.add(x['path']); uniq.append(x)
    return uniq[:limit]


DB_KEYS = {'code': 'Recording date (BE yymmdd)', 'date_th': 'Recording date (Thai)', 'day': 'Day', 'topic': 'Short title',
           'type': 'Type', 'duration': 'Length', 'video': 'Video file path', 'cover': 'Cover path',
           'description': 'Description', 'note': 'Notes'}


def add_record(b, replace=False):
    """Add a tape to the app-owned overlay DB (tapes_local.json). Same columns as stream_list.xlsx.
    A code that already exists in stream_list.xlsx is refused; an overlay code is refused unless replace=True."""
    code = str(b.get('code') or b.get('tape_code') or '').strip()
    errs = []
    if not re.fullmatch(r'\d{6}', code):
        errs.append('code must be 6 digits (BE yymmdd of the recording date)')
    if not (b.get('topic') or '').strip():
        errs.append('topic (Short title) is required')
    dur = (b.get('duration') or '').strip().upper()
    if dur and not re.fullmatch(r'(\d+H)?\d+M', dur):
        errs.append('duration must look like 1H23M or 45M')
    if errs:
        return {'ok': False, 'errors': errs}
    base, _ = catalog.load_catalog(overlay=False)
    if code in base:
        return {'ok': False, 'errors': [f'tape {code} already exists in stream_list ({base[code].get("Short title", "")}) - duplicate'],
                'duplicate': True}
    local = catalog.load_local_tapes()
    if any(str(r.get(DB_KEYS['code'])) == code for r in local) and not replace:
        return {'ok': False, 'errors': [f'tape {code} already exists in the app database - duplicate (use replace to update)'],
                'duplicate': True}
    rec = {col: str(b.get(k) or '').strip() for k, col in DB_KEYS.items()}
    rec[DB_KEYS['code']] = code
    h, m = catalog.length_hm_from(dur)
    rec['Length'] = (f'{h}H{m}M' if h else f'{m}M') if m is not None else ''   # same format the engine prints
    rec['Added'] = time.strftime('%Y-%m-%d %H:%M:%S')
    rec['Status'] = 'added in app'
    local = [r for r in local if str(r.get(DB_KEYS['code'])) != code] + [rec]
    bak = catalog.save_local_tapes(local)
    return {'ok': True, 'code': code, 'record': rec, 'total_local': len(local), 'backup': bak.name if bak else None}


def delete_record(code):
    local = catalog.load_local_tapes()
    keep = [r for r in local if str(r.get(DB_KEYS['code'])) != code]
    bak = catalog.save_local_tapes(keep)
    return {'ok': True, 'deleted': len(local) - len(keep), 'backup': bak.name if bak else None}


# ---------------------------------------------------------------- render
def values_for(tape_code='', code='', video='', params=None, date=''):
    """Database values for a tape (+video file name for the length), then manual params on top.
    Returns (vals, source per var)."""
    templates = catalog.load_templates()
    params = {k: v for k, v in (params or {}).items() if v not in (None, '')}
    if not code and date:
        code = catalog.be_code(date)
    cat, _ = catalog.load_catalog()
    row = cat.get(tape_code or '', {}) if tape_code else {}
    vpath = video or ('' if (row.get('Video file path') or '').upper().startswith('NOT FOUND') else row.get('Video file path', ''))
    vals = catalog.tape_values(code, tape_code, row, vpath, templates)
    src = {k: ('database' if (row and v not in ('', None)) else 'empty') for k, v in vals.items()}
    src['code'] = 'plan' if code else 'empty'
    for k in LIVE_VARS:
        src[k] = 'live'
    vals['date'] = date
    for k, v in params.items():
        vals[k] = str(v); src[k] = 'manual'
    # derived first paragraph = first paragraph of the description (manual description wins)
    if 'description' in params:
        desc = vals['description']
    else:
        tpl = templates['description'] if vals.get('body') else templates['description_generated']
        desc = (catalog.fmt(tpl, vals).strip() + templates.get('desc_extra', '')).strip()
        vals.setdefault('description', desc)
        src.setdefault('description', 'derived')
    dfp = catalog.first_para(desc)
    if 'desc_first_para' not in params:
        vals['desc_first_para'] = dfp; src['desc_first_para'] = 'derived'
    if 'desc_first_para_nocode' not in params:
        vals['desc_first_para_nocode'] = re.sub(r'^RERUN\d{6}\s*', '', dfp); src['desc_first_para_nocode'] = 'derived'
    for k in ('title', 'scroll_text'):
        if k not in params:
            vals.setdefault(k, catalog.fmt(templates[k], vals).strip()); src.setdefault(k, 'derived')
    return vals, src, bool(row)


def render(text, field, params=None, tape_code='', code='', video='', date='', scope='rerun'):
    vals, src, found = values_for(tape_code, code, video, params, date)
    names = variables(text)
    if any(n in DERIVED for n in names):     # show the database fields the derived text is built from
        names += [n for n in BASE_VARS if n not in names]
    out = catalog.fmt(text or '', vals)
    if field != 'share':
        out = out.strip()
    direct = set(variables(text))
    var_info = [{'name': n, 'label': VAR_TH.get(n, n) + ('' if n in direct else ' — ใช้สร้างข้อความ'), 'direct': n in direct, 'value': vals.get(n, ''), 'source': src.get(n, 'missing' if n not in vals else 'empty')}
                for n in names]
    missing = [v['name'] for v in var_info if v['source'] in ('missing', 'empty') or (v['value'] == '' and v['source'] != 'manual')]
    rw = check_rules(field, out, vals.get('code')) if field in FIELDS and scope != 'any' else []
    unfilled = [n for n in VAR_RE.findall(out) if n not in LIVE_VARS]
    vc = check_vars(text, field, scope) if field in FIELDS else {'unknown': [], 'unsupported': [], 'messages': []}
    return {'unknown_vars': vc['unknown'], 'unsupported_vars': vc['unsupported'], 'var_messages': vc['messages'], 'text': out, 'field': field, 'variables': var_info, 'missing': missing, 'tape_found': found,
            'rule_warnings': rw, 'unfilled': unfilled, 'live_placeholders': [n for n in names if n in LIVE_VARS]}
