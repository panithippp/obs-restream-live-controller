"""Stream templates ("plan types") and the generic step runner.

A template = named, ordered list of steps. Each step:
  {"id": "go", "type": "start_stream", "at": {"T": 0}, "params": {...}, "enabled": true, "note": ""}
Trigger ("at"), exactly one of:
  {"T": seconds}                       relative to the run's start time T (negative = before)
  {"after": "<step id>", "offset": s}   s seconds after that step finished
  {"end": seconds}                      relative to the media end time (set by switch_scene with
                                        params.start_media / set_media_source + play, play limit aware)
Templates live in <data>/templates/streams/<name>.json (shipped defaults are copied from
code/stream_templates on first use). Template "rerun" has engine "builtin": nights using it run
on the proven RERUN engine (engine.py) whose timeline equals this file; duplicate it to get an
editable copy that runs on this generic runner.
"""
import json, os, re, time, copy
from pathlib import Path
import common
from common import atomic_write, read_json, iso, hms, log

HERE = Path(__file__).resolve().parent

# ---- step type catalogue (also served to the GUI) ---------------------------------------
STEP_TYPES = {
    # OBS
    'switch_scene':      {'group': 'OBS', 'th': 'สลับฉาก', 'params': {'scene': 'IMAGE with Audio', 'start_media': '', 'play_limit_s': 0}},
    'set_text_source':   {'group': 'OBS', 'th': 'ตั้งข้อความ (Text/GDI+)', 'params': {'source': 'Text (GDI+)', 'text': '{scroll_text}', 'trailing_spaces': 15}},
    'set_media_source':  {'group': 'OBS', 'th': 'ตั้งไฟล์วิดีโอ', 'params': {'source': 'Media Source', 'file': '{video}', 'restart_on_activate': True, 'play_limit_s': 0}},
    'set_image_source':  {'group': 'OBS', 'th': 'ตั้งรูปภาพ/ปก', 'params': {'source': 'Image', 'file': '{cover}'}},
    'apply_scene':       {'group': 'OBS', 'th': 'สร้าง/อัปเดตฉากจากตัวแก้ไขฉาก', 'params': {'scene_def': ''}},
    'start_stream':      {'group': 'OBS', 'th': 'เริ่มสตรีม', 'params': {'scene': ''}},
    'stop_stream':       {'group': 'OBS', 'th': 'หยุดสตรีม (หลังปิดช่องครบ)', 'params': {}},
    'start_record':      {'group': 'OBS', 'th': 'เริ่มบันทึก', 'params': {}},
    'stop_record':       {'group': 'OBS', 'th': 'หยุดบันทึก', 'params': {}},
    'wait_media_end':    {'group': 'OBS', 'th': 'รอวิดีโอจบ แล้วสลับฉาก', 'params': {'source': 'Media Source', 'then_scene': 'IMAGE with Audio', 'timeout_s': 14400}},
    'backup_obs':        {'group': 'OBS', 'th': 'สำรองค่า OBS เดิม', 'params': {'sources': ['Media Source', 'Text (GDI+)', 'Image']}},
    'restore_obs':       {'group': 'OBS', 'th': 'คืนค่า OBS เดิม', 'params': {'only_if_requested': False}},
    # Restream
    'set_title_desc':    {'group': 'Restream', 'th': 'ตั้งชื่อ/คำอธิบาย (3 ช่อง + อีเวนต์ที่มีอยู่)', 'params': {'title': '{title}', 'description': '{description}', 'event': True}},
    'channels_on':       {'group': 'Restream', 'th': 'เปิดช่อง', 'params': {'channels': 'all', 'wait_signal_s': 90}},
    'channels_off':      {'group': 'Restream', 'th': 'ปิดช่อง (อ่านยืนยัน)', 'params': {'channels': 'all'}},
    'collect_links':     {'group': 'Restream', 'th': 'เก็บลิงก์ + ข้อความแชร์', 'params': {'giveup_s': 600}},
    'recheck_off':       {'group': 'Restream', 'th': 'ตรวจซ้ำว่าช่องยังปิด', 'params': {}},
    'token_check':       {'group': 'Restream', 'th': 'ตรวจ/ต่ออายุโทเคน', 'params': {'min_remaining_s': 1800}},
    # OBS direct (v3.9, no Restream)
    'dest_prepare':      {'group': 'OBS ตรง', 'th': 'เตรียมปลายทาง (ชื่อ/คำอธิบาย/ปก/คีย์ ผ่าน API ของแพลตฟอร์ม)', 'params': {'retry_for_s': 900}},
    'dest_start':        {'group': 'OBS ตรง', 'th': 'เริ่มปลายทาง (หลังเริ่มสตรีม) + ขึ้นไลฟ์ฝั่งแพลตฟอร์ม', 'params': {'wait_start_s': 0}},
    'dest_links':        {'group': 'OBS ตรง', 'th': 'เก็บลิงก์ชม + ข้อความแชร์ (OBS ตรง)', 'params': {'giveup_s': 600}},
    'dest_stop':         {'group': 'OBS ตรง', 'th': 'หยุดปลายทางรายช่อง (ก่อนหยุดสตรีมหลัก)', 'params': {}},
    'dest_recheck':      {'group': 'OBS ตรง', 'th': 'ตรวจซ้ำว่าหยุดจริง + ปิดไลฟ์ฝั่งแพลตฟอร์ม', 'params': {}},
    # General
    'notify':            {'group': 'ทั่วไป', 'th': 'แจ้งเตือน (webhook ถึงบอท)', 'params': {'event': 'info', 'message': ''}},
    'wait':              {'group': 'ทั่วไป', 'th': 'รอ (ไม่ทำอะไร)', 'params': {'seconds': 0}},
    'check':             {'group': 'ทั่วไป', 'th': 'เช็กความพร้อม', 'params': {'checks': ['obs_reachable', 'obs_idle', 'files', 'channels_all_off', 'token'], 'on_fail': 'warn'}},
}

