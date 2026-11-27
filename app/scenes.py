"""OBS scene editor: scene definitions stored in <data>/scenes.json and applied with obs-websocket
(GetSceneList / CreateScene / GetInputList / CreateInput / SetInputSettings / CreateSceneItem /
SetSceneItemTransform). Dry-run only logs the requests it would send.

A definition:
 {"name": "IMAGE with Audio", "sources": [
    {"name": "Image", "kind": "image", "settings": {"file": "{cover}"}, "transform": {"positionX": 0, "positionY": 0, "scaleX": 1, "scaleY": 1}},
    {"name": "Text (GDI+)", "kind": "text", "settings": {"text": "{scroll_text}", "font_size": 48, "color": "#FFFFFF"}},
    {"name": "Media Source", "kind": "media", "settings": {"local_file": "{video}", "restart_on_activate": true, "looping": false}},
    {"name": "Web", "kind": "browser", "settings": {"url": "https://...", "width": 1920, "height": 1080}} ]}
"""
import json, re, copy
import common
from common import atomic_write, read_json

KINDS = ('image', 'text', 'media', 'browser')
# obs input kinds per OBS machine (text: GDI+ on Windows, FreeType2 on macOS/Linux)
INPUT_KIND = {
    'windows': {'image': 'image_source', 'text': 'text_gdiplus_v3', 'media': 'ffmpeg_source', 'browser': 'browser_source'},
    'mac': {'image': 'image_source', 'text': 'text_ft2_source_v2', 'media': 'ffmpeg_source', 'browser': 'browser_source'},
    'linux': {'image': 'image_source', 'text': 'text_ft2_source_v2', 'media': 'ffmpeg_source', 'browser': 'browser_source'},
}
KEY_SETTINGS = {'image': ('file',), 'text': ('text', 'font_size', 'color', 'font_face'), 'media': ('local_file', 'restart_on_activate', 'looping', 'close_when_inactive'),
                'browser': ('url', 'width', 'height', 'css')}
TRANSFORM_KEYS = ('positionX', 'positionY', 'scaleX', 'scaleY', 'rotation', 'alignment')

DEFAULT_SCENES = {
    'IMAGE with Audio': {'name': 'IMAGE with Audio', 'note': 'RERUN cover scene (exists in OBS on the Mac)', 'sources': [
        {'name': 'Image', 'kind': 'image', 'settings': {'file': '{cover}'}}]},
    'VDO': {'name': 'VDO', 'note': 'RERUN video scene with scrolling text', 'sources': [
        {'name': 'Media Source', 'kind': 'media', 'settings': {'local_file': '{video}', 'restart_on_activate': True}},
        {'name': 'Text (GDI+)', 'kind': 'text', 'settings': {'text': '{scroll_text}'}}]},
}


def _p():
    return common.DATA / 'scenes.json'


def load_all():
    d = read_json(_p())
    if d is None:
        d = copy.deepcopy(DEFAULT_SCENES)
    return d


def save_all(d):
    atomic_write(_p(), json.dumps(d, ensure_ascii=False, indent=1))


def validate(sd):
    errs = []
    if not isinstance(sd, dict) or not (sd.get('name') or '').strip():
        return ['scene name required']
    names = []
    for i, s in enumerate(sd.get('sources') or []):
        if not (s.get('name') or '').strip():
            errs.append(f'source {i+1}: name required')
        if s.get('kind') not in KINDS:
            errs.append(f"source {s.get('name')}: kind must be one of {KINDS}")
        if s.get('name') in names:
            errs.append(f"source {s.get('name')}: duplicate name")
        names.append(s.get('name'))
        for k in (s.get('transform') or {}):
            if k not in TRANSFORM_KEYS:
                errs.append(f"source {s.get('name')}: unknown transform key {k}")
    return errs


def upsert(sd, old_name=None):
    errs = validate(sd)
    if errs:
        return {'ok': False, 'errors': errs}
    d = load_all()
    if old_name and old_name != sd['name']:
        d.pop(old_name, None)
    d[sd['name']] = sd
    save_all(d)
    return {'ok': True, 'scenes': list(d)}


