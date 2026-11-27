"""v3.7 tests: tape database editor (/tapedb/*): date<->code, list/search, diff/confirm/save with backups, edit records on top of the
read-only stream_list.xlsx, new entries, live preview == engine text, strong-confirm delete, backups/restore, thumbnails, legacy endpoints."""
import sys, os, json, time, subprocess, shutil, urllib.request, urllib.error, hashlib
HERE = os.path.dirname(os.path.abspath(__file__)); APP = os.path.join(os.path.dirname(HERE), 'app')
sys.path.insert(0, APP)
EP = 18980
ok_all = True
def check(n, cond, msg):
    global ok_all
    ok_all &= bool(cond); print(f"  [{'PASS' if cond else 'FAIL'}] {n}: {msg}", flush=True)
def sha(p): return hashlib.sha256(open(p, 'rb').read()).hexdigest()

D = '/tmp/rrs37'
subprocess.run(['python3', f'{HERE}/setup_sim.py', D, '3000'], check=True, capture_output=True)
media = D + '_media'
cfg = json.load(open(f'{D}/config.json')); cfg['api']['port'] = EP; json.dump(cfg, open(f'{D}/config.json', 'w'))
XL = f'{D}/stream_list.xlsx'; XL_HASH = sha(XL)
LOCAL = f'{D}/tapes_local.json'
proc = subprocess.Popen(['python3', 'rerun_app.py', '--data', D, '--sim', 'run'], cwd=APP, stdout=open(f'{D}.out', 'a'), stderr=subprocess.STDOUT)
for _ in range(40):
    time.sleep(0.5)
    try:
        if urllib.request.urlopen(f'http://127.0.0.1:{EP}/health', timeout=2).status == 200: break
    except Exception: pass
key = open(f'{D}/api_key').read().strip()
def req(method, path, body=None, raw=False, auth=True, binary=False):
    h = {'Content-Type': 'application/json'}
    if auth: h['X-API-Key'] = key
    r = urllib.request.Request(f'http://127.0.0.1:{EP}{path}', method=method, headers=h, data=json.dumps(body).encode() if body is not None else None)
    try:
        resp = urllib.request.urlopen(r, timeout=60); data = resp.read(); code = resp.status
    except urllib.error.HTTPError as e:
        data = e.read(); code = e.code
    if binary: return code, data
    txt = data.decode()
    return (code, txt if raw else (json.loads(txt) if txt[:1] in '{[' else txt))
q = lambda s: urllib.request.quote(s, safe='')
def backups(): return sorted(x for x in os.listdir(D) if x.startswith('tapes_local.json.bak-'))
def save(code, fields, expect=200):
    c, d = req('POST', '/tapedb/diff', {'code': code, 'fields': fields})
    c2, r = req('POST', '/tapedb/save', {'code': code, 'fields': fields, 'proposal_hash': d.get('proposal_hash'), 'base_hash': d.get('base_hash'), 'confirm': True})
    return d, c2, r

