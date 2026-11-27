"""Screenshot the GUI after running JS steps (Chrome DevTools protocol). usage: gui_shot.py URL OUT.png 'js1' 'js2' ..."""
import sys, json, time, subprocess, base64, urllib.request, websocket
url, out, steps = sys.argv[1], sys.argv[2], sys.argv[3:]
import random, os, signal
port = random.randint(9400, 9900)
ch = subprocess.Popen(['google-chrome', '--headless=new', '--no-sandbox', '--disable-gpu', f'--remote-debugging-port={port}',
                       '--window-size=1300,1000', '--user-data-dir=' + __import__('tempfile').mkdtemp(prefix='cdp_'), 'about:blank'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
try:
    tabs = []
    for _ in range(80):
        try:
            tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{port}/json'))
            if any(t['type'] == 'page' for t in tabs):
                break
        except Exception:
            time.sleep(0.2)
    ws = websocket.create_connection([t for t in tabs if t['type'] == 'page'][0]['webSocketDebuggerUrl'], suppress_origin=True)
    n = [0]
    def call(m, **p):
        n[0] += 1; ws.send(json.dumps({'id': n[0], 'method': m, 'params': p}))
        while True:
            r = json.loads(ws.recv())
            if r.get('id') == n[0]:
                return r.get('result', {})
    call('Page.enable'); call('Page.navigate', url=url); time.sleep(2.5)
    for s in steps:
        if s.startswith('sleep:'):
            time.sleep(float(s[6:])); continue
        r = call('Runtime.evaluate', expression=s, awaitPromise=True)
        time.sleep(0.8)
    h = call('Runtime.evaluate', expression='document.documentElement.scrollHeight', returnByValue=True)['result']['value']
    call('Emulation.setDeviceMetricsOverride', width=1300, height=min(int(h), 4000), deviceScaleFactor=1, mobile=False)
    time.sleep(0.5)
    img = call('Page.captureScreenshot', format='png', captureBeyondViewport=True)['data']
    open(out, 'wb').write(base64.b64decode(img)); print('saved', out, h)
    import os
    sel = os.environ.get('CROP')
    if sel:
        r = call('Runtime.evaluate', expression=f"JSON.stringify((()=>{{const b=document.querySelector('{sel}').getBoundingClientRect();return [b.left,b.top+scrollY,b.right,b.bottom+scrollY]}})())", returnByValue=True)['result']['value']
        from PIL import Image
        x0, y0, x1, y1 = json.loads(r)
        Image.open(out).crop((max(0, int(x0) - 10), max(0, int(y0) - 70), int(x1) + 10, int(y1) + 10)).save(out)
        print('cropped', r)
finally:
    try:
        os.killpg(ch.pid, signal.SIGTERM)
    except Exception:
        ch.terminate()
