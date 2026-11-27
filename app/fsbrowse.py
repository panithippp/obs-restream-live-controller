"""Read-only folder browser for the GUI folder picker (v3.6). Lists directories (never file contents), hides dot/hidden
entries, never follows a path outside what the OS lets this user read, caps the result size."""
import os, sys, string
from pathlib import Path

VIDEO_EXT = ('.mp4', '.mov', '.mkv', '.m4v', '.avi', '.webm', '.mp3', '.wav')
IMAGE_EXT = ('.jpg', '.jpeg', '.png', '.webp')
MAX_ENTRIES = 1000


def _hidden(p, name):
    if name.startswith('.') or name.startswith('$'):
        return True
    if os.name == 'nt':
        try:
            return bool(os.stat(os.path.join(p, name)).st_file_attributes & 2)    # FILE_ATTRIBUTE_HIDDEN
        except Exception:
            return False
    return False


def roots():
    out = []
    home = str(Path.home())
    out.append({'label': 'โฟลเดอร์ผู้ใช้ (Home)', 'path': home})
    if os.name == 'nt':
        for c in string.ascii_uppercase:
            d = f'{c}:\\'
            if os.path.exists(d):
                out.append({'label': f'ไดรฟ์ {c}:', 'path': d})
    else:
        if sys.platform == 'darwin' and os.path.isdir('/Volumes'):
            for n in sorted(os.listdir('/Volumes'), key=str.lower):
                if not n.startswith('.'):
                    out.append({'label': f'ไดรฟ์/ที่เก็บ: {n}', 'path': '/Volumes/' + n})
        for d, lbl in (('/mnt', '/mnt'), ('/media', '/media')):
            if os.path.isdir(d):
                out.append({'label': lbl, 'path': d})
        out.append({'label': 'ราก (/)', 'path': '/'})
    return out


def list_dir(path, files=False, fmax=60):
    if not path:
        return {'path': '', 'parent': None, 'dirs': [], 'files': [], 'roots': roots(), 'is_root_list': True}
    if '\0' in path or len(path) > 1024:
        raise ValueError('bad path')
    p = os.path.realpath(os.path.expanduser(path))
    if not os.path.isabs(p):
        raise ValueError('path must be absolute')
    if not os.path.isdir(p):
        raise FileNotFoundError('not a folder')
    dirs, fl, truncated = [], [], False
    try:
        names = sorted(os.listdir(p), key=str.lower)
    except PermissionError:
        return {'path': p, 'parent': _parent(p), 'dirs': [], 'files': [], 'error': 'permission', 'roots': roots()}
    for n in names:
        if _hidden(p, n):
            continue
        full = os.path.join(p, n)
        try:
            if os.path.isdir(full):
                if len(dirs) < MAX_ENTRIES:
                    dirs.append({'name': n, 'path': full})
                else:
                    truncated = True
            elif files and n.lower().endswith(VIDEO_EXT + IMAGE_EXT) and len(fl) < fmax:
                fl.append({'name': n, 'size': os.path.getsize(full)})
        except OSError:
            continue
    return {'path': p, 'parent': _parent(p), 'dirs': dirs, 'files': fl, 'truncated': truncated, 'roots': roots()}


def _parent(p):
    par = os.path.dirname(p.rstrip('\\/')) if p not in ('/',) else None
    if par == p or not par:
        return None
    if os.name == 'nt' and len(p) <= 3:
        return ''          # drive root -> back to the list of drives
    return par
