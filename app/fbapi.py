"""v3.9 Facebook Page live (Graph API live_videos). Token = a Page access token pasted by the user (write-only secret), or a user token
exchanged for the Page token. key_mode 'api': a NEW live video (new stream URL+key) is created each night (needs OBS built-in single stream
mode so the key can be pushed); key_mode 'persistent': the Page's persistent key is typed into the plugin by the user and the app only adopts
the running live video to set title/description and read the permalink."""
import json, mimetypes, os, time, urllib.parse
import common, secretstore
from common import log
from platutil import PlatformError, http, form, multipart, safe_msg, meta_get, meta_set, meta_del, cfg_direct, clip


def _c():
    return cfg_direct().get('facebook') or {}


def _base():
    return _c().get('graph_base', 'https://graph.facebook.com/v25.0').rstrip('/')


def _tok():
    t = secretstore.get('fb_page_token')
    if not t:
        raise PlatformError('not connected', 'ยังไม่ได้เชื่อม Facebook (ใส่ Page ID + โทเคนเพจ)', auth=True)
    return t


def graph(method, path, params=None, data=None, files=None, token=None):
    params = dict(params or {})
    url = _base() + path
    h, body = {}, None
    if method == 'GET':
        params['access_token'] = token or _tok()
        url += '?' + urllib.parse.urlencode(params)
    elif files:
        fields = {k: ('true' if v is True else str(v)) for k, v in {**params, **(data or {}), 'access_token': token or _tok()}.items() if v is not None}
        body, h['Content-Type'] = multipart(fields, files)
    else:
        body = form({**params, **(data or {}), 'access_token': token or _tok()}); h['Content-Type'] = 'application/x-www-form-urlencoded'
    st, r = http(method, url, h, body)
    if st >= 400:
        code = (r.get('error') or {}).get('code') if isinstance(r, dict) else None
        th = 'Facebook ปฏิเสธคำสั่ง: ' + (safe_msg(r) or str(st))
        auth = code in (190, 102) or st == 401
        if auth:
            meta_set('facebook', reconnect_needed=True)
            th = 'โทเคนเพจ Facebook หมดอายุ/ถูกเพิกถอน — ใส่โทเคนใหม่'
        elif code in (200, 10, 283):
            th = 'Facebook: ไม่มีสิทธิ์ที่ต้องใช้ (pages_manage_posts / pages_read_engagement) หรือแอปยังไม่ผ่านการรีวิว/ไม่ได้เป็น Admin ของแอป'
        raise PlatformError(f'facebook {st} {code}', th, code=st, auth=auth)
    return r


def connect(page_id, token, app_id='', app_secret=''):
    page_id = (page_id or '').strip()
    if not page_id.isdigit() or not token:
        raise PlatformError('missing', 'ต้องกรอก Page ID (ตัวเลข) และโทเคน')
    tok = token.strip()
    try:   # a user token returns the Page token here; a Page token returns itself or nothing
        r = graph('GET', '/' + page_id, {'fields': 'name,access_token'}, token=tok)
    except PlatformError as e:
        raise
    page_tok = r.get('access_token') or tok
    secretstore.put('fb_page_token', page_tok)
    if app_id and app_secret:
        secretstore.put('fb_app_id', app_id.strip()); secretstore.put('fb_app_secret', app_secret.strip())
    meta_set('facebook', page_id=page_id, page_name=r.get('name'), connected_at=int(time.time()), reconnect_needed=False)
    log('facebook: connected page', page_id)
    return {'page_id': page_id, 'page_name': r.get('name')}


def disconnect():
    for n in ('fb_page_token', 'fb_app_id', 'fb_app_secret'):
        secretstore.delete(n)
    meta_del('facebook')


def connected():
    return bool(secretstore.get('fb_page_token')) and bool(meta_get('facebook').get('page_id'))


def page_id():
    return meta_get('facebook').get('page_id') or ''