# ---- Thai descriptions + parameter forms for the GUI "แอ็กชัน" menu (v3.4) -----------------
# field kinds: text | var (text with {variable}) | number (>=0) | bool | select | scene | source | channels | checks | sources | scenedef
_NUM = lambda k, l, h='': {'key': k, 'label': l, 'kind': 'number', 'help': h}
ACTION_UI = {
    'switch_scene': {'desc': 'สลับฉากใน OBS ถ้าใส่ “แหล่งวิดีโอที่จะเริ่มเล่น” ระบบจะสั่งเล่นวิดีโอและตรวจว่าเล่นอยู่จริง พร้อมคำนวณเวลาวิดีโอจบ (ใช้เป็นจุดอ้างอิงของขั้นตอนแบบ “จบ”)',
                     'fields': [{'key': 'scene', 'label': 'ชื่อฉาก', 'kind': 'scene', 'required': True}, {'key': 'start_media', 'label': 'แหล่งวิดีโอที่จะเริ่มเล่น (ว่าง = ไม่เล่น)', 'kind': 'source'},
                                _NUM('play_limit_s', 'จำกัดเวลาเล่น (วินาที, 0 = เล่นจนจบ)')]},
    'set_text_source': {'desc': 'ตั้งข้อความของแหล่งข้อความใน OBS (ข้อความวิ่ง) ใส่ตัวแปรได้ เช่น {scroll_text}',
                        'fields': [{'key': 'source', 'label': 'แหล่งข้อความ', 'kind': 'source', 'role': 'text', 'required': True}, {'key': 'text', 'label': 'ข้อความ', 'kind': 'var'},
                                   _NUM('trailing_spaces', 'เว้นวรรคท้ายข้อความ (จำนวน)')]},
    'set_media_source': {'desc': 'ตั้งไฟล์วิดีโอของแหล่งสื่อใน OBS (ยังไม่เล่น จนกว่าจะสลับฉาก)',
                         'fields': [{'key': 'source', 'label': 'แหล่งวิดีโอ', 'kind': 'source', 'role': 'media', 'required': True}, {'key': 'file', 'label': 'ไฟล์วิดีโอ', 'kind': 'var', 'help': 'ปกติใช้ {video}'},
                                    {'key': 'restart_on_activate', 'label': 'เริ่มเล่นใหม่เมื่อสลับมาฉากนี้', 'kind': 'bool'}, _NUM('play_limit_s', 'จำกัดเวลาเล่น (วินาที, 0 = ไม่จำกัด)')]},
    'set_image_source': {'desc': 'ตั้งไฟล์รูปของแหล่งรูปภาพใน OBS (ภาพปก)',
                         'fields': [{'key': 'source', 'label': 'แหล่งรูปภาพ', 'kind': 'source', 'role': 'image', 'required': True}, {'key': 'file', 'label': 'ไฟล์รูป', 'kind': 'var', 'help': 'ปกติใช้ {cover}'}]},
    'apply_scene': {'desc': 'สร้าง/อัปเดตฉากใน OBS จากที่ออกแบบไว้ในเมนู “ฉาก OBS” (ไม่ลบอะไรใน OBS)',
                    'fields': [{'key': 'scene_def', 'label': 'ฉากที่ออกแบบไว้', 'kind': 'scenedef', 'required': True}]},
    'start_stream': {'desc': 'เริ่มสตรีมจาก OBS (ถ้าระบุฉากจะสลับฉากก่อนเริ่ม)', 'fields': [{'key': 'scene', 'label': 'ฉากที่ใช้ตอนเริ่ม (ว่าง = ฉากปัจจุบัน)', 'kind': 'scene'}]},
    'stop_stream': {'desc': 'หยุดสตรีม — ต้องมีขั้นตอน “ปิดช่อง” มาก่อนเสมอ (ระบบตรวจให้)', 'fields': []},
    'start_record': {'desc': 'เริ่มบันทึกวิดีโอใน OBS', 'fields': []},
    'stop_record': {'desc': 'หยุดบันทึกวิดีโอใน OBS', 'fields': []},
    'wait_media_end': {'desc': 'รอจนวิดีโอเล่นจบ แล้วสลับไปฉากที่กำหนด (เช่น กลับฉากปก)',
                       'fields': [{'key': 'source', 'label': 'แหล่งวิดีโอที่รอ', 'kind': 'source', 'role': 'media', 'required': True}, {'key': 'then_scene', 'label': 'สลับไปฉากนี้เมื่อจบ', 'kind': 'scene'},
                                  _NUM('timeout_s', 'รอนานสุด (วินาที)')]},
    'backup_obs': {'desc': 'จดค่าเดิมของแหล่งที่เลือกไว้ เพื่อคืนค่าตอนท้าย', 'fields': [{'key': 'sources', 'label': 'แหล่งที่จะสำรอง', 'kind': 'sources'}]},
    'restore_obs': {'desc': 'คืนค่า OBS เดิมที่สำรองไว้', 'fields': [{'key': 'only_if_requested', 'label': 'คืนเฉพาะเมื่อสั่งคืนค่าไว้ตอนเริ่ม', 'kind': 'bool'}]},
    'set_title_desc': {'desc': 'ตั้งชื่อและคำอธิบายให้ทั้ง 3 ช่องและอีเวนต์ Restream ที่มีอยู่ (ไม่สร้างอีเวนต์ใหม่เด็ดขาด)',
                       'fields': [{'key': 'title', 'label': 'ชื่อไลฟ์', 'kind': 'var', 'required': True, 'help': 'ปกติใช้ {title}'},
                                  {'key': 'description', 'label': 'คำอธิบาย', 'kind': 'var', 'required': True, 'help': 'ปกติใช้ {description}'},
                                  {'key': 'event', 'label': 'แก้อีเวนต์ที่มีอยู่ด้วย', 'kind': 'bool'}]},
    'channels_on': {'desc': 'เปิดช่องสตรีมที่เลือก แล้วรอสัญญาณขึ้น', 'fields': [{'key': 'channels', 'label': 'ช่อง', 'kind': 'channels'}, _NUM('wait_signal_s', 'รอสัญญาณนานสุด (วินาที)')]},
    'channels_off': {'desc': 'ปิดช่องที่เลือกและอ่านค่ากลับมายืนยันว่าปิดจริง', 'fields': [{'key': 'channels', 'label': 'ช่อง', 'kind': 'channels'}]},
    'collect_links': {'desc': 'เก็บลิงก์ไลฟ์ของแต่ละช่องและสร้างข้อความแชร์', 'fields': [_NUM('giveup_s', 'ยอมแพ้หลัง (วินาที)')]},
    'recheck_off': {'desc': 'ตรวจซ้ำอีกครั้งว่าทุกช่องยังปิดอยู่', 'fields': []},
    'token_check': {'desc': 'ตรวจโทเคน Restream และต่ออายุถ้าเหลือน้อย', 'fields': [_NUM('min_remaining_s', 'ต่ออายุเมื่อเหลือน้อยกว่า (วินาที)')]},
    'dest_prepare': {'desc': 'โหมด OBS ตรง: ก่อนไลฟ์ สร้าง/ตั้งชื่อ+คำอธิบาย+ปกบน YouTube/Facebook ตามปลายทางที่เปิดใช้ และใส่คีย์ให้ OBS (โหมดสตรีมในตัว). TikTok ทำมือ',
                     'fields': [_NUM('retry_for_s', 'ลองใหม่นานสุด (วินาที)')]},
    'dest_start': {'desc': 'โหมด OBS ตรง: หลังเริ่มสตรีมหลัก สั่งปลายทางรายช่อง (Aitum) แล้วรอทุกช่องรายงานว่ากำลังส่ง จากนั้นสั่งขึ้นไลฟ์ฝั่งแพลตฟอร์ม',
                   'fields': [_NUM('wait_start_s', 'รอนานสุด (วินาที, 0 = ใช้ค่าตั้งค่า)')]},
    'dest_links': {'desc': 'โหมด OBS ตรง: เก็บลิงก์ชมของแต่ละปลายทางและสร้างข้อความแชร์ (TikTok/อื่น ๆ ใช้ลิงก์ที่ตั้งเอง)', 'fields': [_NUM('giveup_s', 'ยอมแพ้หลัง (วินาที)')]},
    'dest_stop': {'desc': 'โหมด OBS ตรง: หยุดปลายทางรายช่อง (Aitum) และยืนยัน — ต้องมาก่อน “หยุดสตรีม” เสมอ', 'fields': []},
    'dest_recheck': {'desc': 'โหมด OBS ตรง: ตรวจซ้ำว่าสตรีมหลักและทุกปลายทางหยุดจริง แล้วปิดไลฟ์ฝั่ง YouTube/Facebook', 'fields': []},
    'notify': {'desc': 'ส่งข้อความแจ้งเตือนไปที่ webhook ของบอท (เหตุการณ์ problem/error ส่งเข้า Telegram ด้วย)',
               'fields': [{'key': 'event', 'label': 'ชนิดเหตุการณ์', 'kind': 'select', 'options': 'notify_events'}, {'key': 'message', 'label': 'ข้อความ', 'kind': 'var'}]},
    'wait': {'desc': 'รอเฉยๆ (ไม่ทำอะไร) ใช้เว้นระยะหรือเป็นจุดหมายเหตุ', 'fields': [_NUM('seconds', 'รอ (วินาที)'), {'key': 'note', 'label': 'บันทึกช่วยจำ', 'kind': 'text'}]},
    'check': {'desc': 'เช็กความพร้อมก่อนไลฟ์ ถ้าเลือก “หยุด” และเช็กไม่ผ่าน ระบบจะยกเลิกการไลฟ์คืนนั้น',
              'fields': [{'key': 'checks', 'label': 'รายการที่เช็ก', 'kind': 'checks'}, {'key': 'on_fail', 'label': 'ถ้าเช็กไม่ผ่าน', 'kind': 'select', 'options': 'on_fail'}]},
}
for _k, _v in ACTION_UI.items():
    STEP_TYPES[_k].update(_v)
