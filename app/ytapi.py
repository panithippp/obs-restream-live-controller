"""v3.9 YouTube Data API v3 (OAuth, own Google Cloud project): live stream key (reusable), broadcast with title/description/thumbnail,
watch link, go live / complete. The app never prints or returns tokens/keys: secrets live in secretstore (write-only)."""
import base64, datetime, json, mimetypes, os, secrets, threading, time, urllib.parse
import common, secretstore
from common import log
from platutil import PlatformError, http, form, safe_msg, meta_get, meta_set, meta_del, cfg_direct, clip

SCOPE = 'https://www.googleapis.com/auth/youtube'
STATE_TTL = 600
_lock = threading.Lock()
_pending = {}
_acc = {'tok': '', 'exp': 0}


def _c():
    return cfg_direct().get('youtube') or {}


def default_redirect(host=None):
    port = (common.load_config().get('api') or {}).get('port', 8765)
    return f"http://{host or ('127.0.0.1:%s' % port)}/oauth/youtube/callback"


def set_client(client_id, client_secret):
    if not client_id or not client_secret:
        raise PlatformError('missing', 'ต้องกรอก Client ID และ Client Secret ของโปรเจกต์ Google')
    secretstore.put('yt_client_id', client_id.strip()); secretstore.put('yt_client_secret', client_secret.strip())
    _acc.update(tok='', exp=0)
    meta_set('youtube', client_saved_at=int(time.time()))


def connect_url(redirect_uri=None):
    cid = secretstore.get('yt_client_id')
    if not cid or not secretstore.get('yt_client_secret'):
        raise PlatformError('credentials missing', 'ยังไม่ได้ใส่ Client ID / Client Secret ของ Google')
    ru = (redirect_uri or default_redirect()).strip()
    if not ru.startswith(('http://', 'https://')):
        raise PlatformError('bad redirect', 'Redirect URI ไม่ถูกต้อง')
    with _lock:
        now = time.time()
        for s in [s for s, v in _pending.items() if now - v['at'] > STATE_TTL]:
            _pending.pop(s, None)
        st = secrets.token_urlsafe(24)
        _pending[st] = {'redirect_uri': ru, 'at': now}
    q = urllib.parse.urlencode({'client_id': cid, 'redirect_uri': ru, 'response_type': 'code', 'scope': SCOPE, 'access_type': 'offline',
                                'prompt': 'consent', 'state': st})
    return {'url': _c().get('auth_url', 'https://accounts.google.com/o/oauth2/v2/auth') + '?' + q, 'redirect_uri': ru, 'expires_in_s': STATE_TTL}


def _token_post(data):
    st, r = http('POST', _c().get('token_url', 'https://oauth2.googleapis.com/token'), {'Content-Type': 'application/x-www-form-urlencoded'}, form(data))
    return st, r


def handle_callback(params):
    """Browser redirect from Google. (ok, message_th). Never echoes the code/tokens."""
    with _lock:
        p = _pending.pop(params.get('state') or '', None)
    if not p or time.time() - p['at'] > STATE_TTL:
        return False, 'ลิงก์เชื่อมต่อหมดอายุหรือไม่ถูกต้อง (state) — กลับไปกด “เชื่อม YouTube” ใหม่'
    if params.get('error') or not params.get('code'):
        return False, 'ไม่ได้รับอนุญาตจาก Google (ผู้ใช้ปฏิเสธหรือเกิดข้อผิดพลาด)'
    try:
        st, r = _token_post({'grant_type': 'authorization_code', 'code': params['code'], 'redirect_uri': p['redirect_uri'],
                             'client_id': secretstore.get('yt_client_id'), 'client_secret': secretstore.get('yt_client_secret')})
    except PlatformError as e:
        return False, e.th
    if st >= 400 or not isinstance(r, dict) or not r.get('access_token'):
        return False, 'Google ปฏิเสธการแลกโทเคน: ' + safe_msg(r) + ' — ตรวจ Client ID/Secret และ Redirect URI'
    if not r.get('refresh_token'):
        return False, 'Google ไม่ได้ส่ง refresh token — ไปที่ myaccount.google.com/permissions ลบสิทธิ์ของแอปนี้แล้วเชื่อมใหม่'
    secretstore.put('yt_refresh', r['refresh_token'])
    _acc.update(tok=r['access_token'], exp=time.time() + int(r.get('expires_in') or 3000) - 60)
    meta_set('youtube', connected_at=int(time.time()), reconnect_needed=False)
    try:
        ch = channel_info()
        meta_set('youtube', channel_title=ch.get('title'), channel_id=ch.get('id'))
    except PlatformError as e:
        log('youtube: channel read failed after connect:', e)
    log('youtube: connected')
    return True, 'เชื่อมต่อ YouTube สำเร็จ'


def disconnect():
    for n in ('yt_refresh',):
        secretstore.delete(n)
    _acc.update(tok='', exp=0)
    meta_set('youtube', connected_at=None, channel_title=None, channel_id=None, stream_id=None)


