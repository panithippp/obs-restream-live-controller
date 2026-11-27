"""Simulated OBS + Restream for end-to-end tests of the REAL (non-dry) code path.
World state persists in <data>/sim_world.json so a killed/restarted engine sees the same world.
Every write call is appended to <data>/sim_calls.jsonl (used to prove no repeats)."""
import json, time
import common
from common import read_json, write_json
from restream import AuthStale

MEDIA_S = 40.0


def W():
    return read_json(common.DATA / 'sim_world.json', None) or {
        'stream': False, 'stream_at': None, 'scene': 'IMAGE with Audio', 'media_at': None,
        'inputs': {}, 'channels': {}, 'auth_ok': True}


def S(w):
    write_json(common.DATA / 'sim_world.json', w)


def call_log(name, **kw):
    with open(common.DATA / 'sim_calls.jsonl', 'a') as f:
        f.write(json.dumps({'t': time.time(), 'call': name, **kw}) + '\n')


def _obs_reach(w, p):
    import os
    if not p:
        return False
    view = w.get('obs_view')
    if view is None:
        return os.path.isfile(p)
    pp = p.replace('\\', '/')
    for pre, real in view.items():
        pre = pre.replace('\\', '/').rstrip('/')
        if pp == pre or pp.startswith(pre + '/'):
            return os.path.isfile(real.rstrip('/') + pp[len(pre):])
    return False