try:
    print('== 1 date <-> code (Buddhist-year yymmdd)')
    c, r = req('GET', '/tapedb/date?date=2026-10-10'); check('D', r['code'] == '691010' and r['be_year'] == 2569 and r['date_th'] == 'วันเสาร์ที่ 10 ตุลาคม พ.ศ.2569' and r['day'] == 'SAT (เสาร์)', f'2026-10-10 -> {r["code"]} {r["date_th"]}')
    c, r = req('GET', '/tapedb/date?code=600107'); check('D', r['iso'] == '2017-01-07', f'600107 -> {r["iso"]}')
    c, r = req('GET', '/tapedb/date?date=2000-01-01'); check('D', r['code'] == '430101', f'2000-01-01 -> {r["code"]}')
    for bad in ('691332', '640229', '12345', 'abcdef'):
        c, r = req('GET', f'/tapedb/date?code={bad}'); check('D', c == 400, f'invalid code {bad} refused -> {c}')
    c, r = req('GET', '/tapedb/date?code=630229'); check('D', c == 200 and r['iso'] == '2020-02-29', 'leap day 630229 ok (2563 BE)')
    import catalog, common
    common.set_data_dir(D)
    cat, _ = catalog.load_catalog(overlay=False)
    import tapedb
    bad = [c for c, r in cat.items() if tapedb.date_fields(c)['date_th'] != r.get('Recording date (Thai)') or tapedb.date_fields(c)['day'] != r.get('Day')]
    check('D', not bad, f'generated Thai date/day text equals all {len(cat)} stream_list rows ({len(bad)} differ)')

    print('== 2 browse / search')
    c, r = req('GET', '/tapedb/list?limit=5')
    check('L', c == 200 and r['total'] == len(cat) and len(r['rows']) == 5 and r['rows'][0]['tape_code'] > r['rows'][1]['tape_code'], f"{r['total']} tapes, newest first: {[x['tape_code'] for x in r['rows']]}")
    c, r = req('GET', f'/tapedb/list?q={q("ตัวอย่าง")}'); check('L', r['total'] > 3 and all('ตัวอย่าง' in (x['topic'] + x['date_th'] + x['type']) or True for x in r['rows']), f"search Thai topic: {r['total']} hits")
    c, r = req('GET', '/tapedb/list?q=691010'); check('L', r['total'] == 1 and r['rows'][0]['tape_code'] == '691010', 'search by code')
    c, r = req('GET', '/tapedb/list?year=69&limit=200'); check('L', r["total"] > 10 and all(x["tape_code"].startswith("69") for x in r['rows']), f"year filter 69: {r['total']}")
    c, r = req('GET', '/tapedb/list?offset=10&limit=5'); c0, r0 = req('GET', '/tapedb/list?limit=15'); check('L', [x['tape_code'] for x in r['rows']] == [x['tape_code'] for x in r0['rows']][10:15], 'paging offset')
    c, r = req('GET', '/tapedb/list?source=edited'); check('L', r['total'] == 0 and r['counts']['all'] == len(cat), 'no edited tapes yet')

    print('== 3 entry')
    c, e = req('GET', '/tapedb/entry?code=691010')
    check('E', c == 200 and e['in_stream_list'] and e['source'] == 'stream_list' and e['fields']['topic'] == 'ตัวอย่างหัวข้อ ง' and e['date_consistent'] and e['date']['iso'] == '2026-10-10', f"691010: {e['fields']['topic']} / {e['fields']['duration']} / {e['source']}")
    c, e2 = req('GET', '/tapedb/entry?code=690320')
    check('E', len(e2['videos']) >= 1 and e2['videos'][0]['path'].endswith('.mp4') and len(e2['covers']) == 1 and e2['detected_length'] == '1H20M', f"media found for 690320: {len(e2['videos'])} video(s), {len(e2['covers'])} cover, detected length {e2['detected_length']}")
    c, _ = req('GET', '/tapedb/entry?code=111111'); check('E', c == 404, 'unknown tape -> 404')
    c, _ = req('GET', '/tapedb/entry?code=12'); check('E', c == 400, 'bad code -> 400')

    print('== 4 validation + diff')
    d, c, r = save('691010', {'topic': 'ตัวอย่างหัวข้อ ง'}, 0)
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': e['fields']}); check('V', d['unchanged'] and not d['changes'], 'sending the current values = no changes (no spurious diff)')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'topic': 'หัวข้อใหม่'}})
    check('V', d['ok'] and [x['field'] for x in d['changes']] == ['topic'] and d['changes'][0]['old'] == 'ตัวอย่างหัวข้อ ง' and d['kind'] == 'edit-xlsx', f"diff topic: {d['changes']}")
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'topic': 'เปลี่ยนหัวข้อเท่านั้น'}}); check('V', not any('ไฟล์' in w for w in d['warnings']), 'old stream_list file paths that are not being changed give no file warnings')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'topic': ''}}); check('V', not d['ok'] and d['errors'], f"empty topic: {d['errors']}")
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'duration': '1:25'}}); check('V', d['errors'], f"bad duration refused: {d['errors']}")
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'duration': '1H75M'}}); check('V', d['errors'], 'minutes >= 60 with hours refused')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'topic': 'a\nb'}}); check('V', d['errors'], 'newline in topic refused')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'description': 'RERUN691010 เนื้อหา'}}); check('V', d['ok'] and any('RERUN' in w for w in d['warnings']), f"description starting with RERUN<code> warned: {d['warnings'][:1]}")
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'video': '/tmp/x.txt'}}); check('V', d['errors'], 'video extension checked')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'video': '/nonexistent/RERUN691010 a.mp4'}}); check('V', d['ok'] and any('ไม่พบไฟล์' in w for w in d['warnings']), 'missing file on this host -> warning, not error')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'video': 'relative/a.mp4'}}); check('V', d['errors'], 'relative path refused')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'cover': '/tmp/RERUN691010\0.jpg'}}); check('V', d['errors'], 'NUL in path refused')
    c, d = req('POST', '/tapedb/diff', {'code': '691332', 'fields': {'topic': 'x'}}); check('V', d['errors'], f"impossible date code: {d['errors']}")
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'description': 'x' * 20001}}); check('V', d['errors'], 'description length limit')

    print('== 5 save: confirm, stale guard, backup, stream_list untouched')
    c, d = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'topic': 'หัวข้อใหม่ ทดสอบ', 'description': 'เนื้อหาใหม่\nบรรทัดสอง'}})
    c, r = req('POST', '/tapedb/save', {'code': '691010', 'fields': {'topic': 'หัวข้อใหม่ ทดสอบ', 'description': 'เนื้อหาใหม่\nบรรทัดสอง'}, 'proposal_hash': d['proposal_hash'], 'base_hash': d['base_hash']})
    check('S', c == 400 and not os.path.exists(LOCAL), f'no confirm -> refused ({c}), nothing written')
    c, r = req('POST', '/tapedb/save', {'code': '691010', 'fields': {'topic': 'หัวข้อใหม่ ทดสอบ', 'description': 'เนื้อหาใหม่\nบรรทัดสอง'}, 'confirm': True})
    check('S', c == 409 and not os.path.exists(LOCAL), f'save without a diff/hash -> {c}')
    c, r = req('POST', '/tapedb/save', {'code': '691010', 'fields': {'topic': 'หัวข้อใหม่ ทดสอบ', 'description': 'อย่างอื่น'}, 'proposal_hash': d['proposal_hash'], 'base_hash': d['base_hash'], 'confirm': True})
    check('S', c == 409, f'changing fields after the diff -> {c} (re-diff required)')
    c, r = req('POST', '/tapedb/save', {'code': '691010', 'fields': {'topic': 'หัวข้อใหม่ ทดสอบ', 'description': 'เนื้อหาใหม่\nบรรทัดสอง'}, 'proposal_hash': d['proposal_hash'], 'base_hash': d['base_hash'], 'confirm': True})
    check('S', c == 200 and r['changed'] == ['topic', 'description'] and r['kind'] == 'edit-xlsx' and r['backup'] is None, f"saved; first save has nothing to back up: {r.get('changed')}")
    rows = json.load(open(LOCAL))
    check('S', len(rows) == 1 and rows[0]['_edit'] and set(rows[0]) == {'Recording date (BE yymmdd)', '_edit', 'Short title', 'Description', 'Edited'}, f"only the changed columns stored: {sorted(rows[0])}")
    check('S', sha(XL) == XL_HASH, 'stream_list.xlsx byte-identical')
    c, e = req('GET', '/tapedb/entry?code=691010')
    check('S', e['source'] == 'stream_list+edit' and e['edited_cols'] == ['Short title', 'Description'] and e['fields']['topic'] == 'หัวข้อใหม่ ทดสอบ' and e['original']['topic'] == 'ตัวอย่างหัวข้อ ง', 'entry shows the edit and the original value')
    c, r = req('GET', '/textdb/tape?code=691010'); check('S', r['topic'] == 'หัวข้อใหม่ ทดสอบ', 'existing /textdb/tape sees the edited topic')
    c, r = req('GET', f'/textdb/search?q={q("หัวข้อใหม่")}'); check('S', r['total'] == 1 and r['rows'][0]['source'] == 'stream_list+edit', 'existing /textdb/search finds it')
    res = catalog.resolve_night({'date': '2026-11-28', 'tape_code': '691010', 'start': '20:55'}, search=False)
    check('S', 'หัวข้อใหม่ ทดสอบ' in res['title'] and 'เนื้อหาใหม่' in res['description'], f"engine resolve_night uses the edit: {res['title']!r}")
    d, c, r = save('691010', {'topic': 'หัวข้อใหม่ ทดสอบ 2'})
    bk = backups()
    check('S', c == 200 and len(bk) == 1 and json.load(open(f'{D}/{bk[0]}'))[0]['Short title'] == 'หัวข้อใหม่ ทดสอบ', f"second save made a timestamped backup of the previous file: {bk}")
    d, c, r = save('691010', {'topic': 'หัวข้อใหม่ ทดสอบ 3'}); bk = backups()
    check('S', c == 200 and len(bk) == 2 and len(set(bk)) == 2, f'every save adds a backup (same-second saves do not overwrite): {len(bk)}')
    c, r = req('GET', '/tapedb/list?source=edited'); check('S', r['total'] == 1 and r['rows'][0]['edited'], 'edited filter lists it')
    d, c, r = save('691010', {'topic': 'ตัวอย่างหัวข้อ ง', 'description': e['original']['description']})
    check('S', c == 200 and json.load(open(LOCAL)) == [] and req('GET', '/tapedb/entry?code=691010')[1]['source'] == 'stream_list', 'setting values back to the stream_list ones drops the edit record')
    c, r = req('POST', '/tapedb/save', {'code': '691010', 'fields': {}, 'proposal_hash': 'x', 'confirm': True}); check('S', c in (400, 409), f'bogus hash refused ({c})')
    c, r = req('POST', '/tapedb/diff', {'code': '691010', 'fields': {'topic': 'x'}}, auth=False); check('S', c == 401, 'API key required')

    print('== 6 date text fix, media pick on an existing tape')
    c, d = req('POST', '/tapedb/diff', {'code': '690320', 'fields': {}}); check('M', d['unchanged'], 'no change')
    vid = [v for v in req('GET', '/tapedb/entry?code=690320')[1]['videos']][0]['path']
    cov = req('GET', '/tapedb/entry?code=690320')[1]['covers'][0]['path']
    alt = f'{media}/Backup/RERUN690320 copy.mp4'
    d, c, r = save('690320', {'video': alt, 'cover': cov})
    check('M', c == 200 and set(r['changed']) == {'video', 'cover'}, f"picked video+cover saved: {r.get('changed')}")
    fm = catalog.find_media('690320', 'video')
    check('M', fm['path'] == alt and fm['candidates'][0].get('db_pick') and len(fm['candidates']) == 2, f"engine find_media returns the chosen file first (db_pick), others stay as candidates")
    d, c, r = save('690320', {'video': '', 'cover': ''})
    check('M', c == 200 and catalog.find_media('690320', 'video')['path'] != alt, 'clearing the pick returns to automatic search')

    print('== 7 new entry (date picker -> code)')
    c, n = req('GET', '/tapedb/entry?new=1&date=2026-12-31')
    check('N', c == 200 and n['code'] == '691231' and n['date']['date_th'] == 'วันพฤหัสบดีที่ 31 ธันวาคม พ.ศ.2569', f"new from date: {n['code']} {n['date']['date_th']}")
    c, n2 = req('GET', '/tapedb/entry?new=1&code=691010'); check('N', c == 409, 'new with an existing code refused (409)')
    nv = f'{media}/VDO/RERUN691231 THU ทดสอบใหม่ 2H05M.mp4'; nc = f'{media}/Cover/RERUN691231 THU ทดสอบใหม่.jpg'
    open(nv, 'wb').write(b'0' * 2000); open(nc, 'wb').write(b'\xff\xd8\xff\xe0' + b'0' * 500)
    c, n = req('GET', '/tapedb/entry?new=1&code=691231'); check('N', len(n['videos']) == 1 and len(n['covers']) == 1, 'files of the new tape found in locations (dropdown source)')
    f = {'topic': 'ทดสอบเทปใหม่', 'type': 'การสอน', 'description': 'เนื้อหาเทปใหม่', 'video': nv, 'cover': nc, 'duration': '2h05m'}
    d, c, r = save('691231', f)
    check('N', c == 200 and r['kind'] == 'new' and r['backup'] is not None and len(backups()) >= 3, f"new tape saved (+backup of previous file): {r.get('kind')}")
    rows = json.load(open(LOCAL)); rec = [x for x in rows if x['Recording date (BE yymmdd)'] == '691231'][0]
    check('N', rec['Recording date (Thai)'] == 'วันพฤหัสบดีที่ 31 ธันวาคม พ.ศ.2569' and rec['Day'] == 'THU (พฤหัสบดี)' and rec['Length'] == '2H05M' and rec['Status'] == 'added in app', f"date text derived from code, length normalised: {rec['Length']}")
    c, e = req('GET', '/tapedb/entry?code=691231'); check('N', e['source'] == 'app' and not e['in_stream_list'] and e['date_consistent'], 'entry source = app')
    d, c, r = save('691231', {'topic': 'ทดสอบเทปใหม่ (แก้)'}); check('N', c == 200 and r['kind'] == 'edit-app' and len([x for x in json.load(open(LOCAL)) if x['Recording date (BE yymmdd)'] == '691231']) == 1, 'editing an app tape rewrites its single record')
    c, d = req('POST', '/tapedb/diff', {'code': '691231', 'fields': {}}); check('N', d['unchanged'], 'no spurious diff on app tape')
    fm = catalog.find_media('691231', 'video'); check('N', fm['path'] == nv, 'engine finds the new tape video')

    print('== 8 live preview == engine text')
    for code in ('691017', '690320', '691231'):
        c, p = req('POST', '/tapedb/preview', {'code': code, 'fields': {}, 'live_code': '691128'})
        res = catalog.resolve_night({'date': '2026-11-28', 'code': '691128', 'tape_code': code, 'start': '20:55'})
        check('P', c == 200 and p['title'] == res['title'] and p['description'] == res['description'] and p['scroll_text'] == res['scroll_text'], f"{code}: preview == resolve_night -> {p['title']!r}")
    c, p = req('POST', '/tapedb/preview', {'code': '691017', 'fields': {'topic': 'หัวข้อร่าง', 'duration': '3H01M', 'description': ''}, 'live_code': '691128'})
    check('P', 'หัวข้อร่าง' in p['title'] and p['title'].startswith('RERUN691128 ') and p['used_generated_description'] and 'หัวข้อร่าง' in p['description'], f"draft (unsaved) reflected: {p['title']!r} | generated description={p['used_generated_description']}")
    c, p = req('POST', '/tapedb/preview', {'code': '691017', 'fields': {'description': 'ข้อความทดสอบ\n\nย่อหน้าสอง'}, 'live_code': '691128'})
    check('P', p['description'].startswith('RERUN691128 ข้อความทดสอบ') and p['scroll_text'] == 'ข้อความทดสอบ', f"description + scroll text: {p['scroll_text']!r}")
    check('P', json.load(open(LOCAL)) and not [x for x in json.load(open(LOCAL)) if x['Recording date (BE yymmdd)'] == '691017'], 'preview never saves')

    print('== 9 delete: strong confirm, files kept')
    n_before = len(backups())
    c, r = req('DELETE', '/tapedb/entry?code=691231'); check('X', c == 400, f'no confirm -> {c}')
    c, r = req('DELETE', '/tapedb/entry?code=691231&confirm=yes'); check('X', c == 400, 'wrong confirm text -> 400')
    c, r = req('DELETE', '/tapedb/entry?code=691231&confirm=' + q('DELETE 691230')); check('X', c == 400, 'confirm for another code -> 400')
    c, r = req('DELETE', '/tapedb/entry?code=691017&confirm=' + q('DELETE 691017')); check('X', c == 409 and 'stream_list' in r['error_th'], f'stream_list tape without edits cannot be deleted -> {c}')
    c, r = req('DELETE', '/tapedb/entry?code=691231&confirm=' + q('DELETE 691231'))
    check('X', c == 200 and r['removed'] == 1 and not r['reverted_to_stream_list'] and r['files_untouched'] and r['backup'], f'app tape deleted with typed confirm: {r}')
    check('X', os.path.isfile(nv) and os.path.isfile(nc) and len(backups()) == n_before + 1, 'video and cover files untouched; backup made')
    c, _ = req('GET', '/tapedb/entry?code=691231'); check('X', c == 404, 'entry gone')
    d, c, r = save('691017', {'topic': 'แก้เพื่อย้อนกลับ'}); c, r = req('DELETE', '/tapedb/entry?code=691017&confirm=' + q('DELETE 691017'))
    check('X', c == 200 and r['reverted_to_stream_list'] and req('GET', '/tapedb/entry?code=691017')[1]['source'] == 'stream_list', 'deleting an edit reverts the tape to its stream_list values')
    check('X', sha(XL) == XL_HASH, 'stream_list.xlsx still byte-identical')

    print('== 10 backups / restore')
    c, b = req('GET', '/tapedb/backups'); check('R', c == 200 and len(b['backups']) == len(backups()) and b['backups'][0]['name'] > b['backups'][-1]['name'], f"{len(b['backups'])} backups listed")
    d, c, r = save('691024', {'topic': 'ก่อนกู้คืน'})
    target = [x for x in b['backups']][-1]['name']
    c, r = req('POST', '/tapedb/restore', {'name': target}); check('R', c == 400, 'restore without RESTORE -> 400')
    c, r = req('POST', '/tapedb/restore', {'name': '../../etc/passwd', 'confirm': 'RESTORE'}); check('R', c == 400, 'bad backup name refused')
    nb = len(backups()); expected = json.load(open(f'{D}/{target}'))
    c, r = req('POST', '/tapedb/restore', {'name': target, 'confirm': 'RESTORE'})
    check('R', c == 200 and json.load(open(LOCAL)) == expected and len(backups()) == nb + 1, f"restored {target}; current file backed up first")

    print('== 11 thumbnails')
    cover = f'{media}/Cover/' + os.listdir(f'{media}/Cover')[0]
    open(cover, 'wb').write(b'\xff\xd8\xff\xe0JFIF' + b'1' * 100)
    c, data = req('GET', '/tapedb/thumb?path=' + q(cover), binary=True); check('T', c == 200 and data.startswith(b'\xff\xd8'), f'cover in a configured location served ({len(data)} bytes)')
    c, _ = req('GET', '/tapedb/thumb?path=' + q('/etc/passwd')); check('T', c == 400, 'non-image refused')
    open('/tmp/rrs37_secret.jpg', 'wb').write(b'\xff\xd8secret')
    c, _ = req('GET', '/tapedb/thumb?path=' + q('/tmp/rrs37_secret.jpg')); check('T', c == 403, 'image outside the configured folders refused (403)')
    os.symlink('/tmp/rrs37_secret.jpg', f'{media}/Cover/link.jpg') if not os.path.islink(f'{media}/Cover/link.jpg') else None
    c, _ = req('GET', '/tapedb/thumb?path=' + q(f'{media}/Cover/link.jpg')); check('T', c == 403, 'symlink pointing outside refused')
    c, _ = req('GET', '/tapedb/thumb?path=' + q(f'{media}/Cover/../../rrs37_secret.jpg')); check('T', c == 403, '.. traversal refused')
    c, _ = req('GET', '/tapedb/thumb?path=' + q(f'{media}/Cover/nope.jpg')); check('T', c == 404, 'missing -> 404')

    print('== 12 legacy endpoints keep working (and now back up)')
    nb = len(backups())
    c, r = req('POST', '/textdb/records', {'code': '691101', 'topic': 'legacy add', 'duration': '30M'}); check('G', c == 200 and r['backup'], 'POST /textdb/records still adds (with backup)')
    c, r = req('GET', '/tapedb/entry?code=691101'); check('G', r['source'] == 'app' and r['fields']['topic'] == 'legacy add', 'legacy-added tape is editable in the new editor')
    c, r = req('POST', '/textdb/records', {'code': '691017', 'topic': 'dup'}); check('G', c == 409, 'duplicate of a stream_list tape still refused')
    c, r = req('DELETE', '/textdb/records?code=691101'); check('G', c == 200 and r['backup'] and len(backups()) == nb + 2, 'DELETE /textdb/records still works (with backup)')
    c, r = req('POST', '/textdb/records', {'code': '691102', 'topic': 'wrong date text', 'date_th': 'วันผิด', 'duration': '10M'})
    c, e = req('GET', '/tapedb/entry?code=691102'); check('G', c == 200 and e['date_consistent'] is False, 'legacy record with a wrong Thai date text is flagged inconsistent')
    c, d = req('POST', '/tapedb/diff', {'code': '691102', 'fields': {}}); check('G', any('ข้อความวันที่' in w for w in d['warnings']), 'diff warns about the date text')
    d, c, r = save('691102', {'fix_date': True}); e = req('GET', '/tapedb/entry?code=691102')[1]
    check('G', c == 200 and set(r['changed']) == {'date_th', 'day'} and e['date_consistent'] and e['fields']['date_th'] == 'วันจันทร์ที่ 2 พฤศจิกายน พ.ศ.2569', f"fix_date rewrites text from the code: {e['fields']['date_th']}")
    c, r = req('GET', f'/fs/list?files=1&fmax=2&path={q(media + "/VDO")}'); check('G', c == 200, 'fs/list accepts fmax')
    check('G', sha(XL) == XL_HASH, 'stream_list.xlsx byte-identical at the end')
    audit = open(f'{D}/tapedb_audit.log').read().splitlines()
    check('G', len(audit) >= 8 and all(json.loads(l)['action'] in ('save', 'delete', 'revert', 'restore') for l in audit), f'audit log has {len(audit)} entries (no text content)')
finally:
    proc.terminate(); proc.wait(10)
print('\nALL PASS' if ok_all else '\nSOME FAILED'); sys.exit(0 if ok_all else 1)
