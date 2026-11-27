"""Notify-only Telegram sender (no bot commands, never reads chats after setup).
Files in the data dir (mode 0600):  telegram_token  (bot token)   telegram_chat_id  (numeric chat id)
Sends only live-stream status: live started, share text (links ready), VDO switched, channels OFF, ended,
problem alerts, and test messages. Persistent outbox (outbox_tg/) with retries; problem alerts de-duplicated."""
import json, os, time, re, threading, urllib.request, urllib.parse
import common
from common import write_json, read_json, read_text, log, iso

API = os.environ.get('GROKOBS_TG_API') or 'https://api.telegram.org/bot{}/sendMessage'   # env override only for sims
SEND_EVENTS = ('live_started', 'share_ready', 'share_partial', 'vdo_switched', 'channels_off', 'ended', 'error', 'problem', 'test', 'copied')
ERR_TH = {
    'vdo_not_playing': 'วิดีโอไม่เล่น / เล่นไม่ปกติ', 'vdo_missed': 'สลับไปวิดีโอไม่ทันเวลา (ไม่ได้สลับอัตโนมัติ)',
    'start_missed': 'เริ่มสตรีมไม่ทันเวลา (ไม่ได้เริ่มอัตโนมัติ)', 'links_missing': 'ได้ลิงก์ไม่ครบ',
    'restream_auth': 'โทเคน Restream ใช้ไม่ได้', 'restream_auth_stale': 'Restream ปฏิเสธโทเคน',
    'last_resort_refresh': 'ต่ออายุโทเคน Restream แบบฉุกเฉิน', 'recheck_flip_back': 'ช่องเปิดกลับเองหลังจบไลฟ์ — ตรวจ Restream ด่วน'}


TEST_TH = ('🧪 ข้อความทดสอบ (ไม่ใช่การไลฟ์)\n'
           'บอท RERUN message เชื่อมกับโปรแกรม RERUN บนเครื่องนี้ แล้ว\n'
           'จากนี้จะแจ้งเฉพาะสถานะไลฟ์: เริ่มไลฟ์ · ข้อความแชร์พร้อมลิงก์ 3 ช่อง · สลับไปวิดีโอ · ปิดช่อง/จบไลฟ์ · แจ้งปัญหา')