def split_url(u):
    """secure_stream_url -> (server, key). The key is everything after the last '/'. Callers must not log either."""
    i = u.rfind('/')
    return u[:i + 1], u[i + 1:]


def create_live(title, description, done=None, status='UNPUBLISHED'):
    """New live video on the Page. `done` keeps progress (live_id) so a retry does not create a second one.
    Returns (done, creds) where creds = {'server','key'} (in memory only)."""
    done = done if done is not None else {}
    creds = None
    if not done.get('live_id'):
        r = graph('POST', f'/{page_id()}/live_videos', data={'title': clip(title, 254), 'description': description, 'status': status})
        done['live_id'] = r['id']; done['created_by_app'] = True
        srv, key = split_url(r.get('secure_stream_url') or r.get('stream_url') or '')
        creds = {'server': srv, 'key': key}
        log('facebook: live video created', r['id'])
    info = live_info(done['live_id'])
    done['permalink'] = info.get('permalink'); done['video_id'] = info.get('video_id')
    return done, creds


def stream_creds(live_id):
    r = graph('GET', '/' + live_id, {'fields': 'secure_stream_url,stream_url'})
    srv, key = split_url(r.get('secure_stream_url') or r.get('stream_url') or '')
    return {'server': srv, 'key': key}


def live_info(live_id):
    r = graph('GET', '/' + live_id, {'fields': 'id,status,permalink_url,title,video'})
    pl = r.get('permalink_url') or ''
    if pl.startswith('/'):
        pl = 'https://www.facebook.com' + pl
    return {'status': r.get('status'), 'permalink': pl, 'video_id': (r.get('video') or {}).get('id'), 'title': r.get('title')}


def adopt_live(title, description, done=None):
    """Persistent-key mode: find the Page's currently running live video, set title/description, read the permalink."""
    done = done if done is not None else {}
    if not done.get('live_id'):
        r = graph('GET', f'/{page_id()}/live_videos', {'fields': 'id,status,title,permalink_url', 'limit': 10})
        live = [x for x in r.get('data') or [] if x.get('status') in ('LIVE', 'LIVE_NOW')]
        if not live:
            return None
        done['live_id'] = live[0]['id']
    graph('POST', '/' + done['live_id'], data={'title': clip(title, 254), 'description': description})
    info = live_info(done['live_id'])
    done['permalink'] = info.get('permalink'); done['video_id'] = info.get('video_id')
    return done


def go_live(live_id):
    st = live_info(live_id).get('status')
    if st in ('UNPUBLISHED', 'SCHEDULED_UNPUBLISHED'):
        graph('POST', '/' + live_id, data={'status': 'LIVE_NOW'})
        return 'LIVE_NOW'
    return st


def set_thumbnail(video_id, path):
    """Best effort (Meta: thumbnails only on videos associated with a Page; <=10 MB). Returns 'ok' or raises PlatformError."""
    if not video_id:
        raise PlatformError('no video id', 'ยังไม่มี video id ของไลฟ์')
    if not os.path.isfile(path):
        raise PlatformError('no file', 'ไม่พบไฟล์ปก')
    data = open(path, 'rb').read()
    if len(data) > 10 * 1024 * 1024:
        raise PlatformError('too big', 'ไฟล์ปกใหญ่กว่า 10 MB')
    ct = mimetypes.guess_type(path)[0] or 'image/jpeg'
    graph('POST', f'/{video_id}/thumbnails', data={'is_preferred': True}, files={'source': (os.path.basename(path), data, ct)})
    return 'ok'


def end_live(live_id):
    graph('POST', '/' + live_id, data={'end_live_video': True})
    return 'ended'


def public_status():
    m = meta_get('facebook')
    return {'connected': connected(), 'page_id': m.get('page_id'), 'page_name': m.get('page_name'), 'reconnect_needed': bool(m.get('reconnect_needed')),
            'key_mode': _c().get('key_mode', 'api')}