FLOW_VARS = {'code': 'รหัสไลฟ์ (ปปดดวว)', 'date': 'วันที่ไลฟ์ (YYYY-MM-DD)', 'start': 'เวลาเริ่ม', 'title': 'ชื่อไลฟ์', 'description': 'คำอธิบาย',
             'scroll_text': 'ข้อความวิ่ง OBS', 'video': 'ไฟล์วิดีโอ (พาธสำหรับ OBS)', 'cover': 'ไฟล์ปก (พาธสำหรับ OBS)', 'tape_code': 'รหัสเทป',
             'cover_text': 'ข้อความบนปก'}
NOTIFY_EVENTS = [('info', 'ข้อมูลทั่วไป (webhook)'), ('problem', 'แจ้งปัญหา (webhook + Telegram)'), ('error', 'ข้อผิดพลาด (webhook + Telegram)'), ('test', 'ทดสอบ (webhook + Telegram)')]
CHECK_NAMES = [('obs_reachable', 'OBS เชื่อมต่อได้ (เช็กเสมอ)'), ('obs_idle', 'OBS ยังไม่ได้สตรีม'), ('files', 'ไฟล์วิดีโอ/ปกมีอยู่จริง'),
               ('channels_all_off', 'ทุกช่องปิดอยู่'), ('token', 'โทเคน Restream ใช้ได้'),
               ('dest_ready', 'ปลายทาง OBS ตรงพร้อม (ปลั๊กอิน/บัญชี/คีย์)')]
ON_FAIL = [('warn', 'เตือนอย่างเดียว (ทำต่อ)'), ('stop', 'หยุด — ยกเลิกไลฟ์คืนนั้น')]
GROUP_TH = {'OBS': 'OBS', 'Restream': 'Restream', 'OBS ตรง': 'OBS ตรง (ไม่ใช้ Restream)', 'ทั่วไป': 'ทั่วไป'}


def action_options(cfg=None):
    """Drop-down data for the action editor."""
    import scenes
    cfg = cfg or {}
    o = cfg.get('obs') or {}
    names = [o.get('scene_image') or 'IMAGE with Audio', o.get('scene_vdo') or 'VDO']
    srcs = {'media': [o.get('media_source') or 'Media Source'], 'text': [o.get('text_source') or 'Text (GDI+)'], 'image': [o.get('image_source') or 'Image']}
    sdefs = []
    try:
        for n, sc in (scenes.load_all() or {}).items():
            sdefs.append(n)
            if n not in names:
                names.append(n)
            for x in sc.get('sources', []):
                role = {'media': 'media', 'text': 'text', 'image': 'image'}.get(x.get('kind'))
                if role and x.get('name') not in srcs[role]:
                    srcs[role].append(x['name'])
    except Exception:
        pass
    ch_th = {'yt_main': 'YouTube ช่องหลัก', 'yt_second': 'YouTube ช่องที่สอง', 'fb': 'Facebook'}
    chans = [{'name': k, 'label': ch_th.get(k, k)} for k in ((cfg.get('restream') or {}).get('channels') or {})]
    allsrc = []
    for v in srcs.values():
        allsrc += [x for x in v if x not in allsrc]
    return {'scenes': names, 'sources': srcs, 'all_sources': allsrc, 'channels': chans, 'scene_defs': sdefs,
            'notify_events': [{'value': a, 'label': b} for a, b in NOTIFY_EVENTS], 'checks': [{'value': a, 'label': b} for a, b in CHECK_NAMES],
            'on_fail': [{'value': a, 'label': b} for a, b in ON_FAIL], 'variables': [{'name': k, 'label': v} for k, v in FLOW_VARS.items()],
            'groups': GROUP_TH}


def check_params(s, extra_vars=()):
    """(errors, warnings) in Thai for one step's params, from ACTION_UI."""
    errs, warns = [], []
    ui = ACTION_UI.get(s.get('type')) or {}
    p = s.get('params') or {}
    sid = s.get('id')
    if not isinstance(p, dict):
        return [f'ขั้นตอน {sid}: ค่าพารามิเตอร์ต้องเป็นออบเจ็กต์'], warns
    keys = {f['key']: f for f in ui.get('fields', [])}
    for k in p:
        if k not in keys:
            warns.append(f'ขั้นตอน {sid}: พารามิเตอร์ “{k}” ไม่อยู่ในรายการของแอ็กชัน {s.get("type")} (ระบบจะไม่ใช้ค่านี้)')
    known = set(FLOW_VARS) | set(extra_vars)
    for k, f in keys.items():
        v = p.get(k)
        lab = f['label']
        if f.get('required') and (v is None or v == ''):
            errs.append(f'ขั้นตอน {sid}: ต้องกรอก “{lab}”')
            continue
        if v is None or v == '':
            continue
        kind = f['kind']
        if kind == 'number':
            try:
                if float(v) < 0:
                    errs.append(f'ขั้นตอน {sid}: “{lab}” ต้องไม่ติดลบ')
            except (TypeError, ValueError):
                errs.append(f'ขั้นตอน {sid}: “{lab}” ต้องเป็นตัวเลข (ได้ “{v}”)')
        elif kind == 'select':
            opts = {'notify_events': [a for a, _ in NOTIFY_EVENTS], 'on_fail': [a for a, _ in ON_FAIL]}.get(f.get('options'), [])
            if v not in opts:
                errs.append(f'ขั้นตอน {sid}: “{lab}” ต้องเป็นหนึ่งใน {", ".join(opts)} (ได้ “{v}”)')
        elif kind == 'checks':
            bad = [c for c in (v if isinstance(v, list) else [v]) if c not in dict(CHECK_NAMES)]
            if bad:
                errs.append(f'ขั้นตอน {sid}: ไม่รู้จักรายการเช็ก {bad}')
        elif kind == 'channels':
            if v != 'all':
                try:
                    chm = (common.load_config().get('restream') or {}).get('channels') or {}
                except Exception:
                    chm = {}
                okc = set(chm) | {str(x) for x in chm.values()}
                sel = v if isinstance(v, list) else [x.strip() for x in str(v).split(',')]
                bad = [c for c in sel if okc and str(c) not in okc]
                if bad:
                    errs.append(f'ขั้นตอน {sid}: ไม่รู้จักช่อง {bad}')
        elif kind == 'var':
            for n in re.findall(r'\{([a-z_]+)\}', str(v)):
                if n not in known:
                    warns.append(f'ขั้นตอน {sid}: ตัวแปร {{{n}}} ใน “{lab}” ไม่รู้จัก — ถ้าไม่ได้ตั้งไว้ใน “ค่าเพิ่มเติม” ของตาราง จะไม่ถูกแทนค่า')
    return errs, warns

OBS_WRITE = {'switch_scene', 'set_text_source', 'set_media_source', 'set_image_source', 'apply_scene', 'start_stream',
             'stop_stream', 'start_record', 'stop_record', 'restore_obs'}
