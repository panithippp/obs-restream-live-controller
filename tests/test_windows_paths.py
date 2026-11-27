import os as _os; _R = lambda *a: _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), *a)
"""Exercise the Windows code paths on Linux: IS_WIN=True with a stub msvcrt (byte-range lock
emulated with fcntl), USERPROFILE/APPDATA env, host filter 'windows', atomic write without chmod."""
import sys, os, types, fcntl, tempfile, importlib, threading, time, subprocess, socket, shutil  # import before stubbing msvcrt
sys.path.insert(0, _R('app'))
stub = types.ModuleType('msvcrt'); stub.LK_NBLCK, stub.LK_UNLCK, stub.LK_LOCK = 2, 0, 1
def locking(fd, mode, n):
    if mode == stub.LK_UNLCK: fcntl.lockf(fd, fcntl.LOCK_UN, n)
    else: fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, n)
stub.locking = locking; sys.modules['msvcrt'] = stub
tmp = tempfile.mkdtemp(); os.environ['USERPROFILE'] = tmp + r'/Users/user'; os.environ['APPDATA'] = tmp + '/AppData/Roaming'
import common; common.IS_WIN = True; common.IS_MAC = False
print('default data dir (USERPROFILE\\GrokOBS\\app):', common.default_data_dir())
import obsws; obsws.IS_WIN = True; obsws.IS_MAC = False
print('OBS password file:', obsws.default_password_file())
import catalog; catalog.IS_WIN = True; catalog.IS_MAC = False
common.set_data_dir(tmp + '/data')
print('host kind:', catalog.host_kind())
os.makedirs(tmp + '/D/VDO 2569/690327 FRI x'); open(tmp + '/D/VDO 2569/690327 FRI x/RERUN690327 FRI ตัวอย่างหัวข้อ ข 1H37M.mp4', 'wb').write(b'1')
catalog.save_locations([{'priority': '1', 'label': 'mac flash', 'path': tmp + '/D/VDO 2569', 'host': 'mac', 'kind': 'video', 'enabled': '1'},
                        {'priority': '5', 'label': 'win D', 'path': tmp + '/D/VDO 2569', 'host': 'windows', 'kind': 'video', 'enabled': '1'}])
r = catalog.find_media('690327', 'video'); print('find on windows host ->', r['location'], 'candidates', len(r['candidates']))
common.atomic_write(common.DATA / 'x.txt', 'hello', 0o600); print('atomic write ok:', (common.DATA / 'x.txt').read_text())
# lock: second non-blocking acquire must fail while first holds it (separate thread/handle)
a = common.FileLock(common.DATA / 't.lock'); a.acquire()
got = []
def other():
    import subprocess
    code = ("import sys,types,fcntl;sys.path.insert(0," + repr(_R('app')) + ");s=types.ModuleType('msvcrt');s.LK_NBLCK,s.LK_UNLCK=2,0;"
            "s.locking=lambda fd,m,n:(fcntl.lockf(fd,fcntl.LOCK_UN,n) if m==0 else fcntl.lockf(fd,fcntl.LOCK_EX|fcntl.LOCK_NB,n));sys.modules['msvcrt']=s;"
            "import common;common.IS_WIN=True;print(common.FileLock(sys.argv[1],blocking=False).acquire())")
    got.append(subprocess.run([sys.executable, '-c', code, str(common.DATA / 't.lock')], capture_output=True, text=True).stdout.strip())
t = threading.Thread(target=other); t.start(); t.join()
print('second process non-blocking lock while held ->', got[0], '(expect False)')
a.release(); other(); print('after release ->', got[1], '(expect True)')
