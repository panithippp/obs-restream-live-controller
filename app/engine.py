"""RERUN night engine: wall-clock checkpointed state machine (one thread).

Every step has a due time and a persisted done-state in nights/<code>/state.json.
The loop wakes every `precise_s` (0.25 s), does a status tick every `tick_s`, ARMs a step
when it is due within `arm_ticks` ticks (pre-connects/pre-checks), and fires it the moment
it is due. After any restart it resumes from the state file: done steps never repeat,
overdue steps fire at once (go-live steps only inside their late window; end steps always).
Dry-run never calls StartStream/StopStream/SetScene/SetInputSettings and never PATCHes.
"""
import os, re, time, json, queue, threading, traceback
from pathlib import Path
import common, catalog
from common import log, iso, hms, at_bkk, write_json, read_json, atomic_write
from restream import AuthStale

GO_STEPS = ['token_pre', 'obs_setup', 'restream_text', 'preflight', 'baseline', 'startstream', 'channels_on', 'links', 'vdo']
END_STEPS = ['token_end', 'vdo_end', 'channels_off', 'stopstream', 'recheck', 'finish']
STEPS = GO_STEPS + END_STEPS
LABEL_TH = {
    'token_pre': 'ตรวจ/ต่ออายุโทเคน Restream', 'obs_setup': 'ตั้งค่า OBS (วิดีโอ ข้อความวิ่ง ปก)',
    'restream_text': 'ตั้งชื่อ+คำอธิบาย Restream', 'preflight': 'เช็กก่อนไลฟ์', 'baseline': 'จำลิงก์เก่า',
    'startstream': 'เริ่มสตรีม (IMAGE with Audio)', 'channels_on': 'เปิด 3 ช่อง', 'links': 'เก็บลิงก์แชร์',
    'vdo': 'สลับไปฉาก VDO', 'token_end': 'ต่ออายุโทเคนก่อนจบ', 'vdo_end': 'วิดีโอจบ กลับฉากภาพ',
    'channels_off': 'ปิด 3 ช่อง', 'stopstream': 'หยุดสตรีม', 'recheck': 'ตรวจช่องซ้ำหลังหยุด', 'finish': 'สรุปและส่งรายงาน'}


