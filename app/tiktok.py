"""v3.9 TikTok LIVE: NO public API for title/cover/RTMP key (checked 28 Nov 2026) -> semi-manual helper.
Prep sheet (copyable title/intro + cover file), eligibility state shown in the GUI, and a paste-key field: the Server URL + Stream Key from
TikTok LIVE Studio / LIVE Producer are write-only secrets with a short validity (they expire after a few hours)."""
import time
import common, secretstore
from platutil import cfg_direct, clip, PlatformError


def _c():
    return cfg_direct().get('tiktok') or {}


def eligibility():
    if _c().get('approved'):
        return {'state': 'approved', 'th': 'ผู้ใช้ยืนยันว่า TikTok อนุมัติให้สตรีมจากซอฟต์แวร์แล้ว'}
    return {'state': 'not_approved', 'th': 'ยังไม่ได้รับอนุมัติจาก TikTok ให้สตรีมจากซอฟต์แวร์ (OBS) — แอปจะข้าม TikTok จนกว่าจะอนุมัติ (ตั้งในหน้าตั้งค่า)'}


def set_key(server, key):
    server, key = (server or '').strip(), (key or '').strip()
    if not server.startswith(('rtmp://', 'rtmps://')) or not key:
        raise PlatformError('bad input', 'ต้องกรอก Server URL (rtmp:// หรือ rtmps://) และ Stream Key จาก LIVE Studio/Producer')
    secretstore.put('tiktok_server', server); secretstore.put('tiktok_key', key)


def clear_key():
    secretstore.delete('tiktok_server'); secretstore.delete('tiktok_key')


def key_state():
    m = secretstore.meta('tiktok_key')
    ttl = int(_c().get('key_ttl_s') or 7200)
    if not m.get('present'):
        return {'present': False, 'th': 'ยังไม่มีคีย์ TikTok วันนี้ — เปิด LIVE Studio/Producer คัดลอกมาวาง (คีย์ใช้ได้ไม่กี่ชั่วโมง)'}
    left = ttl - m['age_s']
    return {'present': True, 'age_s': m['age_s'], 'expires_in_s': max(0, left), 'expired': left <= 0,
            'th': ('คีย์หมดอายุแล้ว — วางคีย์ใหม่' if left <= 0 else f"คีย์ที่วางไว้ใช้ได้อีก ~{left // 60} นาที")}


def creds():
    """(server, key) for the caller only, '' if absent/expired."""
    st = key_state()
    if not st.get('present') or st.get('expired'):
        return '', ''
    return secretstore.get('tiktok_server'), secretstore.get('tiktok_key')


def prep_sheet(resolved):
    c = _c()
    title = clip(resolved.get('title', ''), int(c.get('title_max') or 32))
    intro = clip(resolved.get('description', ''), int(c.get('intro_max') or 150))
    return {'title': title, 'title_len': len(title), 'title_max': int(c.get('title_max') or 32),
            'intro': intro, 'intro_len': len(intro), 'intro_max': int(c.get('intro_max') or 150),
            'cover_file': resolved.get('cover_resolved') or resolved.get('cover') or '', 'eligibility': eligibility(), 'key': key_state(),
            'steps_th': ['เปิด TikTok LIVE Studio หรือ LIVE Producer (livecenter.tiktok.com/producer) แล้วเข้าสู่ระบบ',
                         'ตั้งชื่อ (≤32 ตัวอักษร) และคำแนะนำ (≤150 ตัวอักษร) — กดปุ่มคัดลอกด้านล่าง',
                         'อัปโหลดปกจากไฟล์ที่แอปเตรียมไว้',
                         'คัดลอก Server URL และ Stream Key มาวางในช่อง “คีย์ TikTok วันนี้” (หรือวางในปลั๊กอิน OBS)',
                         'หลังเริ่มสตรีมจาก OBS และ TikTok แสดงว่าได้รับสัญญาณ ให้กด Go LIVE เอง']}
