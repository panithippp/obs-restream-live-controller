# RERUN controller (Mac/Windows) — design, tests, cutover
Written 25 Nov 2026 (Asia/Bangkok). Source: `./` (box). Installed copy: Mac `~/GrokOBS/app/code/`.
Function list + GitHub research: `FUNCTIONS.md`.

## 1. Why
Time-critical work partly ran on the box, which pauses/restarts (24 Nov restart 17:44 broke off.sh; 25 Nov the box froze 20:53:46–21:04:42 so channels went ON at 21:04:49 and links were 10 min late). The Mac never missed (StartStream 20:55:00, VDO 21:00:00). So ONE program on the streaming host does the whole night on its own wall clock; the box (RERUN Bot) only prepares, watches, and relays messages.

## 2. Layout
```
~/GrokOBS/app/                 (Windows: %USERPROFILE%\GrokOBS\app\)   data dir, chmod 700
  code/            rerun_app.py engine.py server.py gui.html obsws.py restream.py catalog.py notify.py common.py sim.py
  config.json      host_name, host_role (active|standby), token_refresher, global_dry_run, obs{...}, restream{...}, timing{...}, api{...}
  plan.csv         nights (date,start,code,tape_code,title,description,scroll_text,cover,video,enabled,dry_run,note)
  templates.json   text templates + proofreading fixes
  video_locations.csv   priority,label,path,host,kind,enabled,note
  stream_list.xlsx      tape catalog (copy of stream_list.xlsx; .csv also accepted)
  api_key (0600)   webhook_url (0600)   webhook_secret (0600)
  nights/<code>/state.json   checkpoints, events, links, share text
  share_<code>.txt  heartbeat.json  engine.log  outbox/  outbox_sent/  engine.lock
~/GrokOBS/.restream/tokens.json (0600, shared with channels_off.py; same tokens.json.lock)
```
Pure Python 3 stdlib (macOS /usr/bin/python3 3.9.6 compiles clean; Windows python.org 3.8+). Paths via pathlib; OBS scene/source names, port, password file, launch command all in config (Windows OBS here used port 4456).

## 3. Engine (engine.py)
One thread, wall-clock loop: wake every 0.25 s; status tick every 5 s (OBS stream/scene/media, channels every 30 s near the live, 5 min idle); a step due within 3 ticks is ARMed (logged, OBS pre-connected), then fired the moment it is due. Every step's due time + done/status/attempts/at is written atomically to `nights/<code>/state.json` after each change. Restart = `load_current()` → resume: done steps never repeat; overdue steps fire immediately — go-live steps only inside their window (StartStream refused after T+15 min and reported; obs_setup/text/preflight skipped after T), end steps always.

Timeline (T = 20:55 or 20:25; all offsets in config.timing):
| step | due | action (dry-run = read-only + "would …" log) |
|---|---|---|
| token_pre | T−35m | refresher: refresh if <65 min left; probe access; `error` webhook if broken |
| obs_setup | T−30m | Media Source=tape, Text=scroll+15 spaces, Image=cover, readback; refuses while streaming |
| restream_text | T−30m | channel-meta ×3 + the single upcoming show event (never creates events) |
| preflight | T−10m | full check, `preflight` webhook |
| baseline | T−60s | remember stale event_url values |
| startstream | T | scene IMAGE with Audio + StartStream (skip if already active) |
| channels_on | T → | poll in-progress show event every 3 s; on signal PATCH ×3 + readback; force at T+1:30 |
| links | after channels_on | externalUrl / new event_url → share_<code>.txt → `share_ready`; partial T+3:30; give up T+10 |
| vdo | T+5m | scene VDO, verify PLAYING (reload ≤3), t_end = now − cursor + duration |
| token_end | end−20m | refresher refresh so token covers the end |
| vdo_end | end | media ENDED/cursor≥dur/t_end+2 → IMAGE with Audio |
| channels_off | end+3m | PATCH off ×3, readback, retry every 5 s until ALL OFF |
| stopstream | end+5m | only if channels_off done (else waits) |
| recheck | stop+60s | flip-back check, turn off again |
| finish | +5s | quit OBS (config), `ended` webhook, load+arm next enabled night |

Safety: `global_dry_run` (config) OR night `dry_run` ⇒ no StartStream/StopStream/SetScene/SetInputSettings/PATCH, no last-resort refresh. `host_role != active` ⇒ no steps at all (status only). Single instance via `engine.lock`. Never shuts down a computer; only `quit app "OBS"` (Windows `taskkill /IM obs64.exe`) if `obs.quit_at_end`.