class Engine:
    def __init__(self, cfg, obs, rs, notifier, sim=False):
        self.cfg, self.obs, self.rs, self.nt = cfg, obs, rs, notifier
        try:
            import copylog; copylog.set_notifier(notifier)   # v3.8: every automatic file copy is announced (GUI list + Telegram)
        except Exception:
            pass
        self.sim = sim
        self.lock = threading.RLock()
        import flow as _flow
        self.flow = _flow.FlowRunner(self)
        import obsdirect as _od
        self.direct = _od.Direct(self)     # v3.9 OBS-direct mode (inactive unless a night uses dest_* steps or direct.provider=obs_direct)
        self.actions = queue.Queue()
        self.stop_ev = threading.Event()
        self.night = None
        self.obs_snap = {}
        self.chan = {}
        self.chan_at = 0
        self.chan_err = None
        self.armed_logged = set()
        self.next_try = {}
        self.auth_fail_since = None
        self._last_tick = 0
        common.DATA.joinpath('nights').mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ helpers
    @property
    def tm(self):
        return self.cfg['timing']

    def dry(self):
        n = self.night or {}
        return bool(self.cfg.get('global_dry_run', True) or n.get('dry_run', True))

    def active_role(self):
        return self.cfg.get('host_role') == 'active'

    def ndir(self, code):
        return common.DATA / 'nights' / code

    def save(self):
        if self.night:
            write_json(self.ndir(self.night['code']) / 'state.json', self.night)

    def ev(self, msg):
        log(msg)
        if self.night is not None:
            self.night.setdefault('events', []).append(hms() + ' ' + msg)
            self.night['events'] = self.night['events'][-300:]

    def warn(self, msg):
        self.ev('WARN ' + msg)
        if self.night is not None:
            self.night.setdefault('warnings', []).append(hms() + ' ' + msg)
            if self.night.get('armed'):
                self.nt.tg_send('problem', self.night['code'], message=msg, dry_run=self.dry())

    def live_event(self, kind):
        """Telegram status: live_started / vdo_switched / channels_off, once per night."""
        n = self.night
        if not n:
            return
        sent = n.setdefault('tg_events', [])
        if kind in sent:
            return
        sent.append(kind)
        self.nt.tg_send(kind, n['code'], title=(n.get('resolved') or {}).get('title', ''), dry_run=self.dry())

    def step(self, name):
        if self.night.get('flow'):   # manual actions on a template run keep their own records
            return self.night.setdefault('manual_steps', {}).setdefault(name, {'due': None, 'done': False, 'status': 'manual'})
        return self.night['steps'][name]

    def obs_kind(self):
        try:
            import obsprofiles
            c = obsprofiles.connection(self.cfg['obs'])
            if c.get('path_host'):
                return c['path_host']
        except Exception:
            pass
        return catalog.host_kind()

    def _steps_order(self, n):
        return [s['id'] for s in n['flow']['steps']] if n and n.get('flow') else STEPS

    def mark(self, name, done=True, result=None, status=None):
        s = self.step(name)
        s['status'] = status or ('done' if done else s.get('status', 'pending'))
        s['done'] = done or s.get('done', False)
        if done and not s.get('at'):
            s['at'] = iso()
        if result is not None:
            s['result'] = result
        if done and s['status'] == 'done' and name in ('startstream', 'vdo', 'channels_off'):
            self.live_event({'startstream': 'live_started', 'vdo': 'vdo_switched', 'channels_off': 'channels_off'}[name])
        self.save()

    # ------------------------------------------------------------ night lifecycle
    def new_night_state(self, row, armed):
        import flow
        tpl_name = row.get('template') or catalog.default_template()
        try:
            tpl = flow.load_template(tpl_name)
        except Exception as e:
            log(f'template {tpl_name} not loadable ({e}); using rerun')
            tpl, tpl_name = flow.load_template('rerun'), 'rerun'
        if tpl.get('engine') != 'builtin':
            res = catalog.resolve_generic(dict(row, template=tpl_name))
            T = at_bkk(row['date'], res['start'])
            st = {'code': res['code'], 'date': row['date'], 'start': res['start'], 'T': T, 'T_iso': iso(T),
                  'armed': armed, 'dry_run': res['dry_run_b'], 'status': 'armed' if armed else 'loaded', 'template': tpl_name,
                  'resolved': {k: res.get(k) for k in ('code', 'tape_code', 'title', 'description', 'scroll_text', 'video_resolved',
                                                       'video_obs', 'video_location', 'cover_resolved', 'cover_obs', 'cover_location',
                                                       'length_hm', 'share_template', 'warnings', 'video_candidates',
                                                       'cover_candidates', 'obs_target', 'values', 'template', 'cover_text')},
                  't_end': None, 'links': {}, 'baseline': {}, 'event_id': None, 'share_text': '',
                  'play_limit_s': res['play_limit_s'], 'restore_obs': res['restore_obs_b'],
                  'events': [], 'warnings': list(res['warnings']), 'created': iso()}
            self.flow.init_state(st, tpl)
            return st
        res = catalog.resolve_night(row)
        T = at_bkk(row['date'], res['start'])
        st = {'code': res['code'], 'date': row['date'], 'start': res['start'], 'T': T, 'T_iso': iso(T),
              'armed': armed, 'dry_run': res['dry_run_b'], 'status': 'armed' if armed else 'loaded',
              'resolved': {k: res[k] for k in ('code', 'tape_code', 'title', 'description', 'scroll_text',
                                                'video_resolved', 'video_location', 'cover_resolved',
                                                'cover_location', 'length_hm', 'share_template', 'warnings',
                                                'video_candidates', 'cover_candidates', 'cover_text')},
              't_end': None, 'links': {}, 'baseline': {}, 'event_id': None, 'share_text': '',
              'play_limit_s': res['play_limit_s'], 'restore_obs': res['restore_obs_b'],
              'events': [], 'warnings': list(res['warnings']), 'created': iso(), 'template': tpl_name,
              'steps': {s: {'due': None, 'done': False, 'status': 'pending'} for s in STEPS}}
        self.compute_dues(st)
        return st

    def compute_dues(self, st):
        if st.get('flow'):
            return self.flow.compute(st)
        T, tm = st['T'], self.tm
        d = {'token_pre': T - tm['token_refresh_before_s'], 'obs_setup': T - tm['obs_setup_before_s'],
             'restream_text': T - tm['text_before_s'], 'preflight': T - tm['preflight_before_s'],
             'baseline': T - 60, 'startstream': T, 'channels_on': T, 'links': T + 15, 'vdo': T + tm['vdo_after_s']}
        if st.get('t_end'):
            e = st['t_end']
            d.update({'token_end': e - tm['token_refresh_before_end_s'], 'vdo_end': e, 'channels_off': e + tm['hold_s'],
                      'stopstream': e + tm['hold_s'] + tm['stop_after_off_s']})
            stop_at = st['steps']['stopstream'].get('at_ts') or d['stopstream']
            d['recheck'] = stop_at + tm['recheck_after_stop_s']
            d['finish'] = d['recheck'] + 5
        for k, v in d.items():
            st['steps'][k]['due'] = v
            st['steps'][k]['due_hms'] = hms(v)

    def load_current(self):
        """Resume a night in progress, else load the next planned night."""
        su = self.cfg.get('startup') or {}
        auto = bool(su.get('auto_arm_on_start', True))
        log(f"STARTUP default_template={su.get('default_template', 'rerun')} auto_arm_on_start={auto} "
            f"auto_schedule_from_plan={su.get('auto_schedule_from_plan', True)} global_dry_run={self.cfg.get('global_dry_run')}"
            + (' (armed runs only log: global dry-run)' if self.cfg.get('global_dry_run', True) else ''))
        eng = read_json(common.DATA / 'engine.json', {}) or {}
        code = eng.get('current')
        if code:
            st = read_json(self.ndir(code) / 'state.json')
            if st and st.get('status') not in ('done', 'cancelled'):
                self.night = st
                self.compute_dues(st)
                log(f"RESUME night {code} ({st.get('template', 'rerun')}) status={st['status']} done={[k for k in self._steps_order(st) if st['steps'][k]['done']]}")
                if auto:
                    self.auto_arm_today()
                return
        self.load_next(auto_arm=False)
        if auto:
            self.auto_arm_today()

    def auto_arm_today(self):
        """startup.auto_arm_on_start: arm the loaded night only if its plan row is ENABLED, it is for TODAY
        (Asia/Bangkok), its start is still ahead, and it was never armed/disarmed/started (status 'loaded').
        Disabled, done, cancelled, past or manually-disarmed rows are never armed."""
        import datetime
        n = self.night
        if not n:
            log('AUTO-ARM: no night loaded'); return
        code = n['code']
        if n.get('armed') or n.get('status') != 'loaded':
            log(f"AUTO-ARM: {code} not touched (status={n.get('status')} armed={n.get('armed')})"); return
        rows = [r for r in catalog.load_runs() if (r.get('code') or catalog.be_code(r['date'])) == code]
        if not rows or not catalog._truthy(rows[0].get('enabled')):
            log(f'AUTO-ARM: {code} not armed (plan row disabled or missing)'); return
        today = datetime.datetime.now(common.BKK).date().isoformat()
        if rows[0].get('date') != today:
            log(f"AUTO-ARM: {code} not armed (row date {rows[0].get('date')} is not today {today})"); return
        if n['T'] <= time.time():
            log(f'AUTO-ARM: {code} not armed (start time already passed)'); return
        if any(v.get('done') for v in n['steps'].values()):
            n['armed'] = True; n['status'] = 'armed'
        else:
            self.night = self.new_night_state(rows[0], True)   # fresh texts/dry_run from the plan row
            self.ndir(code).mkdir(parents=True, exist_ok=True)
        write_json(common.DATA / 'engine.json', {'current': code, 'at': iso()})
        self.night['status'] = 'armed'
        self.ev(f"AUTO-ARM on start: night {code} {rows[0].get('date')} {rows[0].get('start')} armed=True dry_run={self.dry()}")
        self.save()
        self.nt.send('armed', code, status=self.public_status(brief=True))

    def load_next(self, auto_arm=True):
        now = time.time()
        for row in catalog.load_runs():
            try:
                T = at_bkk(row['date'], row.get('start') or '20:55')
            except Exception:
                continue
            code = row.get('code') or catalog.be_code(row['date'])
            prev = read_json(self.ndir(code) / 'state.json')
            if prev and prev.get('status') in ('done', 'cancelled'):
                continue
            if T + 4 * 3600 < now:
                continue
            if prev:
                self.night = prev
                self.compute_dues(prev)
            else:
                armed = bool(auto_arm and catalog._truthy(row.get('enabled')))
                self.night = self.new_night_state(row, armed)
                self.ndir(code).mkdir(parents=True, exist_ok=True)
            write_json(common.DATA / 'engine.json', {'current': code, 'at': iso()})
            self.save()
            log(f"LOADED night {code} {row['date']} T={row.get('start') or '20:55'} template={self.night.get('template', 'rerun')} armed={self.night['armed']} dry_run={self.night['dry_run']}")
            if self.night['armed']:
                self.nt.send('armed', code, status=self.public_status(brief=True))
            return
        self.night = None
        write_json(common.DATA / 'engine.json', {'current': None, 'at': iso()})
        log('no upcoming night in plan.csv')

    def started(self, n=None):
        """True once the run has gone to air (builtin startstream, or any flow start_stream/channels_on step done)."""
        n = n if n is not None else self.night
        if not n:
            return False
        if n.get('flow'):
            types = {x['id']: x['type'] for x in n['flow']['steps']}
            return any(v.get('done') and v.get('status') == 'done' and types.get(k) in ('start_stream', 'channels_on')
                       for k, v in n['steps'].items())
        return bool(n['steps'].get('startstream', {}).get('done'))

    def arm(self, code=None, dry_run=None):
        with self.lock:
            if code and (not self.night or self.night['code'] != code):
                rows = [r for r in catalog.load_runs() if (r.get('code') or catalog.be_code(r['date'])) == code]
                if not rows:
                    raise ValueError('code not in plan/schedules')
                if self.night and self.started() and self.night['status'] != 'done':
                    raise ValueError('another night is live; disarm/finish it first')
                prev = read_json(self.ndir(code) / 'state.json')
                self.night = prev or self.new_night_state(rows[0], True)
                write_json(common.DATA / 'engine.json', {'current': code, 'at': iso()})
            if not self.night:
                raise ValueError('no night loaded')
            if dry_run is not None:
                self.night['dry_run'] = bool(dry_run)
            self.night['armed'] = True
            if self.night['status'] in ('loaded', 'disarmed'):
                self.night['status'] = 'armed'
            self.ev(f"ARMED night {self.night['code']} dry_run={self.dry()}")
            self.save()

    def disarm(self):
        with self.lock:
            if self.night:
                self.night['armed'] = False
                self.night['status'] = 'disarmed'
                self.ev('DISARMED (no further automatic steps; manual actions still possible)')
                self.save()

    def refresh_resolved(self):
        """Re-resolve texts/files from plan.csv (only before StartStream)."""
        n = self.night
        if not n or self.started(n):
            return False
        if n.get('flow'):
            rows = [r for r in catalog.load_runs() if catalog.run_code(r) == n['code']]
            if not rows or any(v.get('done') for v in n['steps'].values()):
                return False
            fresh = self.new_night_state(rows[0], n['armed'])
            fresh['dry_run'] = n.get('dry_run', fresh['dry_run']) if not rows[0].get('dry_run') else fresh['dry_run']
            self.night = fresh
            self.save()
            return True
        rows = [r for r in catalog.load_plan() if (r.get('code') or catalog.be_code(r['date'])) == n['code']]
        if not rows:
            return False
        fresh = self.new_night_state(rows[0], n['armed'])
        for k in ('resolved', 'T', 'T_iso', 'start', 'date', 'play_limit_s', 'restore_obs'):
            n[k] = fresh[k]
        n['dry_run'] = n.get('dry_run', True) if not rows[0].get('dry_run') else fresh['dry_run']
        n['warnings'] = list(fresh['warnings'])
        self.compute_dues(n)
        self.save()
        return True

    # ------------------------------------------------------------ status
    def direct_relevant(self):
        """v3.9: True when this install/night runs in OBS-direct mode (then Restream polling/token refresh are skipped)."""
        try:
            import obsdirect
            if obsdirect.is_direct_cfg():
                return True
        except Exception:
            pass
        n = self.night
        return bool(n and n.get('flow') and any(str(s['type']).startswith('dest_') for s in n['flow']['steps']))

    def poll_channels(self, force=False):
        n = self.night
        live = n and n['T'] - 900 <= time.time() <= (n.get('t_end') or n['T'] + 7200) + 1200
        every = self.tm['channel_poll_live_s'] if live else self.tm['channel_poll_idle_s']
        if not force and time.time() - self.chan_at < every:
            return self.chan
        try:
            self.chan = self.rs.channels_status()
            self.chan_err = None
        except AuthStale as e:
            self.chan_err = 'AUTH_STALE ' + str(e)[:80]
        except Exception as e:
            self.chan_err = f'{type(e).__name__} {str(e)[:80]}'
        self.chan_at = time.time()
        return self.chan

    def public_status(self, brief=False):
        with self.lock:
            n = json.loads(json.dumps(self.night)) if self.night else None
        out = {'now': iso(), 'host': self.cfg.get('host_name'), 'host_role': self.cfg.get('host_role'),
               'token_refresher': self.rs.is_refresher(), 'global_dry_run': self.cfg.get('global_dry_run'),
               'sim': self.sim, 'night': n, 'obs': self.obs_snap, 'channels': self.chan,
               'channels_at': iso(self.chan_at) if self.chan_at else None, 'channels_error': self.chan_err,
               'labels_th': LABEL_TH, 'steps_order': self._steps_order(n),
               'step_types': {s['id']: s['type'] for s in (n or {}).get('flow', {}).get('steps', [])} if n else {}}
        out['obs_lock'] = self.obs_lock_status()
        if self.direct_relevant():
            out['direct'] = self.direct.dstat
        if brief and n:
            out['night'] = {k: n.get(k) for k in ('code', 'date', 'start', 'status', 'armed', 'dry_run', 't_end', 'links', 'warnings', 'template')}
            out['night']['steps'] = {k: {'done': v.get('done'), 'status': v.get('status'), 'at': v.get('at'), 'due': v.get('due_hms')}
                                     for k, v in n['steps'].items()}
        return out

    def obs_lock_status(self):
        try:
            return self.obs.lock_status() if hasattr(self.obs, 'lock_status') else None
        except Exception as e:
            return {'error': f'{type(e).__name__}: {str(e)[:120]}'}

    OBS_WRITE_ACTIONS = ('stop', 'obs_setup', 'obs_restore', 'start_now', 'scene_apply')

    def obs_write_refusal(self, what):
        """None if this app may send OBS write commands now, else a refusal dict with a Thai message."""
        o = self.obs
        if not hasattr(o, 'lock_status'):
            return None
        st = o.lock_status()
        if st.get('other_holds'):
            return {'ok': False, 'error': 'obs_locked', 'obs_lock': st,
                    'error_th': f"ปฏิเสธคำสั่ง {what}: " + st.get('message_th', '')}
        if o.session and what not in ('stop',):
            return {'ok': False, 'error': 'obs_busy_live', 'obs_lock': st,
                    'error_th': f"ปฏิเสธคำสั่ง {what}: ไลฟ์ ({o.session}) ของโปรแกรมนี้กำลังควบคุม OBS อยู่ — "
                                f"ห้ามสั่ง OBS ด้วยมือระหว่างไลฟ์ (ปุ่ม 'หยุดไลฟ์' ยังใช้ได้)"}
        return None

    def heartbeat(self):
        n = self.night
        nxt = None
        if n:
            pend = [(s, n['steps'][s]['due']) for s in self._steps_order(n) if not n['steps'][s]['done'] and n['steps'][s]['due']]
            if pend:
                nxt = min(pend, key=lambda x: x[1])
        write_json(common.DATA / 'heartbeat.json', {
            'at': iso(), 'ts': time.time(), 'pid': os.getpid(), 'code': n and n['code'],
            'status': n and n['status'], 'armed': n and n['armed'], 'dry_run': self.dry() if n else None,
            'next_step': nxt and nxt[0], 'next_due': nxt and hms(nxt[1]),
            'obs_stream': (self.obs_snap.get('stream') or {}).get('outputActive')})

    # ------------------------------------------------------------ main loop
    def run(self):
        self.load_current()
        log(f"engine start pid={os.getpid()} role={self.cfg.get('host_role')} refresher={self.rs.is_refresher()} global_dry_run={self.cfg.get('global_dry_run')} sim={self.sim}")
        while not self.stop_ev.is_set():
            try:
                self.loop_once()
            except Exception as e:
                log('ENGINE ERROR', type(e).__name__, str(e)[:200])
                log(traceback.format_exc()[-800:])
                time.sleep(1)
            time.sleep(self.tm['precise_s'])

    def loop_once(self):
        # manual actions first
        while True:
            try:
                fn, args, box = self.actions.get_nowait()
            except queue.Empty:
                break
            try:
                with self.lock:
                    box['result'] = fn(*args)
            except Exception as e:
                if type(e).__name__ == 'OBSLocked':
                    box['result'] = {'ok': False, 'error': 'obs_locked', 'error_th': str(e), 'obs_lock': self.obs_lock_status()}
                else:
                    box['result'] = {'ok': False, 'error': f'{type(e).__name__}: {str(e)[:200]}'}
            box['event'].set()
        now = time.time()
        if now - self._last_tick >= self.tm['tick_s']:
            self._last_tick = now
            self.obs_snap = self.obs.snapshot()
            self.obs_snap['at'] = hms()
            if self.direct_relevant():
                self.direct.status(self.night)
            else:
                self.auto_token()
                self.poll_channels()
            self.heartbeat()
        n = self.night
        try:
            self._obs_session(n, now)
        except Exception as e:
            self._warn_throttled('obs_lock', f'OBS lock error {type(e).__name__}: {str(e)[:160]}')
        if not n:
            if now - getattr(self, '_last_load', 0) > 300:
                self._last_load = now
                self.load_next()
            return
        if not n['armed'] and now > n['T'] + 4 * 3600 and n['status'] in ('loaded', 'disarmed'):
            with self.lock:
                n['status'] = 'cancelled'; self.ev('night passed without being armed -> cancelled'); self.save()
                self.load_next(auto_arm=True)
            return
        if not n['armed'] or not self.active_role():
            return
        if n.get('flow'):
            with self.lock:
                self.flow.tick(time.time())
                if getattr(self, '_load_next_pending', False):
                    self._load_next_pending = False
                    self.load_next(auto_arm=True)
            return
        with self.lock:
            for s in STEPS:
                st = n['steps'][s]
                if st['done'] or st['due'] is None:
                    continue
                lead = st['due'] - now
                if 0 < lead <= self.tm['tick_s'] * self.tm['arm_ticks'] and s not in self.armed_logged:
                    self.armed_logged.add(s)
                    self.ev(f"ARM {s} due {hms(st['due'])} (in {lead:.1f}s)")
                    if s in ('startstream', 'vdo', 'stopstream', 'vdo_end'):
                        try:
                            self.obs.stream_status()   # pre-connect so the fire is instant
                        except Exception as e:
                            self.warn(f'pre-connect OBS failed before {s}: {type(e).__name__}')
                if lead > 0:
                    continue
                if now < self.next_try.get(s, 0):
                    continue
                if s == 'stopstream' and not n['steps']['channels_off']['done']:
                    continue   # never StopStream before channels confirmed OFF
                if s in ('recheck', 'finish') and not n['steps']['stopstream']['done']:
                    continue
                if s == 'finish' and not n['steps']['recheck']['done']:
                    continue   # finish only after recheck confirmed all OFF (or gave up)
                if s in ('channels_on', 'links') and self._end_phase():
                    self.warn(f'{s}: end sequence already due/started -> SKIPPED (never turn channels ON after OFF)')
                    self.mark(s, True, status='skipped')
                    continue
                if s == 'links' and not n['steps']['channels_on']['done']:
                    continue
                if s == 'vdo' and not n['steps']['startstream']['done']:
                    continue
                if st.get('attempts', 0) == 0:
                    self.ev(f"FIRE {s} (due {hms(st['due'])}, late {max(0, time.time() - st['due']):.1f}s)")
                st['attempts'] = st.get('attempts', 0) + 1
                try:
                    r = getattr(self, 'do_' + s)()
                except AuthStale as e:
                    r = 'retry'
                    self.on_auth_stale(s, e)
                except Exception as e:
                    r = 'retry'
                    self._warn_throttled(s, f'{s} error {type(e).__name__}: {str(e)[:160]}')
                if r == 'done':
                    self.auth_fail_since = None
                    self.mark(s, True)
                    if s == 'vdo' or s == 'stopstream':
                        self.compute_dues(n); self.save()
                elif r in ('missed', 'skipped'):
                    self.mark(s, True, status=r)
                else:
                    self.next_try[s] = time.time() + (3 if s in ('channels_on', 'links') else 5)
                    self.save()
                if getattr(self, '_load_next_pending', False):
                    self._load_next_pending = False
                    self.load_next(auto_arm=True)
                    return

    def _obs_session(self, n, now):
        """Hold the OBS host lock for the whole live window of a REAL run (from obs_lock_lead_s before T
        until finish); renew it every ~30 s. Dry-run / standby / unarmed never take the lock."""
        o = self.obs
        if not hasattr(o, 'hold'):
            return
        lead = float(self.tm.get('obs_lock_lead_s', 1900))
        want = bool(n and n.get('armed') and self.active_role() and not self.dry()
                    and n.get('status') not in ('done', 'cancelled') and now >= n['T'] - lead)
        if want:
            if o.session and now - getattr(self, '_lk_renew', 0) < 30:
                return
            had = o.session
            ok, h = o.hold(f"RERUN{n['code']} live (engine)")
            self._lk_renew = now
            if ok and not had:
                self.ev(f"OBS LOCK acquired {o.key()} for RERUN{n['code']} (others cannot command this OBS until finish)")
            elif not ok:
                import obslock
                self._warn_throttled('obs_lock', 'OBS LOCK: ' + obslock.thai_message(h, o.key()), every=120)
        elif o.session:
            o.release()
            self.ev(f'OBS LOCK released {o.key()}')

    def _warn_throttled(self, key, msg, every=60):
        last = getattr(self, '_wt', {}).get(key)
        if not last or last[0] != msg or time.time() - last[1] > every:
            self.warn(msg)
            self._wt = getattr(self, '_wt', {}); self._wt[key] = (msg, time.time())

    def _end_phase(self):
        n = self.night
        if n.get('flow'):
            return self.flow.end_phase()
        st = n['steps']
        if st['vdo_end']['done'] or st['channels_off']['done'] or st['channels_off'].get('attempts'):
            return True
        due = st['channels_off']['due']
        return bool(due) and time.time() >= due - 30

    def last_resort_ok(self):
        return (not self.dry() and self.active_role() and not self.rs.is_refresher()
                and bool(self.cfg['restream'].get('last_resort_on_401', True)))

    def on_auth_stale(self, s, e):
        if self.auth_fail_since is None:
            self.auth_fail_since = time.time()
            self.warn(f'Restream token rejected during {s}: {e}')
            self.nt.send('error', self.night['code'], error='restream_auth_stale', step=s,
                         message='Restream token rejected (401). RERUN Bot: resync tokens or reconnect.',
                         status=self.public_status(brief=True))
        if self.last_resort_ok() and not self.rs.allow_last_resort:
            # (i) tokens.json is always re-read from disk on 401 (Restream.call); (ii) still 401 -> locked refresh now
            self.rs.allow_last_resort = True
            self.next_try[s] = time.time() + 1
            self.warn(f'enabling LAST-RESORT token refresh immediately (401 during {s})')
            self.nt.send('error', self.night['code'], error='last_resort_refresh', step=s,
                         message='Mac used its last-resort Restream token refresh; the box copy of tokens.json is now stale -> copy Mac tokens.json to the box.',
                         status=self.public_status(brief=True))

    def auto_token(self):
        """Refresher host: refresh ahead of expiry (checked once a minute; file read only, no API call)."""
        if not (self.rs.is_refresher() and self.active_role()) or self.cfg.get('global_dry_run', True):
            return
        if time.time() - getattr(self, '_auto_tok_at', 0) < 60:
            return
        self._auto_tok_at = time.time()
        try:
            r = self.rs.refresh_if_due(int(self.tm.get('token_auto_refresh_before_s', 900)), 'auto ahead of expiry')
            if r not in ('fresh enough', 'not refresher'):
                self.ev(f'auto token refresh: {r} (fp {self.rs.info().get("access_fp")})')
        except Exception as e:
            self._warn_throttled('auto_token', f'auto token refresh failed: {type(e).__name__} {str(e)[:100]}', 300)

    def _ensure_token(self, s):
        """Check the token before any Restream write; recover via disk re-read, then refresh
        (refresher: normal locked refresh; others: last-resort)."""
        if self.rs.is_refresher() and not self.dry():
            try:
                self.rs.refresh_if_due(300, f'before {s}')
            except Exception as e:
                self._warn_throttled('ensure_tok', f'refresh before {s} failed: {type(e).__name__}')
        try:
            return self.rs.ensure_token()
        except AuthStale as e:
            self.on_auth_stale(s, e)
            if not self.rs.allow_last_resort:
                raise
            r = self.rs.ensure_token()
            self.ev(f'{s}: token recovered (fp {self.rs.info().get("access_fp")})')
            return r

    # ------------------------------------------------------------ steps
    def _late(self, s, limit):
        return time.time() - self.step(s)['due'] > limit

    def do_token_pre(self):
        if self._late('token_pre', self.tm['token_refresh_before_s'] - 60) and time.time() > self.night['T']:
            return 'skipped'
        if self.rs.is_refresher():
            r = self.rs.refresh_if_due(self.tm['token_refresh_before_s'] + 1800, 'pre-go-live')
            self.ev('token_pre: ' + str(r))
        info = self.rs.info(probe=True)
        if info.get('access_works') == 'HTTP401' and not self.dry():
            try:
                self._ensure_token('token_pre')
                info = self.rs.info(probe=True)
            except Exception as e:
                self.warn(f'token_pre recovery failed: {type(e).__name__} {e}')
        self.step('token_pre')['result'] = {k: info.get(k) for k in ('saved_by', 'access_fp', 'access_remaining_s', 'access_works')}
        if info.get('access_works') is not True:
            self.warn(f"Restream token not working: {info.get('access_works')}")
            self.nt.send('error', self.night['code'], error='restream_auth', message='Restream token does not work before go-live',
                         status=self.public_status(brief=True))
        return 'done'

    def do_token_end(self):
        if self.rs.is_refresher():
            self.ev('token_end: ' + str(self.rs.refresh_if_due(self.tm['token_refresh_before_end_s'] + 1500, 'pre-end')))
        info = self.rs.info(probe=True)
        self.step('token_end')['result'] = {k: info.get(k) for k in ('saved_by', 'access_fp', 'access_remaining_s', 'access_works')}
        return 'done'

    def do_obs_setup(self):
        n = self.night
        if time.time() > n['T']:
            return 'skipped'
        self.refresh_resolved()
        r, c = n['resolved'], self.cfg['obs']
        if not r['video_resolved']:
            self.warn('obs_setup: video not found; OBS media not changed')
        try:
            st = self.obs.stream_status()
        except Exception as e:
            from obsws import obs_running, launch_obs
            import obsprofiles
            local_obs = obsprofiles.is_local(obsprofiles.connection(self.cfg['obs'])['host'])
            if local_obs and not self.dry() and obs_running() is False and not self.step('obs_setup').get('launched'):
                if hasattr(self.obs, 'ensure'):
                    self.obs.ensure('launch OBS')   # raises OBSLocked if another controller holds this OBS
                self.step('obs_setup')['launched'] = iso()
                launch_obs(c.get('launch_cmd') or '')
                self.ev('obs_setup: OBS was not running -> launched OBS; will retry')
            else:
                self._warn_throttled('obs_setup', f'obs_setup: OBS not reachable ({type(e).__name__}); retrying')
            return 'retry'
        if st.get('outputActive'):
            self.warn('obs_setup: stream already active; refusing to change OBS sources')
            return 'skipped'
        bk = self.ndir(n['code']) / 'obs_backup.json'
        if not self.dry() and not bk.exists():
            backup = {}
            for name, keys in ((c['media_source'], ('local_file', 'restart_on_activate')), (c['text_source'], ('text',)),
                               (c['image_source'], ('file',))):
                cur = self.obs.input_settings(name)
                backup[name] = {k: cur.get(k) for k in keys if k in cur}
            write_json(bk, {'at': iso(), 'inputs': backup})
            self.ev(f'obs_setup: backed up original OBS source settings -> {bk.name}')
        self.refresh_obs_paths(r)
        text = r['scroll_text'] + ' ' * int(c.get('text_trailing_spaces', 15))
        plan = [(c['media_source'], {'local_file': r.get('video_obs') or r['video_resolved'], 'restart_on_activate': True}) if r['video_resolved'] else None,
                (c['text_source'], {'text': text}),
                (c['image_source'], {'file': r.get('cover_obs') or r['cover_resolved']}) if r['cover_resolved'] else None]
        res = {}
        for item in plan:
            if not item:
                continue
            name, s = item
            if self.dry():
                cur = self.obs.input_settings(name)
                res[name] = 'DRY would set; currently ' + ('matches' if all(cur.get(k) == v for k, v in s.items()) else 'differs')
            else:
                res[name] = 'ok' if self.obs.set_input(name, s) else 'readback mismatch'
                if res[name] != 'ok':
                    self.warn(f'obs_setup {name} readback mismatch')
        self.step('obs_setup')['result'] = res
        self.ev(f'obs_setup {res}')
        rc = self.reach_check(r, 'obs_setup')   # v3.8: ~30 min before the VDO switch; warns in Thai if OBS cannot open the files
        if rc is not None:
            res['_reach'] = {'ok': rc.get('ok'), 'failed': rc.get('failed')}
        return 'done'

    def refresh_obs_paths(self, r):
        """v3.8: OBS-side paths follow the CURRENT mapping/drop folder (a mapping saved after the night was loaded still applies)."""
        for k in ('video', 'cover'):
            if r.get(k + '_resolved'):
                try:
                    r[k + '_obs'], r[k + '_obs_map'] = catalog.to_obs_path(r[k + '_resolved'], k)
                    r[k + '_obs_how'] = catalog.obs_map_info(r[k + '_resolved'], k)['how']
                except Exception:
                    pass

    def reach_check(self, r, why, reuse_s=0):
        """v3.8: OBS on another machine -> ask OBS itself whether it can open the video/cover (obsreach: throw-away disabled input in a
        throw-away scene; never the live scene). Result kept in night['reach'] and returned (None = not applicable / not run)."""
        c = self.cfg['obs']
        self.refresh_obs_paths(r)
        if not (catalog.obs_is_remote() or c.get('probe_always')):
            return None
        if self.dry() and not c.get('probe_in_dry', True):
            return None
        old = (self.night or {}).get('reach')
        if reuse_s and old and old.get('key') == [r.get('video_obs'), r.get('cover_obs')] and time.time() - old.get('ts', 0) < reuse_s:
            return old
        import obsreach
        try:
            res = obsreach.check_resolved(self.obs, r, wait_s=float(c.get('probe_wait_s') or 8))
        except Exception as e:
            res = {'ok': True, 'failed': [], 'th': f'ตรวจผ่าน OBS ไม่สำเร็จ ({type(e).__name__})', 'video': {}, 'cover': {}}
        res['ts'] = time.time(); res['key'] = [r.get('video_obs'), r.get('cover_obs')]; res['why'] = why
        for k, how in (('video', r.get('video_obs_how')), ('cover', r.get('cover_obs_how'))):
            res[k]['how'] = how
        if self.night is not None:
            self.night['reach'] = res
        if not res.get('ok'):
            hint = ' · ยังไม่มีการแมปพาธฝั่ง OBS (ตั้งในที่เก็บวิดีโอ → “พาธฝั่ง OBS”)' if 'none' in (r.get('video_obs_how'), r.get('cover_obs_how')) else ''
            self.warn('⚠ ' + res['th'] + hint)
        else:
            self.ev(f'{why}: ' + res['th'])
        return res

    def reach_api(self, tape):
        """GUI/API: probe a tape's video+cover from the OBS side (runs in the engine thread; refused while streaming)."""
        import obsreach
        r = {'obs_target': catalog.obs_target_kind()}
        for k in ('video', 'cover'):
            p = catalog.find_media(tape, k).get('path') or ''
            i = catalog.obs_map_info(p, k)
            r.update({k + '_resolved': p, k + '_obs': i['obs_path'], k + '_obs_map': i['label'], k + '_obs_how': i['how']})
        res = obsreach.check_resolved(self.obs, r, wait_s=float(self.cfg['obs'].get('probe_wait_s') or 8))
        for k in ('video', 'cover'):
            res[k]['how'] = r[k + '_obs_how']
        res['remote'] = catalog.obs_is_remote()
        return res

    def do_restream_text(self):
        n = self.night
        if time.time() > n['T'] or not self.cfg['restream'].get('auto_text', True):
            return 'skipped'
        r = n['resolved']
        out = {}
        if not self.dry():
            self._ensure_token('restream_text')
        for name, cid in self.cfg['restream']['channels'].items():
            if self.dry():
                cur = self.rs.channel_meta(cid)
                out[name] = 'DRY ' + ('title ok' if (cur.get('title') or '') == r['title'] else 'title differs')
            else:
                self.rs.set_channel_meta(cid, r['title'], r['description'])
                cur = self.rs.channel_meta(cid)
                out[name] = 'ok' if cur.get('title') == r['title'] else 'readback mismatch'
        ups = self.rs.upcoming_show_events()
        if len(ups) == 1:
            e = ups[0]
            if self.dry():
                out['event'] = f"DRY would PATCH event {e.get('id')} (title now: {(e.get('title') or '')[:40]})"
            else:
                self.rs.patch_event(e['id'], r['title'], r['description'])
                rb = self.rs.event(e['id'])
                out['event'] = 'ok' if rb.get('title') == r['title'] else 'readback mismatch'
            n['event_id'] = e.get('id'); n['patched_event_id'] = e.get('id')
        else:
            out['event'] = f'{len(ups)} upcoming events for the show; not patched (never creates events)'
            self.warn(out['event'])
        self.step('restream_text')['result'] = out
        self.ev(f'restream_text {out}')
        return 'done'

    def preflight_check(self):
        n, c = self.night, self.cfg['obs']
        r = n['resolved']
        chk = {}
        if self.rs.is_refresher() and not self.dry():
            try:
                chk_r = self.rs.refresh_if_due(1800, 'preflight')
                if chk_r not in ('fresh enough',):
                    self.ev(f'preflight token: {chk_r}')
            except Exception as e:
                self.warn(f'preflight token refresh failed: {type(e).__name__}')
        try:
            st = self.obs.stream_status()
            chk['obs_reachable'] = True
            chk['obs_idle'] = not st.get('outputActive')
            ms = self.obs.input_settings(c['media_source'])
            chk['media_is_tape'] = bool(r['video_resolved']) and ms.get('local_file') == (r.get('video_obs') or r['video_resolved'])
            tx = self.obs.input_settings(c['text_source']).get('text') or ''
            chk['scroll_text_ok'] = tx.strip() == r['scroll_text'].strip()
            im = self.obs.input_settings(c['image_source']).get('file') or ''
            chk['cover_ok'] = bool(r['cover_resolved']) and im == (r.get('cover_obs') or r['cover_resolved'])
            chk['server_restream'] = 'restream.io' in (self.obs.stream_server() or '')
        except Exception as e:
            chk['obs_reachable'] = f'{type(e).__name__}'
        if r.get('obs_target', catalog.host_kind()) == catalog.host_kind() and not catalog.obs_is_remote():
            chk['video_exists'] = bool(r['video_resolved']) and os.path.isfile(r['video_resolved'])
            chk['cover_exists'] = bool(r['cover_resolved']) and os.path.isfile(r['cover_resolved'])
        else:   # OBS on another machine: the file is checked by OBS itself (media duration readback at VDO)
            chk['video_exists'] = True; chk['cover_exists'] = True
            chk['remote_obs_paths'] = {'video': r.get('video_obs'), 'cover': r.get('cover_obs')}
            rc = self.reach_check(r, 'preflight', reuse_s=900)
            if rc is not None:
                for k in ('video', 'cover'):
                    st = (rc.get(k) or {}).get('status')
                    if st == 'ok':
                        chk[k + '_reach_obs'] = True
                    elif st == 'fail':
                        chk[k + '_reach_obs'] = False
                    elif r.get(k + '_resolved'):
                        chk.setdefault('reach_unknown', []).append(k)
                if not rc.get('ok'):
                    r.setdefault('warnings', []).append(rc['th'])
        try:
            ch = self.poll_channels(force=True)
            chk['channels_all_off'] = bool(ch) and all(v['active'] is False for v in ch.values())
            chk['restream_api'] = True
        except Exception as e:
            chk['restream_api'] = type(e).__name__
        if self.chan_err:
            chk['restream_api'] = self.chan_err
        chk['token'] = {k: v for k, v in self.rs.info().items() if k in ('saved_by', 'access_fp', 'access_remaining_s')}
        chk['locations'] = [{k: d.get(k) for k in ('label', 'exists', 'free_gb', 'used_pct')} for d in catalog.location_space()]
        chk['warnings'] = r.get('warnings', [])
        fails = [k for k, v in chk.items() if v is not True and k not in ('token', 'locations', 'warnings', 'remote_obs_paths', 'reach_unknown')]
        return chk, fails

    def do_preflight(self):
        if time.time() > self.night['T']:
            return 'skipped'
        chk, fails = self.preflight_check()
        self.step('preflight')['result'] = {'checks': chk, 'fails': fails}
        self.ev(f'preflight fails={fails}')
        self.nt.send('preflight', self.night['code'], ok=not fails, fails=fails, checks=chk, dry_run=self.dry(),
                     status=self.public_status(brief=True))
        return 'done'

    def do_baseline(self):
        try:
            ch = self.poll_channels(force=True)
            self.night['baseline'] = {k: v.get('event_url') for k, v in ch.items()}
        except Exception:
            pass
        return 'done'

    def do_startstream(self):
        n, c = self.night, self.cfg['obs']
        st = self.obs.stream_status()
        if st.get('outputActive'):
            self.ev('startstream: stream already active -> done (no second StartStream)')
            return 'done'
        if self._late('startstream', self.tm['start_late_limit_s']):
            self.warn('startstream: more than late limit after T; NOT starting automatically')
            self.nt.send('error', n['code'], error='start_missed', message='StartStream window missed (engine was down?)',
                         status=self.public_status(brief=True))
            n['status'] = 'missed'
            return 'missed'
        if self.dry():
            self.ev(f"DRY-RUN: would SetCurrentProgramScene '{c['scene_image']}' + StartStream")
            n['status'] = 'live(dry)'
            return 'done'
        self.obs.set_scene(c['scene_image'])
        self.obs.start_stream()
        time.sleep(2)
        st = self.obs.stream_status()
        self.ev(f'StartStream -> {st}')
        if not st.get('outputActive'):
            time.sleep(3)
            st = self.obs.stream_status()
        n['status'] = 'live'
        return 'done' if st.get('outputActive') else 'retry'

    def _channels_on(self):
        res = {}
        if self._end_phase():
            self.warn('channels_on: end phase reached -> not turning ON')
            return True
        if not self.dry():
            self._ensure_token('channels_on')
        for name, cid in self.cfg['restream']['channels'].items():
            if self.dry():
                res[str(cid)] = 'DRY would PATCH active=true'
                continue
            for i in range(3):
                try:
                    self.rs.set_active(cid, True); break
                except AuthStale:
                    raise
                except Exception as e:
                    self.warn(f'PATCH on {cid} try {i+1}: {type(e).__name__}'); time.sleep(1)
        ch = self.poll_channels(force=True)
        rb = {k: v.get('active') for k, v in ch.items()}
        self.step('channels_on')['readback'] = rb
        self.ev(f'channels ON readback {rb}')
        if not self.dry():
            try:
                self.verify_titles('channels_on')
            except AuthStale:
                raise
            except Exception as e:
                self.warn(f'title verify failed {type(e).__name__}')
        return self.dry() or (rb and all(rb.values()))

    def verify_titles(self, s):
        """Read back channel-meta (3 channels) and the show event; re-PATCH any title/description that is not
        the night's (seen 26 Nov 11:31: channel-meta title was an OLD RERUN title at go-live although set at T-30)."""
        n = self.night
        r = n['resolved']
        out = {}
        for name, cid in self.cfg['restream']['channels'].items():
            m = self.rs.channel_meta(cid)
            if (m.get('title') or '') != r['title'] or (m.get('description') or '') != r['description']:
                self.warn(f"{s}: channel-meta {name} title was {(m.get('title') or '')[:40]!r} -> re-PATCH")
                self.rs.set_channel_meta(cid, r['title'], r['description'])
                m = self.rs.channel_meta(cid)
            out[name] = (m.get('title') or '')[:60]
        eid = n.get('event_id') or n.get('patched_event_id')
        if eid:
            e = self.rs.event(eid) or {}
            if e and (e.get('title') or '') != r['title']:
                self.warn(f"{s}: event {eid} title was {(e.get('title') or '')[:40]!r} -> re-PATCH (existing event only)")
                self.rs.patch_event(eid, r['title'], r['description'])
                e = self.rs.event(eid) or {}
            out['event'] = (e.get('title') or '')[:60]
        ok = all(v == r['title'][:60] for v in out.values())
        n.setdefault('title_checks', []).append({'at': iso(), 'step': s, 'ok': ok, 'readback': out})
        self.ev(f'titles readback ({s}) ok={ok} {out}')
        return ok

    def do_channels_on(self):
        n = self.night
        s = self.step('channels_on')
        try:
            e = self.rs.in_progress_event()
        except AuthStale:
            raise
        except Exception as x:   # network/API error: keep polling, but still force ON at T+1:30
            self._warn_throttled('channels_on', f'in-progress read failed {type(x).__name__}')
            e = None
        if e:
            if not n.get('signal_at'):
                n['signal_at'] = iso(); n['event_id'] = e.get('id')
                n['event_title'] = e.get('title')
                want = n['resolved']['title']
                ok = (e.get('title') or '') == want
                same = (e.get('id') == n.get('patched_event_id')) if n.get('patched_event_id') else None
                n['event_check'] = {'id': e.get('id'), 'title': e.get('title'), 'title_ok': ok, 'same_as_patched_upcoming': same}
                self.ev(f"SIGNAL in-progress event {e.get('id')} title_ok={ok} same_as_patched_upcoming={same} title={(e.get('title') or '')[:40]!r}")
                if not ok and not self.dry():
                    try:   # edits the EXISTING in-progress event of our show; never creates one
                        self._ensure_token('channels_on')
                        self.rs.patch_event(e['id'], want, n['resolved']['description'])
                        rb = (self.rs.event(e['id']) or {}).get('title')
                        n['event_check']['fixed_title'] = rb
                        self.ev(f'in-progress event title fixed -> readback {(rb or "")[:40]!r}')
                    except AuthStale:
                        raise
                    except Exception as x:
                        self.warn(f'event title fix failed {type(x).__name__}')
            return 'done' if self._channels_on() else 'retry'
        if time.time() - s['due'] >= self.tm['force_on_after_s']:
            if not s.get('forced'):
                s['forced'] = True
                self.warn('no Restream signal by T+1:30; turning channels ON anyway')
            return 'done' if self._channels_on() else 'retry'
        return 'retry'

    def _collect(self):
        n = self.night
        links = dict(n.get('links') or {})
        chs = {str(v) for v in self.cfg['restream']['channels'].values()}
        ev = None
        if n.get('event_id'):
            try:
                ev = self.rs.event(n['event_id'])
            except Exception:
                ev = None
        if not ev:
            ev = self.rs.in_progress_event()
            if ev and not n.get('event_id'):
                n['event_id'] = ev.get('id')
        for d in (ev or {}).get('destinations') or []:
            c, u = str(d.get('channelId')), d.get('externalUrl')
            if c in chs and u and not links.get(c):
                links[c] = u
        for c in chs:
            if not links.get(c):
                u = (self.rs.channel(int(c)) or {}).get('event_url')
                if u and u != (n.get('baseline') or {}).get(c) and ('watch?v=' in u or '/videos/' in u or 'youtu.be/' in u):
                    links[c] = u
        n['links'] = links
        return links

    def write_share(self, final):
        n = self.night
        txt = catalog.render_share(n['resolved'], n['links'], chan=self.cfg['restream']['channels'])
        n['share_text'] = txt
        p = common.DATA / f"share_{n['code']}.txt"
        atomic_write(p, txt)
        miss = [k for k, v in self.cfg['restream']['channels'].items() if not n['links'].get(str(v))]
        n['links_missing'] = miss
        self.save()
        return txt, miss

    def do_links(self):
        n = self.night
        s = self.step('links')
        try:
            links = self._collect()
        except AuthStale:
            raise
        except Exception as x:
            self._warn_throttled('links', f'links read failed {type(x).__name__}')
            links = dict(n.get('links') or {})
        chs = [str(v) for v in self.cfg['restream']['channels'].values()]
        if all(links.get(c) for c in chs):
            if not self.dry():
                try:
                    self.verify_titles('links')
                except AuthStale:
                    raise
                except Exception as e:
                    self.warn(f'title verify failed {type(e).__name__}')
            txt, miss = self.write_share(True)
            n['links_ready_at'] = iso()
            self.ev('LINKS READY -> share text written, notifying RERUN Bot')
            self.nt.send('share_ready', n['code'], share_text=txt, links=links, dry_run=self.dry(),
                         status=self.public_status(brief=True))
            return 'done'
        el = time.time() - n['T']
        if el >= self.tm['share_partial_after_s'] and not s.get('partial_sent'):
            s['partial_sent'] = True
            txt, miss = self.write_share(False)
            self.nt.send('share_partial', n['code'], share_text=txt, links=links, missing=miss, dry_run=self.dry(),
                         status=self.public_status(brief=True))
        if el >= self.tm['links_giveup_after_s']:
            txt, miss = self.write_share(False)
            self.warn(f'links: gave up at T+10, missing {miss}')
            self.nt.send('error', n['code'], error='links_missing', missing=miss, share_text=txt, links=links,
                         status=self.public_status(brief=True))
            return 'missed'
        return 'retry'

    def _tape_duration(self):
        n = self.night
        h, m = catalog.length_hm_from(n['resolved'].get('length_hm') or '')
        if h is not None or m is not None:
            return ((h or 0) * 60 + (m or 0)) * 60
        return 3600

    def do_vdo(self):
        n, c = self.night, self.cfg['obs']
        if self._late('vdo', self.tm['start_late_limit_s']) and (self.obs.current_scene() != c['scene_vdo']):
            self.warn('vdo: more than late limit after T+5; not switching automatically')
            self.nt.send('error', n['code'], error='vdo_missed', status=self.public_status(brief=True))
            return 'missed'
        if self.dry():
            self.ev(f"DRY-RUN: would SetCurrentProgramScene '{c['scene_vdo']}' and verify media PLAYING")
            dur, cur = None, 0
            try:
                ms = self.obs.media_status()
                ls = self.obs.input_settings(c['media_source']).get('local_file')
                if ls == (n['resolved'].get('video_obs') or n['resolved']['video_resolved']) and ms.get('mediaDuration'):
                    dur = ms['mediaDuration'] / 1000.0
                    if ms.get('mediaState') == 'OBS_MEDIA_STATE_PLAYING':
                        cur = (ms.get('mediaCursor') or 0) / 1000.0   # shadowing a real live: use the real cursor
            except Exception:
                pass
            dur = dur or catalog.media_duration_s(n['resolved']['video_resolved'] or '') or self._tape_duration()
            if n.get('play_limit_s'):
                dur = min(dur, float(n['play_limit_s']))
            n['t_end'] = time.time() - cur + dur
            n['t_end_source'] = 'dry-run from OBS media cursor' if cur else 'dry-run estimate'
            self.ev(f"DRY t_end estimate {hms(n['t_end'])} (duration {dur:.0f}s)")
            return 'done'
        self.obs.set_scene(c['scene_vdo'])
        self.ev('scene VDO')
        ok, b = False, {}
        for attempt in range(3):
            time.sleep(8 if attempt == 0 else 3)
            a = self.obs.media_status(); time.sleep(2); b = self.obs.media_status()
            self.ev(f'media {b}')
            if b.get('mediaState') == 'OBS_MEDIA_STATE_PLAYING' and (b.get('mediaDuration') or 0) > 4000 and (b.get('mediaCursor') or 0) > (a.get('mediaCursor') or 0):
                ok = True; break
            self.warn(f'MEDIA PROBLEM attempt {attempt}; reloading file')
            p = self.obs.input_settings(c['media_source']).get('local_file')
            self.obs.set_input(c['media_source'], {'local_file': ''}); time.sleep(1)
            self.obs.set_input(c['media_source'], {'local_file': p}); time.sleep(1)
            self.obs.media_restart()
        dur = (b.get('mediaDuration') or self._tape_duration() * 1000) / 1000.0
        if n.get('play_limit_s'):
            dur = min(dur, float(n['play_limit_s']))
            self.ev(f"play limit {n['play_limit_s']}s -> VDO 'end' = VDO start + {dur:.0f}s")
        n['t_end'] = time.time() - (b.get('mediaCursor') or 0) / 1000.0 + dur
        n['t_end_source'] = 'OBS media' if ok else 'fallback duration'
        n['vdo_ok'] = ok
        self.ev(f"VDO {'OK' if ok else 'FAILED'} end est {hms(n['t_end'])}")
        if not ok:
            self.nt.send('error', n['code'], error='vdo_not_playing', status=self.public_status(brief=True))
        return 'done'

    def do_vdo_end(self):
        n, c = self.night, self.cfg['obs']
        if self.dry():
            self.ev(f"DRY-RUN: would switch to '{c['scene_image']}' at video end")
            return 'done'
        try:
            m = self.obs.media_status()
        except Exception:
            m = {}
        limited = bool(n.get('play_limit_s')) and time.time() >= n['t_end']
        if not (limited or m.get('mediaState') == 'OBS_MEDIA_STATE_ENDED' or (m.get('mediaCursor') or 0) >= (m.get('mediaDuration') or 1e12) - 300
                or time.time() >= n['t_end'] + 2):
            return 'retry'
        self.obs.set_scene(c['scene_image'])
        self.ev(f"video end {m}; scene {c['scene_image']} (hold {self.tm['hold_s']}s)")
        return 'done'

    def _all_off(self, ch):
        return bool(ch) and all(v.get('active') is False for v in ch.values())

    def do_channels_off(self):
        ch = self.poll_channels(force=True)
        if self.dry() and self.chan_err:
            self.ev(f'DRY-RUN: would PATCH active=false (channel status unreadable: {self.chan_err})')
            return 'done'
        if self.chan_err and 'AUTH_STALE' in self.chan_err:
            raise AuthStale(self.chan_err)
        if self._all_off(ch):
            self.ev('channels_off: all 3 confirmed OFF')
            return 'done'
        if self.dry():
            cur = {k: v.get('active') for k, v in ch.items()}
            self.ev(f'DRY-RUN: would PATCH active=false; current {cur}')
            return 'done'
        self._ensure_token('channels_off')
        for name, cid in self.cfg['restream']['channels'].items():
            try:
                self.rs.set_active(cid, False)
            except AuthStale:
                raise
            except Exception as e:
                self.warn(f'PATCH off {cid}: {type(e).__name__}')
        time.sleep(1)
        ch = self.poll_channels(force=True)
        rb = {k: v.get('active') for k, v in ch.items()}
        self.ev(f'channels OFF readback {rb}')
        return 'done' if self._all_off(ch) else 'retry'

    def do_stopstream(self):
        n = self.night
        if not self.step('channels_off')['done']:
            return 'retry'
        st = self.obs.stream_status()
        self.ev(f'before StopStream {st}')
        if self.dry():
            self.ev('DRY-RUN: would StopStream (channels confirmed OFF)')
        elif st.get('outputActive'):
            self.obs.stop_stream()
            time.sleep(3)
            self.ev(f'after StopStream {self.obs.stream_status()}')
        self.step('stopstream')['at_ts'] = time.time()
        n['status'] = 'ending'
        return 'done'

    def do_recheck(self):
        ch = self.poll_channels(force=True)
        if self.dry() and (self.chan_err or not ch):
            self.ev(f'DRY-RUN: recheck skipped (channel status unreadable: {self.chan_err})')
            return 'done'
        if self._all_off(ch):
            self.ev('recheck: all 3 still OFF')
            return 'done'
        if self.chan_err and 'AUTH_STALE' in self.chan_err:
            raise AuthStale(self.chan_err)
        st = self.step('recheck')
        on = [k for k, v in ch.items() if v.get('active') is not False]
        st['flip_backs'] = st.get('flip_backs', 0) + 1
        self.warn(f'recheck: channel(s) not OFF {on} (check #{st["flip_backs"]}); turning OFF again')
        if self.dry():
            return 'done'
        if st['flip_backs'] > 12:
            self.nt.send('error', self.night['code'], error='recheck_flip_back', channels=on,
                         message='Channels keep turning back ON after the live; check Restream now.', status=self.public_status(brief=True))
            return 'missed'
        self._ensure_token('recheck')
        for cid in on:
            try:
                self.rs.set_active(int(cid), False)
            except AuthStale:
                raise
            except Exception as e:
                self.warn(f'recheck PATCH off {cid}: {type(e).__name__}')
        time.sleep(1)
        ch = self.poll_channels(force=True)
        self.ev(f"recheck OFF readback {({k: v.get('active') for k, v in ch.items()})}; confirming again in 5 s")
        return 'retry'   # done only after a clean all-OFF read on a later attempt

    def do_finish(self):
        n = self.night
        c = self.cfg['obs']
        if n.get('restore_obs') and not self.dry():
            try:
                self.ev(f"restore OBS sources: {self.obs_restore()}")
            except Exception as e:
                self.warn(f'restore OBS failed: {type(e).__name__} {e}')
        if not self.dry() and c.get('quit_at_end'):
            from obsws import quit_obs
            try:
                if hasattr(self.obs, 'ensure'):
                    self.obs.ensure('quit OBS')
                self.obs.close()
                self.ev(f'quit OBS rc={quit_obs()} (never shut down the computer)')
            except Exception as e:
                self.warn(f'quit OBS skipped: {str(e)[:200]}')
        n['status'] = 'done'
        n['finished_at'] = iso()
        tl = {s: n['steps'][s].get('at') for s in self._steps_order(n)}
        self.save()
        self.nt.send('ended', n['code'], share_text=n.get('share_text', ''), links=n.get('links', {}),
                     timeline=tl, warnings=n.get('warnings', []), channels=self.chan, dry_run=self.dry(),
                     status=self.public_status(brief=True))
        self.ev(f"NIGHT {n['code']} DONE")
        self.save()
        self.armed_logged.clear(); self.next_try.clear(); self.auth_fail_since = None
        self.rs.allow_last_resort = False
        self._load_next_pending = True   # loaded by the loop AFTER this step is marked done on THIS night
        return 'done'

    def obs_restore(self):
        n = self.night
        bk = read_json(self.ndir(n['code']) / 'obs_backup.json')
        if not bk:
            return 'no backup'
        if self.obs.stream_status().get('outputActive'):
            return 'refused: stream active'
        res = {}
        for name, sets in bk['inputs'].items():
            sets = {k: v for k, v in sets.items() if v is not None}
            res[name] = 'ok' if (self.dry() or self.obs.set_input(name, sets)) else 'readback mismatch'
        return res

    # ------------------------------------------------------------ manual actions (run in engine thread)
    def start_now(self, real=False, lead_s=90):
        """GUI 'Start now': move the loaded night's T to now+lead_s and arm it (real only if global dry-run is off
        and the 'real' box is ticked). OBS setup, texts, preflight run at once; StartStream at T."""
        import datetime
        n = self.night
        if not n:
            return {'ok': False, 'error': 'no night loaded (add one in the plan first)'}
        if self.started(n) or n.get('status') in ('done', 'cancelled'):
            return {'ok': False, 'error': f"night {n['code']} already started/finished"}
        try:
            if self.obs.stream_status().get('outputActive'):
                return {'ok': False, 'error': 'OBS is already streaming'}
        except Exception:
            pass   # OBS not running: obs_setup will launch it
        if real and not self.cfg.get('global_dry_run', True):
            ref = self.obs_write_refusal('start_now')
            if ref:
                self.ev(f"START NOW REFUSED: {ref['error_th']}")
                return ref
        T = time.time() + int(lead_s)
        d = datetime.datetime.fromtimestamp(T, common.BKK)
        rows = catalog.load_plan()
        for r in rows:
            if (r.get('code') or catalog.be_code(r['date'])) == n['code']:
                r['date'] = d.date().isoformat(); r['start'] = d.strftime('%H:%M:%S')
        catalog.save_plan(rows)
        n['T'] = T; n['T_iso'] = iso(T); n['start'] = d.strftime('%H:%M:%S'); n['date'] = d.date().isoformat()
        self.compute_dues(n)
        n['dry_run'] = not (real and not self.cfg.get('global_dry_run', True))
        n['armed'] = True
        n['status'] = 'armed'
        self.armed_logged.clear(); self.next_try.clear()
        self.ev(f"START NOW: night {n['code']} T={n['start']} dry_run={self.dry()}")
        self.save()
        return {'ok': True, 'code': n['code'], 'T': n['T_iso'], 'dry_run': self.dry()}

    def submit(self, fn, *args, timeout=120):
        box = {'event': threading.Event(), 'result': None}
        self.actions.put((fn, args, box))
        box['event'].wait(timeout)
        return box['result'] if box['event'].is_set() else {'ok': False, 'error': 'timeout (engine busy)'}

    def manual(self, name, real=False):
        n = self.night
        if not n:
            return {'ok': False, 'error': 'no night loaded'}
        saved = n.get('dry_run', True)
        if real and not self.cfg.get('global_dry_run', True):
            n['dry_run'] = False
        try:
            if not self.dry() and name in self.OBS_WRITE_ACTIONS:
                ref = self.obs_write_refusal(name)
                if ref:
                    self.ev(f"MANUAL {name} REFUSED: {ref['error_th']}")
                    return ref
            self.ev(f'MANUAL {name} dry_run={self.dry()}')
            if name == 'channels_on':
                return {'ok': bool(self._channels_on()), 'readback': self.step('channels_on').get('readback')}
            if name == 'channels_off':
                r = self.do_channels_off()
                return {'ok': r == 'done', 'channels': self.chan}
            if name == 'collect_links':
                links = self._collect()
                txt, miss = self.write_share(False)
                if not miss:
                    self.nt.send('share_ready', n['code'], share_text=txt, links=links, manual=True, dry_run=self.dry(),
                                 status=self.public_status(brief=True))
                return {'ok': not miss, 'links': links, 'missing': miss, 'share_text': txt}
            if name == 'stop':   # safe stop: channels OFF confirmed first, then StopStream
                for _ in range(10):
                    if self.do_channels_off() == 'done':
                        break
                    time.sleep(3)
                else:
                    return {'ok': False, 'error': 'channels not confirmed OFF; StopStream refused'}
                if not self.dry():
                    self.obs.stop_stream()
                return {'ok': True, 'stream': self.obs.stream_status() if not self.sim else None}
            if name == 'preflight':
                chk, fails = self.preflight_check()
                return {'ok': not fails, 'fails': fails, 'checks': chk}
            if name == 'obs_setup':
                if time.time() > n['T'] and self.obs.stream_status().get('outputActive'):
                    return {'ok': False, 'error': 'stream active; refusing'}
                s = self.step('obs_setup')
                r = self.do_obs_setup()
                return {'ok': r == 'done', 'result': s.get('result')}
            if name in ('screenshot', 'screenshot_image'):
                sc = self.cfg['obs']['scene_vdo'] if name == 'screenshot' else self.cfg['obs']['scene_image']
                p = self.ndir(n['code']) / f"obs_{'vdo' if name == 'screenshot' else 'image'}_{int(time.time())}.png"
                return {'ok': True, 'path': self.obs.screenshot(sc, p, 1280)}
            if name == 'obs_restore':
                return {'ok': True, 'result': self.obs_restore()}
            if name == 'token_refresh':
                if not self.active_role():
                    return {'ok': False, 'error': 'standby host: refresh only on the active host'}
                before = self.rs.info().get('access_fp')
                try:
                    res = self.rs.refresh(reason='manual (GUI/API)', force=True)
                except Exception as e:
                    res = f'failed: {type(e).__name__} {str(e)[:120]}'
                i = self.rs.info(probe=True)
                self.ev(f'MANUAL token_refresh: {res}; fp {before} -> {i.get("access_fp")} works={i.get("access_works")}')
                out = {k: i.get(k) for k in ('saved_at', 'saved_by', 'access_fp', 'refresh_fp', 'access_expires_at', 'access_remaining_s', 'access_works')}
                out['access_expires_iso'] = iso(i['access_expires_at']) if i.get('access_expires_at') else None
                out['previous_access_fp'] = before
                if not self.rs.is_refresher():
                    out['note'] = 'this host is not the configured refresher: copy this tokens.json to the box now (other copies are revoked)'
                return {'ok': i.get('access_works') is True, 'result': res, 'token': out}
            if name == 'notify_test':
                return {'ok': True, 'delivery_id': self.nt.send('test', n['code'], message='test from RERUN app',
                                                                 status=self.public_status(brief=True))}
            return {'ok': False, 'error': 'unknown action'}
        finally:
            n['dry_run'] = saved
            self.save()