GO_LIVE = {'start_stream', 'channels_on', 'collect_links', 'dest_start', 'dest_links'}
NAME_RE = re.compile(r'^[A-Za-z0-9_\-]{1,40}$')


def tdir():
    d = common.DATA / 'templates' / 'streams'
    d.mkdir(parents=True, exist_ok=True)
    for f in (HERE / 'stream_templates').glob('*.json'):
        if not (d / f.name).exists():
            atomic_write(d / f.name, f.read_text(encoding='utf-8'))
    return d


def list_templates():
    out = []
    for f in sorted(tdir().glob('*.json')):
        t = read_json(f) or {}
        out.append({'name': f.stem, 'title': t.get('title', f.stem), 'engine': t.get('engine', 'flow'),
                    'steps': len(t.get('steps', [])), 'valid': not validate(t)['errors']})
    return out


def load_template(name):
    if not NAME_RE.match(name or ''):
        raise ValueError('bad template name')
    t = read_json(tdir() / f'{name}.json')
    if not t:
        raise KeyError(f'template {name} not found')
    t['name'] = name
    return t


def save_template(t, allow_builtin=False):
    name = t.get('name', '')
    if not NAME_RE.match(name):
        raise ValueError('name: letters, digits, _ - only (max 40)')
    v = validate(t)
    if v['errors']:
        return v
    if name == 'rerun' and not allow_builtin:
        # builtin engine: only offsets/params are informative; keep engine flag
        t['engine'] = 'builtin'
    p = tdir() / f'{name}.json'
    if p.exists():
        atomic_write(tdir() / f'.{name}.json.bak', p.read_text(encoding='utf-8'))
    atomic_write(p, json.dumps(t, ensure_ascii=False, indent=1))
    v['saved'] = name
    return v


def delete_template(name):
    if name == 'rerun':
        raise ValueError('the rerun template cannot be deleted')
    p = tdir() / f'{name}.json'
    if p.exists():
        atomic_write(tdir() / f'.{name}.json.deleted', p.read_text(encoding='utf-8'))
        p.unlink()
    return True


# ---- validation / nominal timeline --------------------------------------------------------
def nominal_times(t, media_s=3600):
    """Expected offsets (seconds from T) per step, assuming the media plays media_s seconds
    (or its play limit). Returns ({id: offset or None}, end_offset)."""
    steps = [s for s in t.get('steps', []) if s.get('enabled', True)]
    at = {}
    end = None
    for _ in range(len(steps) + 2):
        for s in steps:
            a = s.get('at') or {}
            v = None
            if 'T' in a:
                v = float(a['T'])
            elif 'after' in a and at.get(a['after']) is not None:
                v = at[a['after']] + float(a.get('offset', 0))
            elif 'end' in a and end is not None:
                v = end + float(a['end'])
            if v is not None:
                at[s['id']] = v
                p = s.get('params') or {}
                if end is None and ((s['type'] == 'switch_scene' and p.get('start_media')) or
                                    (s['type'] == 'set_media_source' and p.get('play'))):
                    lim = float(p.get('play_limit_s') or 0)
                    end = v + (min(media_s, lim) if lim else media_s)
    for s in steps:
        at.setdefault(s['id'], None)
    return at, end


def validate(t):
    errs, warns = [], []
    steps = t.get('steps')
    if not isinstance(steps, list) or not steps:
        return {'errors': ['template has no steps'], 'warnings': []}
    ids = [s.get('id') for s in steps]
    for i, s in enumerate(steps):
        sid = s.get('id')
        if not sid or not NAME_RE.match(str(sid)):
            errs.append(f'step {i+1}: id missing/invalid')
        if ids.count(sid) > 1:
            errs.append(f'step {sid}: duplicate id')
        if s.get('type') not in STEP_TYPES:
            errs.append(f'step {sid}: unknown type {s.get("type")}')
        a = s.get('at') or {}
        kinds = [k for k in ('T', 'after', 'end') if k in a]
        if len(kinds) != 1:
            errs.append(f'step {sid}: "at" needs exactly one of T / after / end')
        if 'after' in a and a['after'] not in ids:
            errs.append(f'step {sid}: after unknown step {a["after"]}')
        if 'after' in a and a['after'] == sid:
            errs.append(f'step {sid}: cannot run after itself')
        for k in ('T', 'offset', 'end'):
            if k in a:
                try:
                    float(a[k])
                except (TypeError, ValueError):
                    errs.append(f'step {sid}: {k} must be a number of seconds')
    for s in steps:
        pe, pw = check_params(s)
        errs += pe; warns += pw
    if errs:
        return {'errors': errs, 'warnings': warns}
    en = [s for s in steps if s.get('enabled', True)]
    at, end = nominal_times(t)
    unres = [s['id'] for s in en if at.get(s['id']) is None]
    if unres:
        errs.append(f'steps never become due (cycle or end-trigger without a media start): {unres}')
    types = {}
    for s in en:
        types.setdefault(s['type'], []).append(s['id'])
    tm = lambda ids_: [at[i] for i in ids_ if at.get(i) is not None]
    if 'stop_stream' in types and ('channels_on' in types or 'channels_off' in types):
        if 'channels_off' not in types:
            errs.append('stop_stream needs a channels_off step before it (channels OFF confirmed before StopStream)')
        elif max(tm(types['channels_off']) or [0]) > min(tm(types['stop_stream']) or [1e12]):
            errs.append('stop_stream is scheduled before channels_off (must come after)')
    if 'channels_on' in types and 'channels_off' not in types:
        errs.append('channels_on without channels_off: channels would stay ON')
    if 'channels_on' in types and 'channels_off' in types and min(tm(types['channels_off']) or [1e12]) < max(tm(types['channels_on']) or [0]):
        errs.append('channels_off is scheduled before channels_on')
    if 'start_stream' in types and 'stop_stream' not in types:
        warns.append('no stop_stream step: the stream keeps running until stopped by hand')
    if 'start_stream' in types and 'stop_stream' in types and min(tm(types['stop_stream']) or [1e12]) < max(tm(types['start_stream']) or [0]):
        errs.append('stop_stream is scheduled before start_stream')
    if 'channels_on' in types and 'start_stream' in types and min(tm(types['channels_on']) or [0]) < min(tm(types['start_stream']) or [0]):
        warns.append('channels_on before start_stream: Restream will wait for the signal')
    if 'dest_start' in types and 'dest_stop' not in types:
        errs.append('dest_start without dest_stop: destinations would stay ON')
    if 'stop_stream' in types and 'dest_start' in types and 'dest_stop' in types and max(tm(types['dest_stop']) or [0]) > min(tm(types['stop_stream']) or [1e12]):
        errs.append('stop_stream is scheduled before dest_stop (must come after)')
    if 'dest_start' in types and 'start_stream' in types and min(tm(types['dest_start']) or [0]) < min(tm(types['start_stream']) or [0]):
        errs.append('dest_start is scheduled before start_stream (destinations start after the main stream)')
    if any(s['type'] == 'set_title_desc' and (s.get('params') or {}).get('create_event') for s in en):
        errs.append('set_title_desc must never create events (create_event is not allowed)')
    return {'errors': errs, 'warnings': warns, 'timeline': {k: v for k, v in sorted(at.items(), key=lambda x: (x[1] is None, x[1] or 0))},
            'media_end_nominal': end}


# ---- v3.6: easy-read action queue (one line per step, time order) ------------------------------
_NIGHT_ALIAS = {'obs_setup_media': 'obs_setup', 'obs_setup_text': 'obs_setup', 'obs_setup_image': 'obs_setup', 'obs_backup': 'obs_setup'}


