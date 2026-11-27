"""Demo state -> v3.7 screenshots ($SHOTS_OUT)."""
import sys, os, json, time, zlib, struct
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run_sim_tapedb37.py')).read()
head = src.split("try:\n    print('== 1 date")[0].replace("D = '/tmp/rrs37'", "D = '/tmp/rrs37shot'").replace('EP = 18980', 'EP = 18982')
exec(head)
OUT = os.environ.get('SHOTS_OUT') or os.path.join(__import__('tempfile').gettempdir(), 'rerun_gui37_shots'); os.makedirs(OUT, exist_ok=True)
def png(path, w=640, h=360, c=(40, 90, 160)):
    raw = b''.join(b'\x00' + bytes(((x * 255 // w) if k == 0 else (c[k] if y % 40 > 3 else 255)) for x in range(w) for k in range(3)) for y in range(h))
    def ch(t, d): return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + ch(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + ch(b'IDAT', zlib.compress(raw)) + ch(b'IEND', b''))
def shot(name, *steps, crop=None):
    env = dict(os.environ)
    if crop: env['CROP'] = crop
    subprocess.run(['python3', f'{HERE}/gui_shot.py', f'http://127.0.0.1:{EP}/', f'{OUT}/{name}', *steps], env=env, check=True)
nav = lambda t: f"document.querySelector('nav button[data-t=\"{t}\"]').click()"
try:
    cover = f'{media}/Cover/RERUN690320 FRI ตัวอย่างหัวข้อ ก.png'
    png(cover)
    nc = f'{media}/Cover/RERUN691231 THU ทดสอบปกใหม่.png'; png(nc, c=(160, 60, 60))
    open(f'{media}/VDO/RERUN691231 THU ทดสอบปกใหม่ 1H30M.mp4', 'wb').write(b'0' * 3000)
    # an existing edited tape + an app tape so the list shows badges
    for code, f in (('691017', {'topic': 'ตัวอย่างหัวข้อ จ (แก้หัวข้อ)'}), ):
        c, d = req('POST', '/tapedb/diff', {'code': code, 'fields': f}); req('POST', '/tapedb/save', {'code': code, 'fields': f, 'proposal_hash': d['proposal_hash'], 'base_hash': d['base_hash'], 'confirm': True})
    f = {'topic': 'เทปที่เพิ่มในแอป', 'type': 'การสอน', 'description': 'เนื้อหาตัวอย่างที่เพิ่มจากหน้าฐานข้อมูลเทป', 'duration': '45M'}
    c, d = req('POST', '/tapedb/diff', {'code': '691122', 'fields': f}); req('POST', '/tapedb/save', {'code': '691122', 'fields': f, 'proposal_hash': d['proposal_hash'], 'base_hash': d['base_hash'], 'confirm': True})
    shot('01_tapedb_list.png', nav('tdb'), 'sleep:3', crop='#tdb')
    shot('02_tapedb_edit_existing_preview.png', nav('tdb'), 'sleep:2', "tdbEdit('690320')", 'sleep:4', crop='#tdb')
    shot('03_tapedb_diff_confirm.png', nav('tdb'), 'sleep:2', "tdbEdit('691010')", 'sleep:3',
         "$('tdb_topic').value='ตัวอย่างหัวข้อ ง (ฉบับแก้ไข)';$('tdb_desc').value='เทปบันทึกการสอนเรื่องตัวอย่างหัวข้อ ง\\n\\nรายละเอียดเพิ่มเติมที่แก้ในแอป';tdbDirty()", 'sleep:2', 'tdbDiff()', 'sleep:3', "document.getElementById('tdb_conf').checked=true;document.getElementById('tdb_savebtn').disabled=false", crop='#tdb_ed')
    shot('04_tapedb_new_entry_date_picker.png', nav('tdb'), 'sleep:2', 'tdbNew()', 'sleep:1',
         "$('tdb_date').value='2026-12-31';tdbDateChg()", 'sleep:3', "$('tdb_topic').value='ทดสอบปกใหม่';$('tdb_type').value='การสอน';$('tdb_desc').value='คำอธิบายของเทปใหม่';tdbDirty()", 'sleep:3', crop='#tdb_ed')
    shot('05_tapedb_pick_file_dialog.png', nav('tdb'), 'sleep:2', 'tdbNew()', 'sleep:1', "$('tdb_code').value='691231';tdbCodeChg()", 'sleep:3', "tdbPick('cover')", 'sleep:3', crop='#tdb_ed')
    shot('06_tapedb_cover_selected_thumbnail.png', nav('tdb'), 'sleep:2', 'tdbNew()', 'sleep:1', "$('tdb_code').value='691231';tdbCodeChg()", 'sleep:3',
         f"TDB.cover={json.dumps(nc)};TDB.video={json.dumps(media + '/VDO/RERUN691231 THU ทดสอบปกใหม่ 1H30M.mp4')};tdbDrawMedia();tdbLenHint(true);$('tdb_topic').value='เทปปกใหม่';tdbDirty()", 'sleep:4', crop='#tdb_ed')
    shot('07_tapedb_delete_backups.png', nav('tdb'), 'sleep:2', "tdbEdit('691122')", 'sleep:3', "document.getElementById('tdb_dangerbox').open=true;document.querySelectorAll('#tdb_ed details')[1].open=true;tdbBackups()", 'sleep:3', crop='#tdb_ed')
finally:
    proc.terminate(); proc.wait(10)
print('shots done')