def forget_client():
    disconnect()
    secretstore.delete('yt_client_id'); secretstore.delete('yt_client_secret')
    meta_del('youtube')


def connected():
    return bool(secretstore.get('yt_refresh'))


def _access():
    if _acc['tok'] and time.time() < _acc['exp']:
        return _acc['tok']
    rt = secretstore.get('yt_refresh')
    if not rt:
        raise PlatformError('not connected', 'ยังไม่ได้เชื่อม YouTube', auth=True)
    st, r = _token_post({'grant_type': 'refresh_token', 'refresh_token': rt, 'client_id': secretstore.get('yt_client_id'),
                         'client_secret': secretstore.get('yt_client_secret')})
    if st >= 400 or not isinstance(r, dict) or not r.get('access_token'):
        bad = isinstance(r, dict) and r.get('error') in ('invalid_grant', 'invalid_client', 'unauthorized_client')
        if bad:
            meta_set('youtube', reconnect_needed=True)
        raise PlatformError('token refresh failed', 'โทเคน YouTube ใช้ไม่ได้ (' + safe_msg(r, 60) + ') — กด “เชื่อม YouTube” ใหม่. '
                            'ถ้าโปรเจกต์ Google อยู่โหมด Testing โทเคนจะหมดอายุทุก 7 วัน — ให้กด Publish app', auth=bad)
    _acc.update(tok=r['access_token'], exp=time.time() + int(r.get('expires_in') or 3000) - 60)
    return _acc['tok']


def api(method, path, params=None, body=None, raw=None, ctype=None):
    base = _c().get('api_base', 'https://www.googleapis.com').rstrip('/')
    url = base + path + (('?' + urllib.parse.urlencode(params)) if params else '')
    h = {'Authorization': 'Bearer ' + _access()}
    data = None
    if raw is not None:
        data, h['Content-Type'] = raw, ctype or 'application/octet-stream'
    elif body is not None:
        data, h['Content-Type'] = json.dumps(body).encode(), 'application/json'
    st, r = http(method, url, h, data)
    if st == 401:
        _acc.update(tok='', exp=0)
        h['Authorization'] = 'Bearer ' + _access()
        st, r = http(method, url, h, data)
    if st >= 400:
        reason = ''
        try:
            reason = r['error']['errors'][0]['reason']
        except Exception:
            pass
        th = 'YouTube ปฏิเสธคำสั่ง: ' + (safe_msg(r) or str(st))
        if reason in ('liveStreamingNotEnabled', 'insufficientLivePermissions'):
            th = 'ช่อง YouTube ยังไม่ได้เปิดใช้งานการไลฟ์ (ไปเปิดที่ YouTube Studio — ครั้งแรกอาจรอ ~24 ชม.)'
        elif reason in ('quotaExceeded', 'dailyLimitExceeded'):
            th = 'โควตา YouTube Data API วันนี้หมด (รีเซ็ตเที่ยงคืนเวลาแปซิฟิก)'
        elif st == 403:
            th = 'YouTube ไม่อนุญาต (' + (reason or '403') + ') — ตรวจสิทธิ์/การเปิดไลฟ์ของช่อง'
        raise PlatformError(f'youtube {st} {reason}', th, code=st, auth=(st == 401))
    return r


def channel_info():
    r = api('GET', '/youtube/v3/channels', {'part': 'snippet', 'mine': 'true'})
    it = (r.get('items') or [{}])[0]
    return {'id': it.get('id'), 'title': (it.get('snippet') or {}).get('title')}


def _iso_utc(ts):
    return datetime.datetime.utcfromtimestamp(ts).strftime('%Y-%m-%dT%H:%M:%S.000Z')


# ------------------------------------------------------------------ reusable stream (fixed key)
def ensure_stream(create=True):
    """The one reusable liveStream (fixed key). Returns {'id','server','key'} - the key is for the caller only (never log/return it)."""
    m = meta_get('youtube')
    sid = m.get('stream_id')
    if sid:
        r = api('GET', '/youtube/v3/liveStreams', {'part': 'id,cdn,status', 'id': sid})
        if r.get('items'):
            return _stream_view(r['items'][0])
    if not create:
        return None
    c = _c()
    r = api('POST', '/youtube/v3/liveStreams', {'part': 'snippet,cdn,contentDetails'},
            {'snippet': {'title': 'RERUN (reusable key)'}, 'cdn': {'ingestionType': 'rtmp', 'resolution': c.get('resolution', '1080p'), 'frameRate': c.get('frame_rate', '30fps')},
             'contentDetails': {'isReusable': True}})
    meta_set('youtube', stream_id=r.get('id'))
    log('youtube: created reusable liveStream', r.get('id'))
    return _stream_view(r)


def _stream_view(s):
    ing = (s.get('cdn') or {}).get('ingestionInfo') or {}
    return {'id': s.get('id'), 'server': ing.get('rtmpsIngestionAddress') or ing.get('ingestionAddress'), 'key': ing.get('streamName'),
            'status': (s.get('status') or {}).get('streamStatus'), 'health': ((s.get('status') or {}).get('healthStatus') or {}).get('status')}