## 4. Plan, templates, catalog, locations
* plan.csv rows: filled fields win; empty title/description/scroll_text are rendered from templates + catalog row of `tape_code`; empty video/cover are searched in video_locations.csv by `RERUN<tape_code>*` (priority order, host filter mac/windows/any, kind video/cover). Duplicates with different sizes and missing files become warnings (GUI, preflight, webhook). Free space per location shown.
* Templates seeded from tonight's real texts and verified byte-identical: 691125 title/description/scroll text/share text and 691124 title/description reproduce exactly. Proofreading `fixes`: ชัวโมง→ชั่วโมง, เทปบันทึกป การสอน→เทปบันทึก การสอน; warning on double spaces.
* `desc_extra` template is empty: the open question "add YouTube ช่องที่สอง line to the description" becomes a one-field change.
* Seeded plan (all `enabled=0`, `dry_run=1`): 2026-11-26 691126 tape 690327, 2026-11-30 691130 tape 690626, 2026-12-01 691201 tape 690717 — videos and covers all found on `/Volumes/VDO RERUN`.

## 5. API (127.0.0.1:8765; header `X-API-Key: <~/GrokOBS/app/api_key>`)
GET `/health` (no key) · GET `/` GUI (key injected only for loopback) · GET `/status` · GET `/share[?code=&format=json]` · GET `/night` · POST `/night` (= upsert plan row) · GET/POST `/plan` (row or `{rows:[…]}`) · DELETE `/plan?code=` (refused while live) · GET/POST `/plan.csv` (import backs up old) · GET `/plan/preview?code=` · POST `/arm` `{code?, dry_run?}` · POST `/disarm` · POST `/action/{channels_on|channels_off|collect_links|stop|preflight|obs_setup|screenshot|token_refresh|notify_test}` `{real?:true}` (real only when global_dry_run=false) · GET/POST `/templates` · GET/POST `/locations`, `/locations.csv`, GET `/locations/find?tape=` · GET `/token[?probe=1]` (fingerprints only) · GET/POST `/config` (host_role change needs `"confirm":"SWAP"`) · GET `/log?n=`.
Examples (Mac shell): `K=$(cat ~/GrokOBS/app/api_key); curl -s -H "X-API-Key: $K" http://127.0.0.1:8765/status`.

## 6. GUI
Open `http://127.0.0.1:8765/` in Safari on the Mac (or any browser; on LAN set `api.lan=true` and type the key once). Thai tabs: คืนนี้ (night setup, live OBS/channels/token, checkpoint timeline, share text + คัดลอก button, manual buttons with "ทำจริง" checkbox), แผนล่วงหน้า (plan table, edit form, preview, CSV import/export, delete), ที่เก็บวิดีโอ (editable table, free space, search), แม่แบบข้อความ, ตั้งค่า (role, token fingerprints, webhook status, log).

## 7. Webhook to RERUN Bot (notify.py)
`POST <~/GrokOBS/app/webhook_url>` (file 0600, currently EMPTY → messages queue in outbox/ and are retried 10 s…10 min for ~6 h, then `.failed`; share text is always also in `share_<code>.txt`).
Headers: `Content-Type: application/json; charset=utf-8`, `X-Rerun-Event`, `X-Rerun-Code`, `X-Rerun-Host`, `X-Rerun-Delivery` (uuid), `X-Rerun-Timestamp` (unix s), `X-Signature: sha256=<hex HMAC-SHA256(webhook_secret, X-Rerun-Timestamp + "." + raw_body)>` (only when webhook_secret is non-empty).
Body (compact JSON, UTF-8, sorted keys): `{event, code, host, ts, delivery_id, …}`; `share_ready`/`share_partial`: `share_text, links{channelId:url}, missing?, dry_run, status`; `ended`: `share_text, links, timeline{step:iso}, warnings, channels, dry_run, status`; `error`: `error` (restream_auth_stale|restream_auth|start_missed|vdo_missed|vdo_not_playing|links_missing), `message`, `status`; `preflight`: `ok, fails[], checks{}`; `armed`; `test`. Receiver should verify signature, reject timestamps older than 10 min, de-duplicate by delivery_id.
Needed from the parent: the routine webhook URL (write to `~/GrokOBS/app/webhook_url`) and the shared secret (to `webhook_secret`), both chmod 600.

