"""Generates tests/fixtures/sample_stream_list.xlsx: an INVENTED tape list (same columns as a real stream_list.xlsx) used by the tests and
by the documentation screenshots. Usage: python3 make_sample_stream_list.py [out.xlsx]. Stdlib only."""
import sys, os, zipfile, datetime
from xml.sax.saxutils import escape
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), 'app'))
import tapedb
HDR = ['No', 'Recording date (BE yymmdd)', 'Recording date (Thai)', 'Day', 'Short title', 'Type', 'Length', 'Times already streamed', 'Last live date',
       'Video file path', 'Cover path', 'Status', 'Restream title', 'Description', 'All live dates (LINE Keep post dates)', 'Notes']
SPECIAL = {'690320': ('ตัวอย่างหัวข้อ ก', 'การสอน', '1H20M', 7), '690327': ('ตัวอย่างหัวข้อ ข', 'การสอน', '1H37M', 5),
           '690626': ('ตัวอย่างหัวข้อ ค (ตัวอย่าง)', 'การสอน', '1H44M', 2), '691010': ('ตัวอย่างหัวข้อ ง', 'บรรยาย', '1H25M', 1),
           '691017': ('ตัวอย่างหัวข้อ จ', 'บรรยาย', '1H43M', 2)}


def rows():
    out = [['1', '600107', None, None, 'ตัวอย่างเทปเก่า', 'บรรยาย', '', '3', '2024-02-29 (670229)', 'NOT FOUND', 'NOT FOUND', 'No video (pre-2569) / No length', None,
            'เทปบันทึกบรรยาย "ตัวอย่างเทปเก่า" (ข้อมูลสมมติ)', '670229', 'sample row, no video']]
    d = datetime.date(2026, 3, 20); n = 0
    while d <= datetime.date(2026, 10, 17):
        if d.weekday() == 4 and d <= datetime.date(2026, 6, 26) or d in (datetime.date(2026, 10, 10), datetime.date(2026, 10, 17)):
            code = f'{(d.year + 543) % 100:02d}{d.month:02d}{d.day:02d}'
            n += 1
            t = SPECIAL.get(code) or (f'ตัวอย่างหัวข้อ {n}', 'การสอน', f'1H{10 + n % 40:02d}M', 1 + n % 5)
            out.append([str(200 + n), code, None, None, t[0], t[1], t[2], str(t[3]), None, None, None, 'Ready', None,
                        f'เทปบันทึก{t[1]} "{t[0]}" (ข้อมูลสมมติสำหรับทดสอบ)', code, ''])
        d += datetime.timedelta(days=1)
    for r in out:
        f = tapedb.date_fields(r[1])
        day = f['day']; code = r[1]; ready = r[11] == 'Ready'
        r[2] = f['date_th']; r[3] = day
        sh = day.split()[0]
        if ready:
            r[9] = f'D:\\VDO 2569\\{code} {sh} {r[4]}\\RERUN{code} {sh} {r[4]} {r[6]}.mp4'
            r[10] = f'D:\\VDO 2569\\RERUN Cover\\RERUN{code} {sh} {r[4]}.jpg'
            r[8] = f'2026-10-10 ({code})'
        r[12] = 'RERUN{LIVE_DATE} ' + r[4] + (' ' + r[6] if r[6] else '')
    return out


def col(i): return chr(65 + i)


def write(path):
    data = [HDR] + rows()
    sh = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
    for ri, r in enumerate(data, 1):
        sh.append(f'<row r="{ri}">' + ''.join(f'<c r="{col(ci)}{ri}" t="inlineStr"><is><t xml:space="preserve">{escape(str(v))}</t></is></c>' for ci, v in enumerate(r) if v not in (None, '')) + '</row>')
    sh.append('</sheetData></worksheet>')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        z.writestr('_rels/.rels', '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('xl/workbook.xml', '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Streams" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml', ''.join(sh))


if __name__ == '__main__':
    write(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'sample_stream_list.xlsx'))
    print('written')
