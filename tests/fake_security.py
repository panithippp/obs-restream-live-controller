#!/usr/bin/env python3
"""Test stand-in for macOS `security` (generic passwords only). Store: file in $FAKE_KEYCHAIN (JSON). Supports `-i` (stdin script),
add-generic-password, find-generic-password -w, delete-generic-password."""
import sys, os, json, shlex
P = os.environ['FAKE_KEYCHAIN']
def load(): return json.load(open(P)) if os.path.exists(P) else {}
def save(d): open(P, 'w').write(json.dumps(d)); os.chmod(P, 0o600)
def opt(a, k): return a[a.index(k) + 1] if k in a else None
def run(a):
    d = load()
    if a[0] == 'add-generic-password':
        d[opt(a, '-s') + '|' + opt(a, '-a')] = opt(a, '-w'); save(d); return 0
    if a[0] == 'find-generic-password':
        v = d.get(opt(a, '-s') + '|' + opt(a, '-a'))
        if v is None: return 44
        print(v); return 0
    if a[0] == 'delete-generic-password':
        d.pop(opt(a, '-s') + '|' + opt(a, '-a'), None); save(d); return 0
    return 1
if sys.argv[1] == '-i':
    rc = 0
    for line in sys.stdin.read().splitlines():
        if line.strip(): rc = run(shlex.split(line))
    sys.exit(rc)
sys.exit(run(sys.argv[1:]))