class Telegram:
    def __init__(self):
        self.dir = common.DATA / 'outbox_tg'
        self.dir.mkdir(parents=True, exist_ok=True)
        self._seen = {}
        self.lock = threading.Lock()
        self.last = read_json(common.DATA / 'telegram_last.json', {}) or {}

    def token(self):
        return read_text(common.DATA / 'telegram_token').strip()

    def chat(self):
        return read_text(common.DATA / 'telegram_chat_id').strip()

    def configured(self):
        return bool(self.token() and self.chat())

    # ---------------------------------------------------------------- formatting
    @staticmethod
    def fmt(event, code, p):
        tag = f'RERUN{code}' if code and str(code)[:1].isdigit() else str(code or '')
        dry = '\n(โหมดทดลอง — ไม่ได้ออกอากาศจริง)' if p.get('dry_run') else ''
        now = time.strftime('%H:%M')
        if event == 'live_started':
            return f'🔴 เริ่มไลฟ์แล้ว {tag} ({now} น.)' + (f"\n{p['title']}" if p.get('title') else '') + dry
        if event == 'share_ready':
            return (p.get('share_text') or '').strip() or None          # exactly the share_<code>.txt text, to copy
        if event == 'share_partial':
            return f"⚠️ {tag}: ได้ลิงก์ยังไม่ครบ (ขาด {', '.join(p.get('missing') or [])}) — กำลังดึงใหม่" + dry
        if event == 'vdo_switched':
            return f'▶️ สลับไปเล่นวิดีโอแล้ว {tag} ({now} น.)' + dry
        if event == 'channels_off':
            return f'⏹ ปิดช่องครบ 3 ช่องแล้ว {tag} ({now} น.) — กำลังหยุดสตรีม' + dry
        if event == 'ended':
            w = len(p.get('warnings') or [])
            return f'✅ จบไลฟ์ {tag} เรียบร้อย ({now} น.) — ช่องปิดครบ หยุดสตรีมแล้ว' + (f'\nมีคำเตือน {w} รายการ (ดูในโปรแกรม)' if w else '') + dry
        if event == 'error':
            e = p.get('error') or ''
            t = f"⚠️ ปัญหา {tag}: {ERR_TH.get(e, e)}"
            if p.get('message'):
                t += f"\n{p['message']}"
            if p.get('channels') or p.get('missing'):
                t += f"\nช่อง: {', '.join(map(str, p.get('channels') or p.get('missing')))}"
            return t + dry
        if event == 'problem':
            return f"⚠️ ปัญหา {tag}: {p.get('message', '')}" + dry
        if event == 'copied':
            import copylog
            return copylog.fmt_th(p)
        if event == 'test':
            return p.get('message') or f'🧪 ข้อความทดสอบจากโปรแกรม RERUN ({now} น.) — ไม่ใช่การไลฟ์'
        return None

    def enqueue(self, event, code, payload):
        if event not in SEND_EVENTS or not self.configured():
            return None
        text = self.fmt(event, code, payload)
        if not text:
            return None
        if event == 'problem':   # same problem at most once per 10 min
            key = re.sub(r'[\d:.#]+', '', text)[:90]
            with self.lock:
                if time.time() - self._seen.get(key, 0) < 600:
                    return None
                self._seen[key] = time.time()
        items = [text]
        if event == 'error' and payload.get('share_text'):
            items.append(payload['share_text'].strip())          # still give the (partial) share text to copy
        for i, t in enumerate(items):
            p = self.dir / f"{int(time.time()*1000)}_{i}_{event}_{code}.json"
            write_json(p, {'event': event, 'code': code, 'text': t[:4000], 'attempts': 0, 'next_try': 0, 'queued': iso()}, 0o600)
        log('telegram queued', event, code)
        return True

    def send_now(self, text):
        data = urllib.parse.urlencode({'chat_id': self.chat(), 'text': text, 'disable_web_page_preview': 'true'}).encode()
        try:
            r = json.load(urllib.request.urlopen(urllib.request.Request(API.format(self.token()), data=data), timeout=15))
            return bool(r.get('ok')), 'ok' if r.get('ok') else str(r.get('description'))[:120]
        except Exception as e:
            return False, f'{type(e).__name__} {getattr(e, "code", "")}'   # never include the URL (it has the token)

    def discover(self):
        """Setup only: while telegram_chat_id is missing, look (every 30 s) for the first PRIVATE chat that wrote
        to the bot (/start or 'hi'), save its id (0600) and queue one Thai test message. No commands are handled."""
        if not self.token() or self.chat() or time.time() - getattr(self, '_disc_at', 0) < 30:
            return None
        self._disc_at = time.time()
        url = (os.environ.get('GROKOBS_TG_API') or 'https://api.telegram.org/bot{}/sendMessage').replace('sendMessage', 'getUpdates')
        try:
            r = json.load(urllib.request.urlopen(url.format(self.token()) + '?timeout=0', timeout=15))
        except Exception as e:
            return None
        for u in r.get('result') or []:
            m = u.get('message') or u.get('edited_message') or {}
            c = m.get('chat') or {}
            if c.get('type') == 'private' and c.get('id'):
                common.atomic_write(common.DATA / 'telegram_chat_id', str(c['id']), 0o600)
                log('telegram chat_id saved', c['id'])
                self.enqueue('test', '', {'message': TEST_TH})
                return c['id']
        return None

    def flush(self):
        self.discover()
        for p in sorted(self.dir.glob('*.json')):
            it = read_json(p)
            if not it or it.get('next_try', 0) > time.time():
                continue
            ok, msg = self.send_now(it['text'])
            it['attempts'] += 1; it['last_result'] = msg
            if ok:
                d = common.DATA / 'outbox_tg_sent'; d.mkdir(exist_ok=True)
                write_json(d / p.name, it, 0o600); p.unlink()
                self.last = {'event': it['event'], 'code': it.get('code'), 'at': iso(), 'result': msg}
                write_json(common.DATA / 'telegram_last.json', self.last)
                log('telegram sent', it['event'], it.get('code'))
            else:
                it['next_try'] = time.time() + min(300, 5 * (2 ** min(it['attempts'], 6)))
                if it['attempts'] > 60:
                    p.rename(p.with_suffix('.failed'))
                else:
                    write_json(p, it, 0o600)
                if it['attempts'] in (1, 5, 20):
                    log('telegram failed', it['event'], msg)