def duplicate(name, new_name):
    d = load_all()
    if name not in d:
        raise KeyError('no scene ' + name)
    if new_name in d:
        raise ValueError('scene exists: ' + new_name)
    c = copy.deepcopy(d[name]); c['name'] = new_name
    d[new_name] = c; save_all(d)
    return {'ok': True, 'scenes': list(d)}


def delete(name):
    d = load_all(); d.pop(name, None); save_all(d)
    return {'ok': True, 'scenes': list(d)}


def _expand(v, vals):
    if isinstance(v, str) and vals:
        return re.sub(r'\{([a-z_]+)\}', lambda m: str(vals.get(m.group(1), m.group(0))), v)
    return v


def apply(obs, name_or_def, dry=True, log=print, obs_kind='mac', vals=None):
    """Create the scene and its inputs if missing, else update settings. Never deletes anything in OBS."""
    sd = name_or_def if isinstance(name_or_def, dict) else load_all().get(name_or_def)
    if not sd:
        return {'ok': False, 'error': f'scene definition {name_or_def!r} not found'}
    errs = validate(sd)
    if errs:
        return {'ok': False, 'errors': errs}
    kinds = INPUT_KIND.get(obs_kind if obs_kind in INPUT_KIND else 'mac')
    plan = []
    try:
        scenes = {s['sceneName'] for s in obs.call('GetSceneList').get('scenes', [])}
        inputs = {i['inputName']: i.get('inputKind') for i in obs.call('GetInputList').get('inputs', [])}
        items = {i['sourceName']: i['sceneItemId'] for i in obs.call('GetSceneItemList', {'sceneName': sd['name']}).get('sceneItems', [])} if sd['name'] in scenes else {}
    except Exception as e:
        if not dry:
            return {'ok': False, 'error': f'OBS not reachable: {type(e).__name__} {str(e)[:120]}'}
        scenes, inputs, items = set(), {}, {}
        plan.append(('note', 'OBS not reachable; plan assumes an empty OBS'))
    if sd['name'] not in scenes:
        plan.append(('CreateScene', {'sceneName': sd['name']}))
    for s in sd.get('sources') or []:
        settings = {k: _expand(v, vals) for k, v in (s.get('settings') or {}).items()}
        if s['name'] not in inputs:
            plan.append(('CreateInput', {'sceneName': sd['name'], 'inputName': s['name'], 'inputKind': kinds[s['kind']],
                                         'inputSettings': settings, 'sceneItemEnabled': True}))
        else:
            plan.append(('SetInputSettings', {'inputName': s['name'], 'inputSettings': settings, 'overlay': True}))
            if s['name'] not in items:
                plan.append(('CreateSceneItem', {'sceneName': sd['name'], 'sourceName': s['name'], 'sceneItemEnabled': True}))
        if s.get('transform'):
            plan.append(('SetSceneItemTransform', {'sceneName': sd['name'], 'sourceName': s['name'], 'sceneItemTransform': s['transform']}))
    done = []
    for req, data in plan:
        if req == 'note':
            done.append({'note': data}); continue
        short = {k: v for k, v in data.items() if k != 'inputSettings'}
        if dry:
            log(f'DRY-RUN: would {req} {json.dumps(short, ensure_ascii=False)}')
            done.append({'request': req, 'data': short, 'dry': True}); continue
        if req == 'SetSceneItemTransform':
            sid = items.get(data['sourceName'])
            if sid is None:
                lst = obs.call('GetSceneItemList', {'sceneName': data['sceneName']}).get('sceneItems', [])
                sid = next((i['sceneItemId'] for i in lst if i['sourceName'] == data['sourceName']), None)
            if sid is None:
                done.append({'request': req, 'error': 'scene item not found'}); continue
            obs.call(req, {'sceneName': data['sceneName'], 'sceneItemId': sid, 'sceneItemTransform': data['sceneItemTransform']})
        else:
            r = obs.call(req, data)
            if req in ('CreateInput', 'CreateSceneItem') and isinstance(r, dict) and r.get('sceneItemId'):
                items[data.get('inputName') or data.get('sourceName')] = r['sceneItemId']
        log(f'OBS {req} {json.dumps(short, ensure_ascii=False)}')
        done.append({'request': req, 'data': short})
    return {'ok': True, 'dry': dry, 'scene': sd['name'], 'obs_kind': obs_kind, 'requests': done}