class FakeOBS:
    def __init__(self, cfg):
        self.cfg = cfg

    def stream_status(self):
        w = W(); return {'outputActive': w['stream'], 'outputSkippedFrames': 0, 'outputTotalFrames': 1, 'outputReconnecting': False}

    def media_status(self, source=None):
        w = W()
        if not w['media_at'] or w['scene'] != self.cfg['scene_vdo']:
            return {'mediaState': 'OBS_MEDIA_STATE_STOPPED', 'mediaCursor': 0, 'mediaDuration': int(MEDIA_S * 1000)}
        cur = (time.time() - w['media_at']) * 1000
        if cur >= MEDIA_S * 1000:
            return {'mediaState': 'OBS_MEDIA_STATE_ENDED', 'mediaCursor': int(MEDIA_S * 1000), 'mediaDuration': int(MEDIA_S * 1000)}
        return {'mediaState': 'OBS_MEDIA_STATE_PLAYING', 'mediaCursor': int(cur), 'mediaDuration': int(MEDIA_S * 1000)}

    def current_scene(self):
        return W()['scene']

    def input_settings(self, name):
        return W()['inputs'].get(name, {})

    def stream_server(self):
        return 'rtmp://singapore.restream.io/live'

    def snapshot(self):
        return {'reachable': True, 'stream': self.stream_status(), 'scene': self.current_scene(), 'media': self.media_status(), 'sim': True}

    def set_scene(self, name):
        w = W(); w['scene'] = name
        if name == self.cfg['scene_vdo'] and not w['media_at']:
            w['media_at'] = time.time()
        S(w); call_log('SetCurrentProgramScene', scene=name)

    def start_stream(self):
        w = W(); w['stream'] = True; w['stream_at'] = time.time()
        pl = w.get('plugin') or {}
        if pl.get('kind') == 'multi_rtmp':
            for v in (pl.get('targets') or {}).values():
                if v.get('sync', True):
                    v['active'] = True; v['since'] = time.time()
        S(w); call_log('StartStream')

    def stop_stream(self):
        w = W(); w['stream'] = False
        pl = w.get('plugin') or {}
        if pl.get('kind') == 'multi_rtmp':
            for v in (pl.get('targets') or {}).values():
                if v.get('sync', True):
                    v['active'] = False
        S(w); call_log('StopStream')

    def set_input(self, name, s):
        w = W(); w['inputs'].setdefault(name, {}).update(s); S(w); call_log('SetInputSettings', input=name)
        return True

    def media_restart(self):
        call_log('MediaRestart')

    def call(self, t, d=None):
        """Generic obs-websocket request simulator (scene editor, record)."""
        d = d or {}
        w = W(); w.setdefault('scenes', ['IMAGE with Audio', 'VDO']); w.setdefault('items', {})
        out = {}
        if t == 'GetSceneList':
            out = {'scenes': [{'sceneName': n} for n in w['scenes']], 'currentProgramSceneName': w['scene']}
        elif t == 'GetInputList':
            out = {'inputs': [{'inputName': n, 'inputKind': v.get('_kind', 'unknown')} for n, v in w['inputs'].items()]}
        elif t == 'CreateScene':
            if d['sceneName'] in w['scenes']:
                raise RuntimeError('scene exists')
            w['scenes'].append(d['sceneName'])
        elif t == 'CreateInput':
            if d['inputName'] in w['inputs']:
                raise RuntimeError('input exists')
            w['inputs'][d['inputName']] = dict(d.get('inputSettings') or {}, _kind=d['inputKind'])
            w['items'].setdefault(d['sceneName'], []).append(d['inputName'])
            out = {'sceneItemId': len(w['items'][d['sceneName']])}
        elif t == 'GetSceneItemList':
            out = {'sceneItems': [{'sourceName': n, 'sceneItemId': i + 1} for i, n in enumerate(w['items'].get(d['sceneName'], []))]}
        elif t == 'CreateSceneItem':
            w['items'].setdefault(d['sceneName'], []).append(d['sourceName'])
            out = {'sceneItemId': len(w['items'][d['sceneName']])}
        elif t == 'SetInputSettings':
            w['inputs'].setdefault(d['inputName'], {}).update(d.get('inputSettings') or {})
        elif t in ('SetSceneItemTransform', 'SetSceneItemEnabled', 'StartRecord', 'StopRecord', 'SetInputMute'):
            pass
        elif t == 'RemoveInput':
            if d['inputName'] not in w['inputs']:
                raise RuntimeError('no such input')
            w['inputs'].pop(d['inputName'])
            for v in w['items'].values():
                if d['inputName'] in v:
                    v.remove(d['inputName'])
        elif t == 'RemoveScene':
            if d['sceneName'] not in w['scenes']:
                raise RuntimeError('no such scene')
            w['scenes'].remove(d['sceneName']); w['items'].pop(d['sceneName'], None)
        elif t == 'GetMediaInputStatus':   # v3.8 probe: OBS-side visibility of a path (w['obs_view'] = {obs prefix: real local prefix}; None -> this machine)
            f = w['inputs'].get(d['inputName'], {}).get('local_file')
            out = {'mediaState': 'OBS_MEDIA_STATE_PAUSED' if _obs_reach(w, f) else 'OBS_MEDIA_STATE_NONE',
                   'mediaDuration': int(MEDIA_S * 1000) if _obs_reach(w, f) else 0, 'mediaCursor': 0}
        elif t == 'GetSourceScreenshot':
            f = w['inputs'].get(d['sourceName'], {}).get('file')
            out = {'imageData': 'data:image/png;base64,' + ('SU1BR0U=' if f and _obs_reach(w, f) else 'QkxBTks=')}
        elif t == 'GetVersion':
            out = {'obsVersion': 'sim', 'availableRequests': []}
        elif t == 'GetStreamStatus':   # v3.9: full status (bitrate source)
            act = bool(w['stream']); dur = (time.time() - (w.get('stream_at') or time.time())) if act else 0
            out = {'outputActive': act, 'outputReconnecting': bool(w.get('reconnecting')), 'outputDuration': int(dur * 1000), 'outputCongestion': 0.0,
                   'outputBytes': int(dur * 100000) if act else 0, 'outputSkippedFrames': int(w.get('skipped', 0)), 'outputTotalFrames': int(dur * 30) + (1 if act else 0)}
        elif t == 'GetStreamServiceSettings':
            sv = w.get('service') or {}
            out = {'streamServiceType': sv.get('type', 'rtmp_custom'), 'streamServiceSettings': {'server': sv.get('server', 'rtmp://sim.example/live'), 'key': sv.get('key', '')}}
        elif t == 'SetStreamServiceSettings':
            if w['stream']:
                raise RuntimeError('cannot change the service while streaming')
            ss_ = d.get('streamServiceSettings') or {}
            w['service'] = {'type': d.get('streamServiceType'), 'server': ss_.get('server'), 'key': ss_.get('key')}
        elif t == 'GetProfileList':
            out = {'currentProfileName': 'Untitled', 'profiles': ['Untitled']}
        elif t == 'GetOutputList':
            out = {'outputs': []}
        elif t == 'GetOutputStatus':
            pl = w.get('plugin') or {}; tg = (pl.get('targets') or {}).get(d.get('outputName'))
            if not (pl.get('expose_outputs') and tg is not None):
                raise RuntimeError('No output was found with that name')
            dur = (time.time() - tg.get('since', time.time())) if tg.get('active') else 0
            out = {'outputActive': bool(tg.get('active')), 'outputReconnecting': False, 'outputDuration': int(dur * 1000), 'outputCongestion': 0.0,
                   'outputBytes': int(dur * 80000), 'outputSkippedFrames': int(tg.get('skipped', 0)), 'outputTotalFrames': int(dur * 30) + 1}
        elif t == 'CallVendorRequest':
            out = self._vendor(w, d)
        else:
            raise RuntimeError('sim: unsupported request ' + t)
        S(w)
        if not (t in ('GetStreamStatus', 'GetOutputStatus', 'GetOutputList', 'GetProfileList', 'GetStreamServiceSettings')
                or (t == 'CallVendorRequest' and d.get('requestType') in ('get_outputs', 'version'))):
            call_log(t, **{k: v for k, v in d.items() if k in ('sceneName', 'inputName', 'inputKind', 'sourceName')})
        return out

    def _vendor(self, w, d):
        pl = w.get('plugin') or {}; vn, rt, rd = d.get('vendorName'), d.get('requestType'), d.get('requestData') or {}
        if pl.get('fail') or not pl.get('kind') or pl.get('kind') == 'multi_rtmp' or vn != 'aitum-multistream':
            raise RuntimeError('vendor not found: ' + str(vn))
        tg = pl.setdefault('targets', {}); r = {}
        if rt == 'version':
            r = {'version': '1.0.9'}
        elif rt == 'get_outputs':
            r = {'outputs': [dict({'name': n}, **({'active': bool(v.get('active'))} if pl.get('reports_active', True) else {})) for n, v in tg.items()]}
        elif rt in ('start_output', 'stop_output'):
            n = rd.get('name')
            if n not in tg:
                r = {'success': False, 'error': 'Output not found.'}
            else:
                tg[n]['active'] = rt == 'start_output'
                if rt == 'start_output':
                    tg[n]['since'] = time.time()
                r = {'success': True}
                call_log('Aitum' + ('Start' if rt == 'start_output' else 'Stop'), target=n)
        else:
            raise RuntimeError('unknown vendor request')
        w['plugin'] = pl; S(w)
        return {'vendorName': vn, 'requestType': rt, 'responseData': r}

    def test(self, name=None):
        import obsprofiles
        c = obsprofiles.connection(self.cfg, name)
        return {'ok': True, 'profile': c['profile'], 'host': c['host'], 'port': c['port'], 'obs_version': 'sim'}

    def screenshot(self, source, path, width=960):
        open(path, 'wb').write(b'')
        return str(path)

    def close(self):
        pass