## 10. Services
* macOS: `install_mac.sh` → `~/Library/LaunchAgents/com.grokobs.rerun-app.plist` (RunAtLoad, KeepAlive, ThrottleInterval 10, logs launchd.out/err), `/usr/bin/python3 -u code/rerun_app.py --data ~/GrokOBS/app run`. Uninstall: `install_mac.sh --uninstall` (keeps data).
* Windows: `install_windows.ps1` → Task Scheduler "RERUN App" at logon, RestartCount 999 / 1 min, no time limit, runs `pythonw rerun_app.py supervise` (supervisor restarts the engine; single-instance lock); user-only ACL on the data folder.

## 11. Tests (evidence in `tests/evidence/`)
1. **Templates** (box): rendered 691125 title/description/scroll/share and 691124 title/description are byte-identical to the real files.
2. **Sim full night, REAL code path (non-dry) + two kill -9 restarts** (`sim1_*`, `rr_sim_run{1,2,3}.out`): killed after channels ON (21:38:14) → restart resumed with links; killed after vdo_end, during the 3-min hold (21:39:13) → restarted 21:39:30 after both channels_off and stopstream were overdue → fired channels_off first (all OFF readback) then StopStream. Call log: StartStream 1, StopStream 1, VDO switch 1, channel PATCH on 3 / off 3 (no repeats, no skips). Webhooks preflight/share_ready/ended/armed all received with valid HMAC; next night auto-loaded+armed.
3. **Sim 401 at the end** (`sim2_*`): Restream 401 from end+3 for 30 s → `error` webhook; StopStream waited (due 21:42:03, fired 21:42:23) until channels were confirmed OFF → exactly 1 StopStream.
4. **Regression after fixes** (`sim3_regression.out`): full night incl. a restart while vdo_end was ARMed.
5. **Windows paths** (`windows_paths.txt`): USERPROFILE data dir, APPDATA OBS password path, host filter `windows`, atomic write, msvcrt lock path (2nd process denied while held, granted after release).
6. **Mac shadow dry-run of tonight's real live** (read-only OBS, no token use before 22:35): `/usr/bin/python3` 3.9 compile OK; engine armed at 21:44 mid-live → StartStream not repeated ("stream already active"), VDO step computed end 22:20:41 from the real media cursor (real script: 22:20:42), end steps scheduled 22:23:41 / 22:25:41; SIGTERM+restart resumed without repeats; GUI 200, /status without key 401. Results of the end steps and the Restream read-only test after 22:35 are appended in §13.

## 15. Stream templates, scenes, schedules, startup (v2, 26 Nov 2026)
- **Two engines.**
  - Template `rerun` has `engine: builtin`. It runs on the proven STEPS checkpoint engine, unchanged. Its JSON (app/stream_templates/rerun.json) documents the same timeline; sim H checks that every offset equals Engine.compute_dues with the default timing.
  - Any other template (`engine: flow`) runs on flow.FlowRunner inside Engine.loop_once. It uses the same lock, dry-run rules, notifier, checkpoints and state.json, so a restart resumes it.
- **Triggers.** A step's trigger is one of `{"T":s}`, `{"after":id,"offset":s}` or `{"end":s}`. The end time is set when a `switch_scene` with `start_media` starts the video (media duration minus cursor, capped by `play_limit_s`).
- **Runtime guards.**
  - `stop_stream` waits until every `channels_off` step is confirmed.
  - `channels_on` and `collect_links` are skipped once OFF has started.
  - Go-live steps later than `start_late_limit_s` are marked missed.
  - AuthStale goes through `engine.on_auth_stale`.
  - `restore_obs` uses obs_backup.json from `backup_obs`.
- **Validation (save is refused on errors).**
  - stop without, or before, channels_off.
  - on without off; off before on; stop before start.
  - Bad or self `after` references, and unresolved steps.
  - create_event.
- **Scenes.** Stored in DATA/scenes.json and applied with obs-websocket: GetSceneList, GetInputList, CreateScene, CreateInput (kind per OBS OS: text_gdiplus_v3 on Windows, text_ft2_source_v2 on Mac), SetInputSettings, CreateSceneItem, SetSceneItemTransform. It is idempotent and never deletes. A real apply needs global_dry_run off and no live run.
- **Schedules.** Stored in DATA/schedules.json and expanded for 14 days into plan-like rows (code `<id>-<BEyymmdd>`). catalog.load_runs = plan.csv (if startup.auto_schedule_from_plan) + schedules. plan.csv gains a `template` column; empty means startup.default_template.
- **Startup.**
  - config.startup = {default_template: rerun, auto_arm_on_start: true, auto_schedule_from_plan: true}.
  - load_current logs `STARTUP …` and auto-arms the next enabled run.
  - While global_dry_run is on, everything is DRY (logs only).
