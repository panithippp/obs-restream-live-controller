"""Saved OBS connection profiles (name, host, port, password, path_host).
Stored in <data>/obs_profiles.json with mode 0600. Passwords are never returned by the API (masked).
path_host ('mac' | 'windows' | 'linux') selects which video_locations.csv rows give the path base
for files sent to that OBS (paths must be valid on the OBS machine, not on this one)."""
import json
import common
from common import atomic_write, read_json


def _p():
    return common.DATA / 'obs_profiles.json'


def load():
    d = read_json(_p()) or {}
    d.setdefault('active', '')
    d.setdefault('profiles', {})
    return d


def save(d):
    atomic_write(_p(), json.dumps(d, ensure_ascii=False, indent=1), 0o600)


def masked(d=None):
    d = d or load()
    out = {'active': d['active'], 'profiles': {}}
    for n, p in d['profiles'].items():
        q = {k: v for k, v in p.items() if k != 'password'}
        pw = p.get('password') or ''
        q['password'] = f'set ({len(pw)} chars)' if pw else ('from OBS config file' if p.get('password_file') is not None else 'none')
        out['profiles'][n] = q
    return out


def upsert(name, host, port, password=None, path_host='', note=''):
    d = load()
    cur = d['profiles'].get(name, {})
    cur.update({'host': host, 'port': int(port), 'path_host': path_host or cur.get('path_host') or '', 'note': note or cur.get('note', '')})
    if password is not None and password != '':
        cur['password'] = password          # '' keeps the saved one
    d['profiles'][name] = cur
    if not d['active']:
        d['active'] = name
    save(d)
    return masked(d)


def delete(name):
    d = load()
    d['profiles'].pop(name, None)
    if d['active'] == name:
        d['active'] = ''
    save(d)
    return masked(d)


def set_active(name):
    d = load()
    if name and name not in d['profiles']:
        raise ValueError('unknown profile')
    d['active'] = name
    save(d)
    return masked(d)


def connection(obs_cfg, name=None):
    """-> dict(host, port, password(None=use password file), password_file, path_host, profile)"""
    d = load()
    name = name if name is not None else d['active']
    p = d['profiles'].get(name) if name else None
    if p:
        return {'host': p['host'], 'port': int(p['port']), 'password': p.get('password') or None,
                'password_file': obs_cfg.get('password_file') or '', 'path_host': p.get('path_host') or '', 'profile': name}
    return {'host': obs_cfg.get('host', '127.0.0.1'), 'port': int(obs_cfg.get('port', 4455)), 'password': None,
            'password_file': obs_cfg.get('password_file') or '', 'path_host': '', 'profile': '(config.json)'}


def is_local(host):
    return host in ('127.0.0.1', 'localhost', '::1', '')