def _rel(sec):
    if sec is None:
        return '-'
    s = int(round(sec))
    sign = '−' if s < 0 else '+'
    s = abs(s)
    h, m, ss = s // 3600, s % 3600 // 60, s % 60
    return f'T{sign}{h}:{m:02d}:{ss:02d}' if h else f'T{sign}{m}:{ss:02d}'


def _val_th(v):
    if v is True:
        return 'ใช่'
    if isinstance(v, list):
        return ', '.join(str(x) for x in v)
    if v == 'all':
        return 'ทุกช่อง'
    s = str(v)
    return s if len(s) <= 48 else s[:46] + '…'


def step_summary(s):
    """Short Thai one-liner of a step's settings, from its parameter form (ACTION_UI fields)."""
    p, out = s.get('params') or {}, []
    for f in (ACTION_UI.get(s.get('type'), {}).get('fields') or []):
        v = p.get(f['key'])
        if v in (None, '', 0, False, []):
            continue
        lbl = f['label'].split(' (')[0].split(' ว่าง')[0]
        out.append(lbl if v is True else f'{lbl}: {_val_th(v)}')
    return ' · '.join(out)


def queue_view(name, night=None):
    t = load_template(name)
    at, end = nominal_times(t)
    ntpl = (night or {}).get('template') or 'rerun'
    T0 = None
    if night and ntpl == name and night.get('date'):
        try:
            T0 = common.at_bkk(night['date'], night.get('start') or '20:55')
        except Exception:
            T0 = None
    nsteps = (night or {}).get('steps') or {} if (night and ntpl == name) else {}
    rows = []
    for i, s in enumerate(t.get('steps', [])):
        a = s.get('at') or {}
        sec = at.get(s['id'])
        if 'T' in a:
            trig = 'ตามเวลาเริ่ม (T)'
        elif 'after' in a:
            trig = f"หลังขั้นตอน “{a['after']}” {float(a.get('offset', 0)):+g} วินาที"
        else:
            trig = f"เทียบเวลาวิดีโอจบ {float(a.get('end', 0)):+g} วินาที"
        ns = nsteps.get(s['id']) or nsteps.get(_NIGHT_ALIAS.get(s['id'], ''), None)
        status = None
        if ns is not None:
            status = 'done' if ns.get('done') and ns.get('status', 'done') == 'done' else (ns.get('status') or 'pending')
        rows.append({'n': i + 1, 'id': s['id'], 'type': s.get('type'), 'type_th': (STEP_TYPES.get(s.get('type')) or {}).get('th', s.get('type')),
                     'group': (STEP_TYPES.get(s.get('type')) or {}).get('group'), 'enabled': s.get('enabled', True), 'note': s.get('note', ''),
                     'rel_s': sec, 'rel': _rel(sec), 'clock': common.hms(T0 + sec) if (T0 is not None and sec is not None) else None,
                     'trigger_th': trig, 'after_media_end': 'end' in a, 'summary': step_summary(s), 'status': status,
                     'done_at': (ns or {}).get('at') if ns else None})
    rows.sort(key=lambda r: (r['rel_s'] is None, r['rel_s'] if r['rel_s'] is not None else 0, r['n']))
    return {'name': name, 'title': t.get('title') or name, 'engine': t.get('engine', 'flow'), 'rows': rows,
            'night': (night or {}).get('code') if T0 is not None else None, 'start_clock': common.hms(T0) if T0 is not None else None,
            'media_end_assumed_s': 3600, 'media_end_note': 'ขั้นตอนที่อิงเวลาวิดีโอจบคำนวณโดยสมมติวิดีโอยาว 1 ชั่วโมง (เวลาจริงขึ้นกับความยาววิดีโอ)'}


def expand(v, vals):
    if isinstance(v, str):
        return re.sub(r'\{([a-z_]+)\}', lambda m: str(vals.get(m.group(1), m.group(0))), v)
    if isinstance(v, list):
        return [expand(x, vals) for x in v]
    if isinstance(v, dict):
        return {k: expand(x, vals) for k, x in v.items()}
    return v