- **Engine.started(n)** replaces direct `steps['startstream']` checks so the API works with flow runs.
- **Sims (tests/evidence).** sim13_regression_final (A–E), sim13_flow_final (F1, F2, G, H, I), sim12_flow_api (J).

## 16. Text templates in the plan editor + tape database overlay (v3, 26 Nov 2026)
- **texttpl.py.** Text-template library:
  - Builtin templates are the templates.json keys. Your own go in DATA/text_templates.json as `{id, field, name, text, scope}`.
  - Fields: title, description, share, scroll_text, cover_text.
  - Saving renders the text against a sample tape and enforces the RERUN wording rules (scope `rerun`). Scope `any` only warns.
- **catalog.tape_values().** The variable builder was extracted from resolve_night. The editor and the engine share it, so the GUI preview equals the text that goes live. Sim K checks this, and resolve_night output for all 244 catalog tapes is byte-identical to before the refactor.
- **Database.** load_catalog = stream_list.xlsx (mtime cache) + app overlay DATA/tapes_local.json (same column names as stream_list, Source=app).
  - The xlsx wins on a code clash, and the xlsx is never written.
  - add_record refuses duplicate codes (409): codes in the xlsx always; overlay codes unless replace=true.
  - Duration is normalised to the engine format (1H5M).
- **Plan.** New plan columns `share_text` (overrides the share template; link placeholders are kept for live time; warns if it doesn't start with RERUN<code>) and `cover_text` (resolved, and available as {cover_text} to flow templates and scenes).
- **API.** /text-templates (GET/POST/DELETE, /render), /textdb/search, /textdb/tape, /textdb/videos, /textdb/local, /textdb/records (POST/DELETE).
- **Tests.** tests/run_sim_texttpl.py (K). tests/gui_shot.py takes GUI screenshots through the Chrome DevTools protocol.

## 17. OBS host lock — one controller per OBS (v3.2, 26 Nov 2026)
Findings before v3.2: the app engine, GUI/API manual actions and scene apply were already serialized on the engine
thread, but nothing stopped a SECOND process (old-system live_/set_/night_watch scripts, bot shell commands, a second
app) from writing to the same OBS 127.0.0.1:4455 at the same time; only tokens.json had a lock.
Design:
* `app/obslock.py` (stdlib, also a CLI for the old system): lease file `~/GrokOBS/locks/obs_<host>_<port>.lock`
  + short fcntl/msvcrt mutex for read-modify-write; free when absent / expired / holder pid dead on this computer.
* `obsws.LockedOBS` wraps OBSClient and the simulator: one RLock per OBS host (no interleaved requests in-process);
  every write (set_scene, start/stop_stream, set_input, media_restart, any non-Get call, launch/quit OBS) takes/renews
  the lease; refused → `OBSLocked` (Thai message naming holder). Engine steps just retry (throttled warning).
* Engine session lease during the live window of real runs (T−1900 s … finish, renew 30 s, ttl 180 s). Dry never locks.
* API/GUI: `obs_lock` in /status, header pill + card, 409 refusals, `/obs/lock/release` (RELEASE / FORCE).
* Old system: `oldsystem/obsws_locked.py` + `obslock.py run` wrapper — prepared, applied only after a night ends.
* Limit: per-computer lock files; only the Mac should command OBS-PC's OBS.
Sim L (44 checks) ALL PASS; A–E, F–I, J, K still ALL PASS (sim17_*).

## 15. v3.9 OBS direct (no Restream)
Plan: `obs_direct_plan_TH.md`. Modules: `secretstore.py` (write-only 0600 / Keychain), `platutil.py`, `ytapi.py` (OAuth loopback + Data API v3), `fbapi.py` (Graph live_videos), `tiktok.py` (prep sheet, short-lived key), `obsdirect.py` (destinations registry, OBS side: built-in `SetStreamServiceSettings`, Aitum vendor requests, obs-multi-rtmp read-only; per-destination status; prepare/start/stop/recheck/links/share). Integration: flow steps `dest_*` + template `rerun_direct` (the builtin `rerun` engine is untouched), engine skips Restream polling when the mode is on, server `/direct/*` + `/platform/*`, GUI cards, factory-reset category, scan patterns for Google/Facebook tokens and stream keys.
Decisions: Restream stays the default; per-destination Aitum status is parsed leniently (get_outputs flag → GetOutputStatus → "sent/unknown" with a Thai note, never blocks the night); Facebook `api` keys only in built-in mode (a new key per live); TikTok never automated; plugin config files are never written.