class FakeRestream:
    def __init__(self, cfg, host_name='sim'):
        self.cfg = cfg
        self.ch = cfg['restream']['channels']
        self.allow_last_resort = False

    def is_refresher(self):
        return self.cfg.get('host_role') == 'active' and bool(self.cfg.get('token_refresher'))

    def use_account(self, cred_dir, show_id, channels, local_grant=False):
        self.ch = channels
        call_log('UseAccount', dir=str(cred_dir))

    def info(self, probe=False):
        return {'saved_by': 'sim', 'access_fp': 'simsimsi', 'access_remaining_s': 3000, 'access_works': True if W().get('auth_ok', True) else 'HTTP401', 'refresher_here': self.is_refresher()}

    def refresh_if_due(self, *a, **k):
        call_log('TokenRefreshCheck'); return 'sim fresh'

    def refresh(self, *a, **k):
        call_log('TokenRefresh'); return 'sim refreshed'

    def _auth(self):
        w = W()
        if w.get('auth_ok', True):
            return
        if w.get('disk_fresh'):          # a newer tokens.json was synced to disk -> re-read fixes it
            w['auth_ok'] = True; w['disk_fresh'] = False; S(w); call_log('TokenReread'); return
        if self.is_refresher() or self.allow_last_resort:
            w['auth_ok'] = True; S(w); call_log('TokenRefresh', last_resort=not self.is_refresher()); return
        raise AuthStale('sim 401')

    def ensure_token(self):
        self._auth(); return True

    def channel(self, cid):
        self._auth()
        w = W(); c = w['channels'].get(str(cid), {'active': False})
        url = None
        if c.get('on_at') and time.time() - c['on_at'] > 4:
            url = f'https://sim.example/watch?v=SIM{cid}'
        return {'id': cid, 'displayName': f'sim{cid}', 'active': c.get('active', False), 'event_url': url}

    def set_active(self, cid, active):
        self._auth()
        w = W(); c = w['channels'].setdefault(str(cid), {})
        c['active'] = bool(active)
        if active:
            c['on_at'] = time.time()
        S(w); call_log('ChannelPatch', cid=cid, active=bool(active))

    def channels_status(self):
        return {str(cid): {'name': n, 'active': self.channel(cid)['active'], 'event_url': self.channel(cid)['event_url']}
                for n, cid in self.ch.items()}

    def channel_meta(self, cid):
        w = W()
        if w.get('revert_meta_on_live') and w.get('stream') and not w.get('_reverted'):   # 26-Nov bug repro
            for k in list(w.get('meta', {})): w['meta'][k]['title'] = 'RERUN691123 old'
            w['_reverted'] = True; S(w)
        return w.get('meta', {}).get(str(cid), {})

    def set_channel_meta(self, cid, title, description):
        w = W(); w.setdefault('meta', {})[str(cid)] = {'title': title, 'description': description}; S(w)
        call_log('ChannelMeta', cid=cid)

    def in_progress_event(self):
        self._auth()
        w = W()
        if w['stream'] and time.time() - w['stream_at'] > 3:
            dest = [{'channelId': int(k), 'externalUrl': f'https://sim.example/watch?v=EV{k}'}
                    for k, c in w['channels'].items() if c.get('active') and time.time() - c.get('on_at', 0) > 4]
            return {'id': 'sim-event', 'showId': self.cfg['restream']['show_id'], 'title': w.get('event_title', 'RERUN sim'), 'destinations': dest}
        return None

    def upcoming_show_events(self):
        return [{'id': 'sim-upcoming', 'title': 'old'}]

    def event(self, eid):
        return self.in_progress_event() or {}

    def patch_event(self, eid, title, description):
        w = W()
        if eid == 'sim-event':
            w['event_title'] = title; S(w)
        call_log('EventPatch', eid=eid)
