import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""K: text templates + database picker + add-record (26 Nov 2026, t81u/t82u). Runs against the app API in --sim."""
import sys, json, time, subprocess, os
exec(open(_R('tests', 'run_sim_flow.py')).read().split('import threading')[0])
import urllib.parse as U
D = setup('K', 18807, lead=6000, dry='1', template='')
import catalog
rows = catalog.load_plan(); rows[0].update(code='691126', tape_code='690320', title='', description='', scroll_text=''); catalog.save_plan(rows)
p, key = run_engine(D, 18807, until='engine start', timeout=15, arm=False); time.sleep(1)
P = 18807
before = json.load(open(f'{D}/nights/691126/state.json'))['resolved'] if os.path.exists(f'{D}/nights/691126/state.json') else None
lst = curl(P, key, 'GET', '/text-templates')
check('K', {'builtin:title', 'builtin:description', 'builtin:scroll_text', 'builtin:share'} <= {x['id'] for x in lst}, f'lists templates.json text templates ({len(lst)})')
s = curl(P, key, 'GET', '/textdb/search?q=' + U.quote('ตัวอย่างหัวข้อ ก'))
check('K', any(r['tape_code'] == '690320' for r in s['rows']), f"search by topic finds 690320 (source {s['source']})")
s2 = curl(P, key, 'GET', '/textdb/search?q=6903')
check('K', s2['rows'] and all('6903' in r['tape_code'] for r in s2['rows'][:3]), 'search by code prefix')
t = curl(P, key, 'GET', '/textdb/tape?code=690320')
check('K', t['videos'] and t['videos'][0]['path'].endswith('.mp4'), f"tape detail lists video files ({len(t['videos'])})")
tt = catalog.load_templates()
# render each field from the database = exactly what the engine would build
res = catalog.resolve_night({'date': '2026-11-26', 'code': '691126', 'tape_code': '690320'})
for f, k in (('title', 'title'), ('description', 'description'), ('scroll_text', 'scroll_text')):
    r = curl(P, key, 'POST', '/text-templates/render', {'id': 'builtin:' + f, 'field': f, 'tape_code': '690320', 'code': '691126', 'video': res['video_resolved']})
    check('K', r['text'] == res[k] and not r['rule_warnings'], f'{f}: DB render == engine text, rules OK: {r["text"][:60]!r}')
r = curl(P, key, 'POST', '/text-templates/render', {'id': 'builtin:share', 'field': 'share', 'tape_code': '690320', 'code': '691126', 'video': res['video_resolved']})
check('K', r['text'] == res['share_template'] and r['live_placeholders'] == ['fb_link', 'yt_main_link', 'yt_second_link'], 'share: same as engine, links left for live time')
r = curl(P, key, 'POST', '/text-templates/render', {'id': 'builtin:title', 'field': 'title', 'tape_code': '690320', 'code': '691126', 'params': {'topic': 'หัวข้อที่พิมพ์เอง'}})
check('K', r['text'].startswith('RERUN691126 หัวข้อที่พิมพ์เอง') and [v for v in r['variables'] if v['name'] == 'topic'][0]['source'] == 'manual', f'manual value overrides DB: {r["text"]!r}')
bad = curl(P, key, 'POST', '/text-templates/render', {'text': 'RERUN{code} {topic}', 'field': 'scroll_text', 'tape_code': '690320', 'code': '691126'})
check('K', len(bad['rule_warnings']) == 2, f'scroll text with RERUN flagged: {bad["rule_warnings"]}')
sv = curl(P, key, 'POST', '/text-templates', {'field': 'title', 'name': 'ไม่มี RERUN', 'text': '{topic} {length_hm}'})
check('K', not sv.get('ok') and sv.get('errors'), 'saving a title template without RERUN{code} is refused')
sv = curl(P, key, 'POST', '/text-templates', {'field': 'title', 'name': 'ชื่อสั้น', 'text': 'RERUN{code} {topic}'})
check('K', sv.get('ok') and any(x['id'] == sv['id'] for x in curl(P, key, 'GET', '/text-templates?field=title')), f'new template saved: {sv.get("id")}')
sv2 = curl(P, key, 'POST', '/text-templates', {'id': sv['id'], 'field': 'title', 'name': 'ชื่อสั้น (แก้)', 'text': 'RERUN{code} {topic} ({length_th})'})
check('K', sv2.get('ok') and curl(P, key, 'GET', '/text-templates/' + sv['id'])['text'].endswith('({length_th})'), 'template edited')
gen = curl(P, key, 'POST', '/text-templates', {'field': 'title', 'name': 'ไลฟ์ทั่วไป', 'text': 'ไลฟ์พิเศษ {date}', 'scope': 'any'})
check('K', gen.get('ok'), 'scope "any" template (non-RERUN live) saved with warnings only')
d = curl(P, key, 'DELETE', '/text-templates?id=' + gen['id']); check('K', d.get('deleted') == 1, 'template deleted')
d = curl(P, key, 'DELETE', '/text-templates?id=builtin:title'); check('K', 'error' in d, 'builtin template cannot be deleted')
# ---- t82u: tape not in DB -> manual values -> save to DB -> searchable -> usable in plan
nf = curl(P, key, 'POST', '/text-templates/render', {'id': 'builtin:title', 'field': 'title', 'tape_code': '691120', 'code': '691127'})
check('K', not nf['tape_found'] and 'topic' in nf['missing'], 'tape 691120 not in DB -> variables missing')
man = {'topic': 'เทปใหม่ทดสอบ', 'length_hm': '1H05M'}
nf2 = curl(P, key, 'POST', '/text-templates/render', {'id': 'builtin:title', 'field': 'title', 'tape_code': '691120', 'code': '691127', 'params': man})
check('K', nf2['text'] == 'RERUN691127 เทปใหม่ทดสอบ 1H05M', f'manual values fill the text: {nf2["text"]!r}')
rec = {'code': '691120', 'topic': 'เทปใหม่ทดสอบ', 'date_th': 'วันศุกร์ที่ 20 พฤศจิกายน พ.ศ.2569', 'type': 'การสอน', 'duration': '1H05M',
       'description': 'เทปบันทึกการสอน เรื่อง "เทปใหม่ทดสอบ" วันศุกร์ที่ 20 พฤศจิกายน 2569', 'video': '/tmp/RERUN691120 test 1H05M.mp4'}
a = curl(P, key, 'POST', '/textdb/records', rec)
check('K', a.get('ok') and os.path.exists(f'{D}/tapes_local.json'), 'new tape saved to the app database (tapes_local.json)')
dup = curl(P, key, 'POST', '/textdb/records', rec)
check('K', not dup.get('ok') and dup.get('duplicate'), f'duplicate code refused: {dup.get("errors")}')
dup2 = curl(P, key, 'POST', '/textdb/records', dict(rec, code='690320'))
check('K', not dup2.get('ok') and dup2.get('duplicate'), 'code that exists in stream_list.xlsx refused')
badrec = curl(P, key, 'POST', '/textdb/records', {'code': '12', 'topic': '', 'duration': 'abc'})
check('K', not badrec.get('ok') and len(badrec['errors']) == 3, 'invalid record rejected (code, topic, duration)')
x = os.path.getmtime(f'{D}/stream_list.xlsx')
s3 = curl(P, key, 'GET', '/textdb/search?q=691120')
check('K', s3['rows'] and s3['rows'][0]['source'] == 'app' and s3['rows'][0]['topic'] == 'เทปใหม่ทดสอบ', 'new record appears in "pull from database" search')
r3 = curl(P, key, 'POST', '/text-templates/render', {'id': 'builtin:scroll_text', 'field': 'scroll_text', 'tape_code': '691120', 'code': '691127'})
check('K', r3['tape_found'] and r3['text'].startswith('เทปบันทึกการสอน เรื่อง "เทปใหม่ทดสอบ"') and not r3['rule_warnings'], f'DB pull now fills from the new record: {r3["text"][:50]!r}')
pl = curl(P, key, 'POST', '/plan', {'date': '2026-11-27', 'code': '691127', 'tape_code': '691120', 'enabled': '0', 'dry_run': '1'})
pv = pl['preview'][0]
check('K', pv['title'] == 'RERUN691127 เทปใหม่ทดสอบ 1H5M' and pv['description'].startswith('RERUN691127 เทปบันทึก') and 'not in catalog' not in ' '.join(pv['warnings']),
      f'plan row with the new tape resolves from the app database: {pv["title"]!r}')
check('K', os.path.getmtime(f'{D}/stream_list.xlsx') == x, 'stream_list.xlsx not modified')
# ---- plan fields share_text / cover_text
pl = curl(P, key, 'POST', '/plan', {'date': '2026-11-28', 'code': '691128', 'tape_code': '690320', 'enabled': '0', 'dry_run': '1',
                                     'share_text': 'RERUN691128 แชร์พิเศษ {topic}\n\n{fb_link}', 'cover_text': 'ปก {topic}'})
pv = pl['preview'][0]
check('K', pv['share_template'].startswith('RERUN691128 แชร์พิเศษ ตัวอย่างหัวข้อ ก') and '{fb_link}' in pv['share_template'] and pv['cover_text'] == 'ปก ตัวอย่างหัวข้อ ก',
      'plan share_text / cover_text with variables resolved, links kept for live')
pl = curl(P, key, 'POST', '/plan', {'date': '2026-11-29', 'code': '691129', 'tape_code': '690320', 'enabled': '0', 'dry_run': '1', 'share_text': 'แชร์ไม่มีรหัส'})
check('K', any('share text does not start' in w for w in pl['preview'][0]['warnings']), 'share text without RERUN<code> is warned')
p.terminate()
print('ALL PASS' if ok_all else 'SOME FAIL')