# ------------------------------------------------------------------ one night
def prepare(title, description, start_ts, cover_path='', done=None):
    """Creates the broadcast for tonight, binds it to the reusable stream, sets the thumbnail. `done` = progress dict kept by the caller so a
    retry never creates a second broadcast. Returns it (broadcast_id, watch, thumb, ...)."""
    done = done if done is not None else {}
    c = _c()
    s = ensure_stream()
    done['stream_id'] = s['id']
    if not done.get('broadcast_id'):
        priv = c.get('privacy', 'public')
        r = api('POST', '/youtube/v3/liveBroadcasts', {'part': 'snippet,status,contentDetails'},
                {'snippet': {'title': clip(title, 100), 'description': clip(description, 5000), 'scheduledStartTime': _iso_utc(max(start_ts, time.time() + 30))},
                 'status': {'privacyStatus': priv, 'selfDeclaredMadeForKids': bool(c.get('made_for_kids'))},
                 'contentDetails': {'enableAutoStart': bool(c.get('auto_start', True)), 'enableAutoStop': bool(c.get('auto_stop', True)),
                                    'latencyPreference': c.get('latency', 'normal'), 'enableDvr': True}})
        done['broadcast_id'] = r['id']
        done['watch'] = 'https://www.youtube.com/watch?v=' + r['id']
        log('youtube: broadcast created', r['id'])
    if not done.get('bound'):
        api('POST', '/youtube/v3/liveBroadcasts/bind', {'id': done['broadcast_id'], 'part': 'id,contentDetails', 'streamId': s['id']})
        done['bound'] = True
    if cover_path and not done.get('thumb'):
        try:
            done['thumb'] = set_thumbnail(done['broadcast_id'], cover_path)
        except PlatformError as e:
            done['thumb'] = 'error: ' + e.th[:100]
    elif not cover_path:
        done['thumb'] = done.get('thumb') or 'no cover file'
    return done


def set_thumbnail(video_id, path):
    if not os.path.isfile(path):
        raise PlatformError('no file', 'ไม่พบไฟล์ปก ' + os.path.basename(path))
    ct = mimetypes.guess_type(path)[0] or 'image/jpeg'
    if ct not in ('image/jpeg', 'image/png'):
        raise PlatformError('bad type', 'ปก YouTube ต้องเป็น JPG/PNG')
    data = open(path, 'rb').read()
    if len(data) > 2 * 1024 * 1024:
        raise PlatformError('too big', 'ไฟล์ปกใหญ่กว่า 2 MB (YouTube จำกัดตามเอกสาร) — ย่อไฟล์ก่อน')
    api('POST', '/upload/youtube/v3/thumbnails/set', {'videoId': video_id, 'uploadType': 'media'}, raw=data, ctype=ct)
    return 'ok'


def state(broadcast_id):
    r = api('GET', '/youtube/v3/liveBroadcasts', {'part': 'id,status,contentDetails', 'id': broadcast_id})
    it = (r.get('items') or [None])[0]
    if not it:
        return {'exists': False}
    out = {'exists': True, 'life': (it.get('status') or {}).get('lifeCycleStatus'), 'stream_id': (it.get('contentDetails') or {}).get('boundStreamId')}
    if out['stream_id']:
        sr = api('GET', '/youtube/v3/liveStreams', {'part': 'id,status', 'id': out['stream_id']})
        sit = (sr.get('items') or [{}])[0]
        out['stream'] = (sit.get('status') or {}).get('streamStatus')
        out['health'] = ((sit.get('status') or {}).get('healthStatus') or {}).get('status')
    return out


def go_live(broadcast_id):
    """Best effort: if YouTube did not auto-start, transition to live once the stream is active. Returns the lifeCycleStatus."""
    st = state(broadcast_id)
    if st.get('life') in ('live', 'liveStarting'):
        return st['life']
    if st.get('stream') == 'active' and st.get('life') in ('ready', 'testing'):
        api('POST', '/youtube/v3/liveBroadcasts/transition', {'broadcastStatus': 'live', 'id': broadcast_id, 'part': 'id,status'})
        return 'live'
    return st.get('life') or 'unknown'


def finish(broadcast_id):
    st = state(broadcast_id)
    if st.get('life') in ('live', 'liveStarting', 'testing'):
        api('POST', '/youtube/v3/liveBroadcasts/transition', {'broadcastStatus': 'complete', 'id': broadcast_id, 'part': 'id,status'})
        return 'complete'
    return st.get('life') or 'unknown'


def public_status():
    m = meta_get('youtube')
    return {'client_saved': bool(secretstore.get('yt_client_id') and secretstore.get('yt_client_secret')), 'connected': connected(),
            'channel': m.get('channel_title'), 'reconnect_needed': bool(m.get('reconnect_needed')), 'redirect_uri': default_redirect(),
            'stream_ready': bool(m.get('stream_id')), 'connected_at': m.get('connected_at')}
