"""v3.8 - can OBS itself open the video / cover file?  (matters when OBS runs on another machine than this app)

Checks use a throw-away test input in a throw-away scene that is never the program scene and whose scene item is disabled, so
nothing the audience sees or hears can change:
    CreateScene RERUN_PROBE -> CreateInput (ffmpeg_source / image_source, item disabled, close_when_inactive=false)
    -> read GetMediaInputStatus (duration) / GetSourceScreenshot -> RemoveInput -> RemoveScene
It is refused while OBS is streaming (allow_live=False) and never touches the real media/text/image sources or the live scene.

Result: {'status': 'ok'|'fail'|'unknown'|'skipped', 'th': Thai sentence, 'duration_ms'?, 'obs_path', ...}"""
import time, base64
import common

PROBE_SCENE = 'RERUN_PROBE'
PROBE_VIDEO = 'RERUN_probe_media'
PROBE_IMAGE = 'RERUN_probe_image'
PROBE_CTRL = 'RERUN_probe_ctrl'


def _hms(ms):
    s = int(ms // 1000)
    return f'{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}'


def _cleanup(obs, created_scene):
    for n in (PROBE_VIDEO, PROBE_IMAGE, PROBE_CTRL):
        try:
            obs.call('RemoveInput', {'inputName': n})
        except Exception:
            pass
    if created_scene:
        try:
            obs.call('RemoveScene', {'sceneName': PROBE_SCENE})
        except Exception:
            pass


def _prepare(obs):
    """-> created_scene(bool). Removes leftovers of an earlier crashed probe first."""
    scenes = [s.get('sceneName') for s in obs.call('GetSceneList').get('scenes', [])]
    _cleanup(obs, PROBE_SCENE in scenes)
    if PROBE_SCENE in scenes:
        scenes.remove(PROBE_SCENE)
    obs.call('CreateScene', {'sceneName': PROBE_SCENE})
    return True


def _streaming(obs):
    try:
        return bool(obs.stream_status().get('outputActive'))
    except Exception:
        return False


def probe_video(obs, obs_path, wait_s=8.0, allow_live=False):
    if not obs_path:
        return {'status': 'skipped', 'th': 'ยังไม่มีไฟล์วิดีโอให้ตรวจ', 'obs_path': obs_path}
    if not allow_live and _streaming(obs):
        return {'status': 'skipped', 'th': 'กำลังไลฟ์อยู่ — ไม่ตรวจไฟล์ผ่าน OBS', 'obs_path': obs_path}
    created = False
    try:
        created = _prepare(obs)
        obs.call('CreateInput', {'sceneName': PROBE_SCENE, 'inputName': PROBE_VIDEO, 'inputKind': 'ffmpeg_source', 'sceneItemEnabled': False,
                                 'inputSettings': {'local_file': obs_path, 'is_local_file': True, 'close_when_inactive': False,
                                                   'restart_on_activate': False, 'looping': False}})
        try:
            obs.call('SetInputMute', {'inputName': PROBE_VIDEO, 'inputMuted': True})
        except Exception:
            pass
        t0 = time.time(); st = {}
        while time.time() - t0 < wait_s:
            st = obs.call('GetMediaInputStatus', {'inputName': PROBE_VIDEO})
            if (st.get('mediaDuration') or 0) > 0:
                return {'status': 'ok', 'duration_ms': st['mediaDuration'], 'obs_path': obs_path, 'th': f'OBS เปิดไฟล์วิดีโอได้ (ความยาว {_hms(st["mediaDuration"])})'}
            time.sleep(0.5)
        return {'status': 'fail', 'state': st.get('mediaState'), 'obs_path': obs_path,
                'th': f'OBS เปิดไฟล์วิดีโอไม่ได้ / อ่านความยาวไม่ได้ — พาธที่ OBS เห็น: {obs_path} (ตั้ง “พาธฝั่ง OBS” ของที่เก็บวิดีโอ หรือคัดลอกไฟล์ไปโฟลเดอร์ฝั่ง OBS)'}
    except Exception as e:
        return {'status': 'unknown', 'obs_path': obs_path, 'error': f'{type(e).__name__}: {str(e)[:100]}', 'th': 'ตรวจไฟล์วิดีโอผ่าน OBS ไม่สำเร็จ (ตรวจเองก่อนไลฟ์)'}
    finally:
        _cleanup(obs, created)


def probe_image(obs, obs_path, allow_live=False):
    if not obs_path:
        return {'status': 'skipped', 'th': 'ยังไม่มีไฟล์ปกให้ตรวจ', 'obs_path': obs_path}
    if not allow_live and _streaming(obs):
        return {'status': 'skipped', 'th': 'กำลังไลฟ์อยู่ — ไม่ตรวจไฟล์ผ่าน OBS', 'obs_path': obs_path}
    created = False
    try:
        created = _prepare(obs)
        for name, f in ((PROBE_IMAGE, obs_path), (PROBE_CTRL, '')):
            obs.call('CreateInput', {'sceneName': PROBE_SCENE, 'inputName': name, 'inputKind': 'image_source', 'sceneItemEnabled': False,
                                     'inputSettings': {'file': f}})
        time.sleep(1.0)
        shots = []
        for name in (PROBE_IMAGE, PROBE_CTRL):
            r = obs.call('GetSourceScreenshot', {'sourceName': name, 'imageFormat': 'png', 'imageWidth': 48, 'imageHeight': 27})
            shots.append(base64.b64decode((r.get('imageData') or '').split(',', 1)[-1] or b''))
        if shots[0] and shots[0] != shots[1]:
            return {'status': 'ok', 'obs_path': obs_path, 'th': 'OBS เปิดไฟล์ปกได้'}
        return {'status': 'fail', 'obs_path': obs_path,
                'th': f'OBS เปิดไฟล์ปกไม่ได้ (ภาพว่างเหมือนไม่มีไฟล์) — พาธที่ OBS เห็น: {obs_path}'}
    except Exception as e:
        return {'status': 'unknown', 'obs_path': obs_path, 'error': f'{type(e).__name__}: {str(e)[:100]}', 'th': 'ตรวจไฟล์ปกผ่าน OBS ไม่สำเร็จ (ตรวจเองก่อนไลฟ์)'}
    finally:
        _cleanup(obs, created)


def check_resolved(obs, r, allow_live=False, video=True, cover=True, wait_s=8.0):
    """r = catalog.resolve_night() result. Always returns mapping info; probes only what exists."""
    out = {'at': common.iso(), 'obs_target': r.get('obs_target'),
           'video': {'app_path': r.get('video_resolved'), 'obs_path': r.get('video_obs'), 'mapping': r.get('video_obs_map')},
           'cover': {'app_path': r.get('cover_resolved'), 'obs_path': r.get('cover_obs'), 'mapping': r.get('cover_obs_map')}}
    if video and r.get('video_resolved'):
        out['video'].update(probe_video(obs, r.get('video_obs') or r['video_resolved'], wait_s=wait_s, allow_live=allow_live))
    if cover and r.get('cover_resolved'):
        out['cover'].update(probe_image(obs, r.get('cover_obs') or r['cover_resolved'], allow_live=allow_live))
    bad = [k for k in ('video', 'cover') if out[k].get('status') == 'fail']
    out['ok'] = not bad
    out['failed'] = bad
    out['th'] = ('ตรวจจากฝั่ง OBS: ผ่าน' if not bad else 'ตรวจจากฝั่ง OBS: ไม่ผ่าน — ' + '; '.join(out[k]['th'] for k in bad))
    return out