# ---- runner -----------------------------------------------------------------------------
class FlowRunner:
    """Runs a template-driven night inside Engine.loop_once (same lock, same dry-run, same notifier)."""

    def __init__(self, engine):
        self.e = engine

    # state helpers
    def init_state(self, st, template):
        st['flow'] = {'template': template['name'], 'title': template.get('title', ''),
                      'steps': [copy.deepcopy(s) for s in template['steps'] if s.get('enabled', True)]}
        st['steps'] = {s['id']: {'due': None, 'done': False, 'status': 'pending', 'type': s['type']} for s in st['flow']['steps']}
        self.compute(st)

    def compute(self, st):
        T = st['T']
        for s in st['flow']['steps']:
            a, ss = s.get('at') or {}, st['steps'][s['id']]
            due = None
            if 'T' in a:
                due = T + float(a['T'])
            elif 'after' in a:
                dep = st['steps'].get(a['after']) or {}
                if dep.get('done') and dep.get('at_ts'):
                    due = dep['at_ts'] + float(a.get('offset', 0))
            elif 'end' in a and st.get('t_end'):
                due = st['t_end'] + float(a['end'])
            ss['due'] = due
            ss['due_hms'] = hms(due) if due else None

    def vals(self):
        n = self.e.night
        r = n['resolved']
        v = {'code': n['code'], 'date': n['date'], 'start': n['start'], 'title': r.get('title', ''),
             'description': r.get('description', ''), 'scroll_text': r.get('scroll_text', ''),
             'video': r.get('video_obs') or r.get('video_resolved', ''), 'cover': r.get('cover_obs') or r.get('cover_resolved', ''),
             'tape_code': r.get('tape_code', ''), 'cover_text': r.get('cover_text', '')}
        v.update({k: x for k, x in (r.get('values') or {}).items() if isinstance(x, (str, int, float))})
        return v

    def _types_state(self, typ):
        n = self.e.night
        return [n['steps'][s['id']] for s in n['flow']['steps'] if s['type'] == typ]

    def end_phase(self):
        return any(x.get('done') or x.get('attempts') for x in self._types_state('channels_off') + self._types_state('dest_stop'))

    def tick(self, now):
        e, n = self.e, self.e.night
        self.compute(n)
        for s in n['flow']['steps']:
            ss = n['steps'][s['id']]
            if ss['done'] or ss['due'] is None:
                continue
            lead = ss['due'] - now
            if 0 < lead <= e.tm['tick_s'] * e.tm['arm_ticks'] and s['id'] not in e.armed_logged:
                e.armed_logged.add(s['id']); e.ev(f"ARM {s['id']} ({s['type']}) due {hms(ss['due'])} (in {lead:.1f}s)")
            if lead > 0 or now < e.next_try.get(s['id'], 0):
                continue
            # ---- safety guards
            if s['type'] == 'stop_stream' and not all(x.get('done') for x in self._types_state('channels_off') + self._types_state('dest_stop')):
                continue   # never StopStream before channels confirmed OFF / destinations stopped
            if s['type'] in ('channels_on', 'collect_links', 'dest_start', 'dest_links') and self.end_phase():
                e.warn(f"{s['id']}: channels OFF already started -> SKIPPED (never ON after OFF)")
                self._mark(s, 'skipped'); continue
            if s['type'] in GO_LIVE and now - ss['due'] > e.tm['start_late_limit_s'] and not ss.get('attempts'):
                e.warn(f"{s['id']}: more than {e.tm['start_late_limit_s']}s late -> MISSED (not started automatically)")
                e.nt.send('error', n['code'], error='step_missed', step=s['id'], status=e.public_status(brief=True))
                self._mark(s, 'missed'); continue
            if not ss.get('attempts'):
                e.ev(f"FIRE {s['id']} ({s['type']}) due {hms(ss['due'])} late {max(0, now - ss['due']):.1f}s")
            ss['attempts'] = ss.get('attempts', 0) + 1
            try:
                r = getattr(self, 'h_' + s['type'])(s, expand(s.get('params') or {}, self.vals()), ss)
            except Exception as x:
                from restream import AuthStale
                if isinstance(x, AuthStale):
                    e.on_auth_stale(s['id'], x)
                else:
                    e._warn_throttled(s['id'], f"{s['id']} error {type(x).__name__}: {str(x)[:160]}")
                r = 'retry'
            if r in ('done', 'skipped', 'failed', 'missed'):
                self._mark(s, r)
            else:
                give = float((s.get('params') or {}).get('retry_for_s') or (0 if s['type'] in ('channels_off', 'stop_stream', 'recheck_off', 'wait_media_end', 'channels_on', 'collect_links', 'dest_start', 'dest_stop', 'dest_recheck', 'dest_links') else 180))
                if give and now - ss['due'] > give:
                    e.warn(f"{s['id']}: gave up after {give:.0f}s"); self._mark(s, 'failed')
                    e.nt.send('error', n['code'], error='step_failed', step=s['id'], status=e.public_status(brief=True))
                else:
                    e.next_try[s['id']] = time.time() + 3
                    e.save()
        if all(n['steps'][s['id']]['done'] for s in n['flow']['steps']) and n['status'] not in ('done',):
            self.finish()

    def _mark(self, s, status):
        n = self.e.night
        ss = n['steps'][s['id']]
        ss.update(done=True, status=status, at=iso(), at_ts=time.time())
        if status == 'done':
            k = {'start_stream': 'live_started', 'channels_off': 'channels_off', 'dest_stop': 'channels_off'}.get(s['type'])
            if s['type'] == 'switch_scene' and (s.get('params') or {}).get('start_media'):
                k = 'vdo_switched'
            if k:
                self.e.live_event(k)
        self.compute(n)
        self.e.save()

    def finish(self):
        e, n = self.e, self.e.night
        n['status'] = 'done'; n['finished_at'] = iso()
        e.nt.send('ended', n['code'], template=n['flow']['template'], share_text=n.get('share_text', ''), links=n.get('links', {}),
                  timeline={k: v.get('at') for k, v in n['steps'].items()}, dry_run=e.dry(), status=e.public_status(brief=True))
        e.ev(f"RUN {n['code']} ({n['flow']['template']}) DONE")
        e.save()
        e.armed_logged.clear(); e.next_try.clear(); e.auth_fail_since = None
        e.rs.allow_last_resort = False
        e._load_next_pending = True

    # ---- handlers: return 'done' | 'retry' | 'skipped' | 'failed'
    def _dry(self, what):
        self.e.ev(f'DRY-RUN: would {what}')
        return 'done'

    def h_wait(self, s, p, ss):
        return 'done'

    def h_notify(self, s, p, ss):
        n = self.e.night
        self.e.nt.send(p.get('event') or 'info', n['code'], message=p.get('message', ''), step=s['id'], dry_run=self.e.dry(),
                       status=self.e.public_status(brief=True))
        return 'done'

    def h_token_check(self, s, p, ss):
        e = self.e
        if e.rs.is_refresher() and not e.dry():
            e.rs.refresh_if_due(int(p.get('min_remaining_s') or 1800), f"flow {s['id']}")
        i = e.rs.info(probe=True)
        ss['result'] = {k: i.get(k) for k in ('saved_by', 'access_fp', 'access_remaining_s', 'access_works')}
        if i.get('access_works') != True and not e.dry():
            e._ensure_token(s['id'])
        return 'done'

    def h_check(self, s, p, ss):
        e, n = self.e, self.e.night
        r, chk = n['resolved'], {}
        want = p.get('checks') or []
        try:
            st = e.obs.stream_status(); chk['obs_reachable'] = True
            if 'obs_idle' in want:
                chk['obs_idle'] = not st.get('outputActive')
        except Exception as x:
            chk['obs_reachable'] = type(x).__name__
        if 'files' in want:
            for k in ('video_resolved', 'cover_resolved'):
                if r.get(k) and r.get('obs_target', 'local') in ('local',) + (common.IS_MAC and ('mac',) or ()) + (common.IS_WIN and ('windows',) or ()):
                    chk[k + '_exists'] = os.path.isfile(r[k])
        if 'files' in want and __import__('catalog').obs_is_remote():   # v3.8: OBS on another machine -> OBS itself must be able to open the files
            rc = e.reach_check(r, 'check(flow)', reuse_s=900)
            for k in ('video', 'cover'):
                stt = ((rc or {}).get(k) or {}).get('status')
                if stt in ('ok', 'fail'):
                    chk[k + '_reach_obs'] = stt == 'ok'
        if 'dest_ready' in want:
            dr = e.direct.ready(n)
            chk['dest_ready'] = not dr['fails']
            ss['dest_warnings'] = dr['warnings'][:12]
            for w_ in dr['warnings'][:8]:
                e.warn('⚠ ' + w_)
            chk.update({k: v for k, v in dr['checks'].items() if v is False})
        if 'channels_all_off' in want:
            ch = e.poll_channels(force=True)
            chk['channels_all_off'] = e._all_off(ch) if not e.chan_err else e.chan_err
        if 'token' in want:
            chk['token_works'] = e.rs.info(probe=True).get('access_works')
        chk = {k: v for k, v in chk.items() if k in want or k == 'obs_reachable' or k.endswith('_exists') or k.endswith('_reach_obs') or k.startswith('dest_')}
        fails = [k for k, v in chk.items() if v is not True]
        ss['result'] = {'checks': chk, 'fails': fails}
        e.ev(f"check {s['id']} fails={fails}")
        e.nt.send('preflight', n['code'], ok=not fails, fails=fails, checks=chk, dry_run=e.dry(), status=e.public_status(brief=True))
        if fails and p.get('on_fail') == 'stop' and not e.dry():
            e.warn(f"check {s['id']} failed and on_fail=stop -> DISARMED (no broadcast)")
            n['armed'] = False; n['status'] = 'disarmed'
            return 'failed'
        return 'done'

    def h_backup_obs(self, s, p, ss):
        e, n = self.e, self.e.night
        bk = e.ndir(n['code']) / 'obs_backup.json'
        if e.dry():
            return self._dry('back up OBS sources ' + ', '.join(p.get('sources') or []))
        if not bk.exists():
            out = {}
            for name in p.get('sources') or []:
                cur = e.obs.input_settings(name)
                out[name] = {k: cur.get(k) for k in ('local_file', 'restart_on_activate', 'text', 'file', 'url') if k in cur}
            common.write_json(bk, {'at': iso(), 'inputs': out})
        return 'done'

    def h_restore_obs(self, s, p, ss):
        if p.get('only_if_requested') and not self.e.night.get('restore_obs'):
            return 'done'
        if self.e.dry():
            return self._dry('restore OBS sources from obs_backup.json')
        r = self.e.obs_restore()
        self.e.ev(f'restore OBS sources: {r}')
        return 'retry' if r == 'refused: stream active' else 'done'

    def _set(self, source, settings):
        e = self.e
        if e.dry():
            return self._dry(f'SetInputSettings {source} {json.dumps(settings, ensure_ascii=False)[:120]}')
        if e.obs.stream_status().get('outputActive') and source in (e.cfg['obs'].get('media_source'),) and s_is_playing(e):
            e.warn(f'{source}: media playing on air; not changed')
            return 'skipped'
        return 'done' if e.obs.set_input(source, settings) else 'retry'

    def h_set_text_source(self, s, p, ss):
        return self._set(p['source'], {'text': p.get('text', '') + ' ' * int(p.get('trailing_spaces') or 0)})

    def h_set_image_source(self, s, p, ss):
        if not p.get('file'):
            self.e.warn(f"{s['id']}: no image file"); return 'failed'
        return self._set(p['source'], {'file': p['file']})

    def h_set_media_source(self, s, p, ss):
        if not p.get('file'):
            self.e.warn(f"{s['id']}: no video file"); return 'failed'
        if p.get('play_limit_s'):
            self.e.night['play_limit_s'] = int(p['play_limit_s'])
        return self._set(p['source'], {'local_file': p['file'], 'restart_on_activate': bool(p.get('restart_on_activate', True))})

    def h_apply_scene(self, s, p, ss):
        import scenes
        res = scenes.apply(self.e.obs, p.get('scene_def'), dry=self.e.dry(), log=self.e.ev, obs_kind=self.e.obs_kind())
        ss['result'] = res
        return 'done' if res.get('ok') else 'retry'

    def h_switch_scene(self, s, p, ss):
        e, n = self.e, self.e.night
        if e.dry():
            if p.get('start_media'):
                lim = float(p.get('play_limit_s') or n.get('play_limit_s') or 0)
                n['t_end'] = time.time() + (lim or 3600); n['t_end_source'] = 'dry estimate'
                self.compute(n)
            return self._dry(f"SetCurrentProgramScene {p['scene']}" + (f" and verify media {p['start_media']} PLAYING" if p.get('start_media') else ''))
        e.obs.set_scene(p['scene'])
        e.ev(f"scene {p['scene']}")
        if p.get('start_media'):
            time.sleep(3)
            a = e.obs.media_status(p['start_media']) if _takes_src(e.obs) else e.obs.media_status()
            time.sleep(2)
            b = e.obs.media_status(p['start_media']) if _takes_src(e.obs) else e.obs.media_status()
            ok = b.get('mediaState') == 'OBS_MEDIA_STATE_PLAYING' and (b.get('mediaCursor') or 0) > (a.get('mediaCursor') or 0)
            dur = (b.get('mediaDuration') or 3600000) / 1000.0
            lim = float(p.get('play_limit_s') or n.get('play_limit_s') or 0)
            if lim:
                dur = min(dur, lim)
            n['t_end'] = time.time() - (b.get('mediaCursor') or 0) / 1000.0 + dur
            n['t_end_source'] = 'OBS media' + (f' (limit {lim:.0f}s)' if lim else '')
            n['vdo_ok'] = ok
            e.ev(f"media {b} -> end {hms(n['t_end'])}{'' if ok else ' (NOT PLAYING!)'}")
            if not ok:
                e.nt.send('error', n['code'], error='media_not_playing', step=s['id'], status=e.public_status(brief=True))
            self.compute(n)
        return 'done'

    def h_wait_media_end(self, s, p, ss):
        e, n = self.e, self.e.night
        if not n.get('t_end'):
            return 'retry'
        if not e.dry():
            try:
                m = e.obs.media_status(p.get('source')) if _takes_src(e.obs) else e.obs.media_status()
            except Exception:
                m = {}
            ended = m.get('mediaState') == 'OBS_MEDIA_STATE_ENDED' or (m.get('mediaCursor') or 0) >= (m.get('mediaDuration') or 1e12) - 300
            if not (ended or time.time() >= n['t_end']):
                return 'retry'
        elif time.time() < n['t_end']:
            return 'retry'
        if p.get('then_scene'):
            if e.dry():
                return self._dry(f"SetCurrentProgramScene {p['then_scene']} at media end")
            e.obs.set_scene(p['then_scene'])
            e.ev(f"media end -> scene {p['then_scene']}")
        return 'done'

    def h_start_stream(self, s, p, ss):
        e, n = self.e, self.e.night
        st = e.obs.stream_status()
        if st.get('outputActive'):
            e.ev('start_stream: already active -> done (no second StartStream)'); return 'done'
        if e.dry():
            n['status'] = 'live(dry)'
            return self._dry(f"SetCurrentProgramScene {p.get('scene') or '(unchanged)'} + StartStream")
        if p.get('scene'):
            e.obs.set_scene(p['scene'])
        if not ss.get('sent'):
            e.obs.start_stream(); ss['sent'] = iso()
        time.sleep(2)
        st = e.obs.stream_status()
        e.ev(f'StartStream -> {st}')
        if st.get('outputActive'):
            n['status'] = 'live'; return 'done'
        return 'retry'

    def h_stop_stream(self, s, p, ss):
        e, n = self.e, self.e.night
        st = e.obs.stream_status()
        if e.dry():
            n['status'] = 'ending'
            return self._dry('StopStream (channels confirmed OFF)')
        if st.get('outputActive'):
            e.obs.stop_stream(); time.sleep(3)
            e.ev(f'after StopStream {e.obs.stream_status()}')
        n['status'] = 'ending'
        return 'done'

    def h_start_record(self, s, p, ss):
        if self.e.dry():
            return self._dry('StartRecord')
        self.e.obs.call('StartRecord'); return 'done'

    def h_stop_record(self, s, p, ss):
        if self.e.dry():
            return self._dry('StopRecord')
        self.e.obs.call('StopRecord'); return 'done'

    def _chan_ids(self, p):
        ch = self.e.cfg['restream']['channels']
        sel = p.get('channels') or 'all'
        if sel == 'all':
            return dict(ch)
        sel = sel if isinstance(sel, list) else [x.strip() for x in str(sel).split(',')]
        return {k: v for k, v in ch.items() if k in sel or str(v) in sel}

    def h_set_title_desc(self, s, p, ss):
        e, n = self.e, self.e.night
        out = {}
        if e.dry():
            for name, cid in self._chan_ids(p).items():
                out[name] = 'DRY would PATCH channel-meta'
            out['event'] = 'DRY would PATCH the ONE upcoming show event (never creates)'
            ss['result'] = out; e.ev(f"set_title_desc {out}")
            return 'done'
        e._ensure_token(s['id'])
        for name, cid in self._chan_ids(p).items():
            e.rs.set_channel_meta(cid, p['title'], p['description'])
            out[name] = 'ok' if (e.rs.channel_meta(cid).get('title') == p['title']) else 'readback mismatch'
        if p.get('event', True):
            ups = e.rs.upcoming_show_events()
            if len(ups) == 1:
                e.rs.patch_event(ups[0]['id'], p['title'], p['description'])
                out['event'] = 'ok' if e.rs.event(ups[0]['id']).get('title') == p['title'] else 'readback mismatch'
                n['event_id'] = n['patched_event_id'] = ups[0]['id']
            else:
                out['event'] = f'{len(ups)} upcoming events; not patched (never creates events)'
        ss['result'] = out
        e.ev(f'set_title_desc {out}')
        n['resolved']['title'], n['resolved']['description'] = p['title'], p['description']
        return 'done' if all(v == 'ok' for k, v in out.items() if k != 'event') else 'retry'

    def h_channels_on(self, s, p, ss):
        e, n = self.e, self.e.night
        if self.end_phase():
            return 'skipped'
        if e.dry():
            return self._dry(f"PATCH active=true on {list(self._chan_ids(p))}")
        try:
            ev = e.rs.in_progress_event()
        except Exception as x:
            from restream import AuthStale
            if isinstance(x, AuthStale):
                raise
            ev = None
        if not ev and time.time() - ss['due'] < float(p.get('wait_signal_s') or 90):
            return 'retry'
        if ev and not n.get('signal_at'):
            n['signal_at'] = iso(); n['event_id'] = ev.get('id')
            e.ev(f"SIGNAL in-progress event {ev.get('id')} title={(ev.get('title') or '')[:40]!r}")
        e._ensure_token(s['id'])
        for name, cid in self._chan_ids(p).items():
            e.rs.set_active(cid, True)
        ch = e.poll_channels(force=True)
        rb = {k: v.get('active') for k, v in ch.items() if int(k) in self._chan_ids(p).values()}
        e.ev(f'channels ON readback {rb}')
        ss['readback'] = rb
        if rb and all(rb.values()):
            try:
                e.verify_titles(s['id'])
            except Exception as x:
                e.warn(f'title verify failed {type(x).__name__}')
            return 'done'
        return 'retry'

    def h_collect_links(self, s, p, ss):
        e, n = self.e, self.e.night
        if e.dry():
            txt, miss = e.write_share(False)
            return self._dry('collect watch links from Restream (share text written with placeholders)')
        links = e._collect()
        chs = [str(v) for v in e.cfg['restream']['channels'].values()]
        if all(links.get(c) for c in chs):
            txt, miss = e.write_share(True)
            e.ev('LINKS READY -> share text written')
            e.nt.send('share_ready', n['code'], share_text=txt, links=links, status=e.public_status(brief=True))
            return 'done'
        if time.time() - ss['due'] > float(p.get('giveup_s') or 600):
            txt, miss = e.write_share(False)
            e.warn(f'links: gave up, missing {miss}')
            e.nt.send('error', n['code'], error='links_missing', missing=miss, share_text=txt, status=e.public_status(brief=True))
            return 'failed'
        return 'retry'

    def h_channels_off(self, s, p, ss):
        e = self.e
        ch = e.poll_channels(force=True)
        if e.dry():
            return self._dry(f"PATCH active=false on {list(self._chan_ids(p))} and read back")
        if e.chan_err and 'AUTH_STALE' in e.chan_err:
            from restream import AuthStale
            raise AuthStale(e.chan_err)
        ids = {str(v) for v in self._chan_ids(p).values()}
        sub = {k: v for k, v in ch.items() if k in ids}
        if sub and all(v.get('active') is False for v in sub.values()):
            e.ev(f"{s['id']}: all confirmed OFF"); return 'done'
        e._ensure_token(s['id'])
        for cid in ids:
            e.rs.set_active(int(cid), False)
        time.sleep(1)
        ch = e.poll_channels(force=True)
        rb = {k: v.get('active') for k, v in ch.items() if k in ids}
        e.ev(f'channels OFF readback {rb}')
        ss['readback'] = rb
        return 'done' if rb and all(v is False for v in rb.values()) else 'retry'

    # ---- v3.9 OBS direct (no Restream)
    def h_dest_prepare(self, s, p, ss):
        e, n = self.e, self.e.night
        if time.time() > n['T']:
            e.warn('dest_prepare: after T -> SKIPPED')
            errs = {k: v for k, v in (ss.get('result') or {}).items() if str(v).startswith('ERROR')}
            if errs:
                e.warn('dest_prepare_failed ' + '; '.join(f'{k}: {v}' for k, v in errs.items())[:300])
                e.nt.send('error', n['code'], error='dest_prepare_failed', detail=errs, status=e.public_status(brief=True))
            return 'skipped'
        if time.time() < ss.get('wait_until', 0):
            return 'retry'
        out = e.direct.prepare(n, e.dry())
        ss['result'] = out
        e.ev(f'dest_prepare {out}')
        if any(str(v).startswith('ERROR') for v in out.values()):
            ss['wait_until'] = time.time() + 20
            e.warn('dest_prepare: ' + '; '.join(f'{k}: {v}' for k, v in out.items() if str(v).startswith('ERROR'))[:300])
            return 'retry'
        return 'done'

    def h_dest_start(self, s, p, ss):
        e, n = self.e, self.e.night
        if self.end_phase():
            return 'skipped'
        t0 = ss.setdefault('t0', time.time())
        r, info = e.direct.start(n, e.dry(), t0, float(p.get('wait_start_s') or 0))
        ss['result'] = info
        if r == 'done':
            if e.dry():
                return self._dry('start destinations (Aitum start_output) + platform go-live')
            e.ev(f'dest_start {info}')
            if info.get('late'):
                e.warn(f"dest_start: not every destination confirmed running within the wait time: {info.get('rows')}")
        return r

    def h_dest_links(self, s, p, ss):
        e, n = self.e, self.e.night
        if e.dry():
            n['links'] = {}
            txt = e.direct.share_text(n, {})
            n['share_text'] = txt; common.atomic_write(common.DATA / f"share_{n['code']}.txt", txt); e.save()
            return self._dry('collect watch links (share text written with placeholders)')
        links = e.direct.links(n)
        n['links'] = links
        import obsdirect
        need = [d['id'] for d in obsdirect.enabled() if d['platform'] in ('youtube', 'facebook')]
        if all(links.get(i) for i in need):
            txt = e.direct.share_text(n, links)
            n['share_text'] = txt; common.atomic_write(common.DATA / f"share_{n['code']}.txt", txt); e.save()
            e.ev('LINKS READY -> share text written')
            e.nt.send('share_ready', n['code'], share_text=txt, links=links, status=e.public_status(brief=True))
            return 'done'
        if time.time() - ss['due'] > float(p.get('giveup_s') or 600):
            txt = e.direct.share_text(n, links)
            n['share_text'] = txt; common.atomic_write(common.DATA / f"share_{n['code']}.txt", txt); e.save()
            miss = [i for i in need if not links.get(i)]
            e.warn(f'links: gave up, missing {miss}')
            e.nt.send('error', n['code'], error='links_missing', missing=miss, share_text=txt, status=e.public_status(brief=True))
            return 'failed'
        return 'retry'

    def h_dest_stop(self, s, p, ss):
        e, n = self.e, self.e.night
        r, info = e.direct.stop(n, e.dry())
        ss['result'] = info
        if e.dry():
            return self._dry('stop each destination output (Aitum stop_output) and confirm')
        e.ev(f'dest_stop {r} {info}')
        return r

    def h_dest_recheck(self, s, p, ss):
        e, n = self.e, self.e.night
        r, info = e.direct.recheck(n, e.dry(), ss.get('attempts', 1))
        ss['result'] = info
        if e.dry():
            return self._dry('recheck main stream + destinations stopped; finish platform broadcasts')
        if r != 'done':
            e.warn(f'dest_recheck: {info} (try #{ss.get("attempts")})')
        else:
            e.ev(f'dest_recheck done {info}')
        return r

    def h_recheck_off(self, s, p, ss):
        e = self.e
        if e.dry():
            return self._dry('recheck all channels still OFF')
        ch = e.poll_channels(force=True)
        if e._all_off(ch):
            e.ev('recheck: all still OFF'); return 'done'
        ss['flip_backs'] = ss.get('flip_backs', 0) + 1
        e.warn(f"recheck: channel(s) not OFF (#{ss['flip_backs']}); turning OFF again")
        for k, v in ch.items():
            if v.get('active') is not False:
                e.rs.set_active(int(k), False)
        return 'retry' if ss['flip_backs'] <= 12 else 'failed'


def _takes_src(obs):
    import inspect
    try:
        return len(inspect.signature(obs.media_status).parameters) >= 1
    except Exception:
        return False


def s_is_playing(e):
    try:
        return e.obs.media_status().get('mediaState') == 'OBS_MEDIA_STATE_PLAYING' and e.obs.current_scene() == e.cfg['obs'].get('scene_vdo')
    except Exception:
        return False
