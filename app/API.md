# RERUN Live Controller — HTTP API

Base URL: `http://127.0.0.1:8765` (or the Mac's LAN IP when `api.lan` is true). Every endpoint except `GET /health`
and the GUI page `GET /` needs the header `X-API-Key: <contents of app data/api_key>`. Bodies are JSON
(`Content-Type: application/json`) unless the endpoint says CSV. Errors come back as `{"error": ...}` with HTTP 4xx/5xx.
The GUI (`GET /`) uses exactly these endpoints; the page has the key built in only for loopback clients.
`GET /api-docs` returns this file.

Safety rules the API enforces:
- A Restream event is never created. Titles and descriptions go to the 3 channels and the event that already exists.
- StopStream runs only after channels OFF is confirmed. Templates that would stop before channels_off are rejected.
- Nothing shuts down or restarts the machine. Scene apply never deletes scenes or sources.
- Tokens and passwords are never returned; only fingerprints (`access_fp`) and masked values.
- While `global_dry_run` is true, every OBS/Restream write is only logged (`DRY-RUN: would ...`).


## วิธีหารหัสเข้าใช้หน้าเว็บ / How to find the web login key

รหัสเข้าใช้หน้าเว็บถูกสุ่มใหม่ **ต่อเครื่อง ต่อครั้งที่ติดตั้ง** ไม่ได้ฝังไว้ใน GitHub หรือในเอกสาร และห้ามใส่ค่ารหัสจริงลงในเอกสารหรือใน repo

- **ไฟล์อยู่ที่** `~/GrokOBS/app/api_key` (Windows: `%USERPROFILE%\GrokOBS\app\api_key`) สิทธิ์ 0600 (เจ้าของอ่านได้อย่างเดียว)
- **สร้างเมื่อ** โปรแกรมเปิดครั้งแรก ถ้าไฟล์ยังไม่มีหรือว่าง โปรแกรมจะสุ่มด้วย `secrets.token_urlsafe(24)` แล้วบันทึก
- **ไม่เปลี่ยน** เมื่ออัปเดตโค้ดหรือรีสตาร์ตเครื่อง ตราบใดที่ยังไม่ลบไฟล์นี้
- **วิธีดูรหัส**
  - ดับเบิลคลิกไอคอน **RERUN Login Key** บนเดสก์ท็อปของ Mac ที่รันโปรแกรม (สคริปต์ติดตั้งหรือตัวโปรแกรมจะสร้างไอคอนนี้ให้อัตโนมัติ) — แสดงรหัสใน Terminal และคัดลอกให้
  - หรือเปิด Terminal บนเครื่องนั้น แล้วรัน: `cat ~/GrokOBS/app/api_key`
- **ใช้รหัสเดียวกันบนเครื่องอื่น** ให้คัดลอกไฟล์ `api_key` ไปวางที่ตำแหน่งเดียวกันบนเครื่องนั้น
- **รีเซ็ตรหัส** ลบไฟล์แล้วสั่งโปรแกรมเปิดใหม่ เช่น `launchctl kickstart -k gui/$(id -u)/com.grokobs.rerun-app` — จะสุ่มรหัสใหม่ เครื่องอื่นที่เคยบันทึกรหัสเก่าจะต้องใส่รหัสใหม่
- เปิดหน้าเว็บจากเครื่องเดียวกันที่ `http://127.0.0.1:8765/` ไม่ต้องใส่รหัส (โปรแกรมใส่ให้เอง) ถ้าเปิดจากเครื่องอื่นในวง LAN ต้องใส่รหัส

### English

The web login key is **random per install per host**. It is not stored in the repo. Never commit or publish the actual key value.

- **Location:** `~/GrokOBS/app/api_key` (Windows: `%USERPROFILE%\GrokOBS\app\api_key`), mode 0600.
- **Created** on first start if the file is missing or empty (`secrets.token_urlsafe(24)`).
- **Persists** across code updates and restarts unless you delete the file.
- **View it:** double-click **RERUN Login Key** on the Mac desktop (the installer or the app creates this icon), or run `cat ~/GrokOBS/app/api_key` in Terminal on the machine running the app.
- **Reuse on another machine:** copy the `api_key` file to the same path there.
- **Reset:** delete the file and restart the app (`launchctl kickstart -k gui/$(id -u)/com.grokobs.rerun-app`). A new key is generated; clients with the old key must enter the new one.
- Loopback `http://127.0.0.1:8765/` logs in automatically; other devices on the LAN must paste the key.

## Status and the current run
| Method | Path | What it does |
|---|---|---|
| GET | `/health` | `{"ok": true}` (no key needed). |
| GET | `/status` | Full status: role, dry-run, token fingerprint, OBS, channels, current run (`night`), `steps_order`, `labels_th`, `step_types`, plan. |
| GET | `/night` | The loaded run's state. |
| GET | `/share` | Share text and links of the current run. |
| POST | `/arm` | `{"code": "691126", "dry_run": true}`: load and arm that run (plan code or schedule code like `MORNING-691201`). No code = next run. |
| POST | `/disarm` | Disarm the current run. |
| POST | `/action/<name>` | Manual step, `{"real": false}`. Names: `channels_on, channels_off, collect_links, stop, preflight, obs_setup, screenshot, screenshot_image, obs_restore, token_refresh, notify_test, start_now` (`start_now` takes `lead_s`, default 90). `stop` still confirms channels OFF first. |
| GET | `/log?n=300` | Last lines of the app log (text). |

## Plan (plan.csv) — dated runs
| Method | Path | What it does |
|---|---|---|
| GET | `/plan` | Rows of plan.csv. Columns: `date,start,code,tape_code,title,description,scroll_text,cover,video,enabled,dry_run,note,play_limit_s,restore_obs,template,share_text,cover_text`. An empty `template` uses `startup.default_template` (rerun). |
| POST | `/plan` (or `/night`) | Add or replace one row (or `{"rows": [...]}`), keyed by code. Returns a text preview. `tape_code` is required only for the rerun template. |
| DELETE | `/plan?code=691126` | Delete a row. |
| GET/POST | `/plan.csv` | Export, or import (`Content-Type: text/csv`, replaces the whole plan; a `.bak` is kept). Old files without a `template` column still work. |
| GET | `/plan/preview?code=…` | Resolved title, description, scroll text, video and cover for a row. |
| GET | `/runs?days=14` | Every upcoming run the engine may load: plan rows (when `startup.auto_schedule_from_plan`) plus expanded schedules, with `template` and `schedule_id`. |

## Schedules — one-off or recurring runs of any template
| Method | Path | What it does |
|---|---|---|
| GET | `/schedules` | List. |
| POST | `/schedules` | Create or update by `id`. Example:<br>`{"id":"MORNING","name":"ไลฟ์เช้า","template":"generic_live","enabled":true,"dry_run":true,"start":"07:00","repeat":{"type":"weekly","days":[0,1,2,3,4]},"from":"2026-12-01","until":"2027-01-31","values":{"title":"ไลฟ์เช้า {date}","description":"…","scroll_text":"…","cover":"/path/cover.jpg","video":"/path/video.mp4","play_limit_s":0}}`<br>One-off: use `"date":"2026-12-05"` instead of `repeat`. Repeat is `{"type":"daily"}` or weekly with days 0 = Mon … 6 = Sun. The run code is `<id>-<BE yymmdd>`. A rerun template needs `values.tape_code`. |
| DELETE | `/schedules?id=MORNING` | Delete. |

## Stream templates and steps
A template is `{"name","title","engine":"flow"|"builtin","steps":[{"id","type","at","params","enabled"}]}`.
The `at` field is one of `{"T": -600}` (seconds from the start time), `{"after": "step_id", "offset": 5}`, or `{"end": 180}`
(seconds from the end of the video; the end is set by the `switch_scene` step that has `start_media`, using `play_limit_s` if given).
Parameters may use `{variables}`: `{title} {description} {scroll_text} {cover} {video} {code} {date} {start} {tape_code}`
and every value of the run.
`rerun` (engine builtin) is read-only and runs on the original proven engine. Duplicate it to get an editable flow copy.

| Method | Path | What it does |
|---|---|---|
| GET | `/stream-templates` | List `{name,title,engine,steps,valid}`. |
| GET | `/stream-templates/<name>` | The template plus `validation` (errors, warnings, nominal timeline). |
| GET | `/step-types` | Catalogue of step types with Thai labels and default params. |
| POST | `/stream-templates/validate` | Validate a template body without saving. |
| POST | `/stream-templates` | Save (refused if validation has errors; refused for `rerun`). A `.bak` is kept. |
| POST | `/stream-templates/duplicate` | `{"name":"rerun","new_name":"rerun_copy"}`. |
| DELETE | `/stream-templates?name=x` | Delete (`rerun` cannot be deleted; the file is kept as `.<name>.json.deleted`). |
| GET | `/action-options` | (v3.4) Drop-down data for the action editor: `scenes`, `sources` (by role media/text/image), `all_sources`, `channels`, `scene_defs`, `notify_events`, `checks`, `on_fail`, `variables`. |

v3.4 changes: `/step-types` entries now also carry `desc` (Thai description) and `fields` (parameter form: `key`, `label`, `kind` = text|var|number|bool|select|scene|source|channels|checks|sources|scenedef, `required`, `help`). `validate` (and so `POST /stream-templates`) now also checks each step's parameters (numbers, enums, required fields, unknown channels/check names → errors; unknown parameter keys / unknown `{variables}` → warnings, all in Thai). `POST /stream-templates` accepts `"create_only": true` (409 if the name exists). `POST /stream-templates/duplicate` now refuses (409) to overwrite an existing template, including `rerun`.

Step types:
- **OBS:** `switch_scene` (scene, start_media, play_limit_s), `set_text_source`, `set_media_source`, `set_image_source`, `apply_scene` (scene_def), `start_stream` (scene), `stop_stream`, `start_record`, `stop_record`, `wait_media_end` (then_scene), `backup_obs`, `restore_obs`.
- **Restream:** `set_title_desc` (title, description, event), `channels_on` (wait_signal_s), `channels_off`, `collect_links` (giveup_s), `recheck_off`, `token_check`.
- **General:** `notify` (event, message), `wait` (seconds), `check` (checks list: `obs_reachable, obs_idle, files, channels_all_off, token`; `on_fail` is `warn` or `stop`).

Validation rejects these templates:
- `stop_stream` without, or before, `channels_off`.
- `channels_on` without `channels_off`.
- `channels_off` before `channels_on`.
- `stop_stream` before `start_stream`.
- Unknown or self `after` references, or cycles.
- `create_event`.

At run time `stop_stream` also waits until every `channels_off` step is confirmed, and no channel is switched ON after OFF has begun.

## Text (wording) templates and the tape database (plan editor)
Text templates fill the plan fields `title`, `description`, `share` (plan column `share_text`), `scroll_text` and `cover_text`.
- **Builtin templates** are the keys of templates.json, with ids `builtin:title`, `builtin:description`, `builtin:description_generated`, `builtin:scroll_text`, `builtin:share` and `builtin:cover_text`. Saving one edits templates.json and keeps a `.bak`.
- **Your own templates** are stored in `text_templates.json`.

**Variables:**
- `{code}`: the live code; it comes from the plan code, or from the plan date as BE yymmdd.
- Tape fields: `{tape_code}` / `{tape}`, `{topic}`, `{type_th}`, `{date_th}`, `{day_th}`, `{length_hm}` / `{duration}`, `{length_th}`, `{body}` (the description in the database), `{desc_footer}`.
- Derived: `{description}`, `{desc_first_para}`, `{desc_first_para_nocode}`, `{title}`, `{scroll_text}`.
- Other: `{cover_text}` and `{date}`.
- `{fb_link}`, `{yt_main_link}` and `{yt_second_link}` stay as placeholders and are filled at live time.

**Wording rules** (scope `rerun`, the default; save is refused if a sample render breaks them):
- The title, the description and the first paragraph of the share text start with `RERUN<code>`.
- The OBS scroll text starts with `เทปบันทึก` and contains no `RERUN`.
- Scope `any` (other kinds of live) only warns.
- (v3.4) Scope `rerun` also refuses unknown `{variables}` and variables that the RERUN engine does not expand in that field (e.g. `{date}`, or `{title}` inside a title). Names must be unique within a field.

| Method | Path | What it does |
|---|---|---|
| GET | `/text-templates?field=title` | List templates (builtin and your own) with their `variables`. |
| GET | `/text-templates/<id>` | One template. |
| POST | `/text-templates` | Save `{"id"?, "field", "name", "text", "scope": "rerun"|"any", "sample_tape"?}`. No id creates a new one. Returns `{ok, id, sample}` or `{ok:false, errors}`. |
| DELETE | `/text-templates?id=…` | Delete one of your own templates (builtins can't be deleted). |
| GET | `/text-templates/variables?date=YYYY-MM-DD&tape=690626` | (v3.4) Legend of every supported `{variable}`: `name`, `group`, `label`, `desc`, live `example`, `rerun_fields` / `generic_fields` (the text fields where it is really expanded), the `help` lines and `date_code_example` explaining the Thai Buddhist-year `YYMMDD` code. |
| GET | `/form-options` | (v3.4) Choices for the plan/schedule drop-downs: `tapes` (code, topic, date_th, length, times_streamed), `starts`, `standard_starts`, `stream_templates`, `default_template`, `text_templates`, `plan_codes`, `schedule_ids`. |
| POST | `/text-templates/duplicate` | (v3.4) `{"id","name"?}` → copy (builtin or own) into your own patterns. Name must be unique within the field. |
| POST | `/text-templates/rename` | (v3.4) `{"id","name"}` — own patterns only (builtin ★ refused). |
| POST | `/text-templates/render` | `{"text" or "id", "field", "tape_code", "code" or "date", "video", "params": {"topic": "…"}}`. It renders with database values, and manual `params` override them. Returns `unknown_vars`, `unsupported_vars`, `var_messages` (Thai, v3.4), `text`, `variables` (`[{name, label, value, source: database|manual|derived|live|plan|empty}]`), `missing`, `tape_found`, `rule_warnings`, `unfilled` and `live_placeholders`. |
| GET | `/textdb/search?q=…&limit=30` | Search stream_list.xlsx plus the app's own records by tape code (prefix), Thai date, topic, type or title. Each row has `source` `stream_list` or `app`. |
| GET | `/textdb/tape?code=690320` | One tape with its description, plus the video and cover files found in video_locations. |
| GET | `/textdb/videos?tape=…&q=…` | Video files for a tape, or whose file name contains `q`, in the enabled video locations. |
| GET | `/textdb/local` | The app's own tape records (`tapes_local.json`). |
| POST | `/textdb/records` | Add a tape that is not in the database. Example:<br>`{"code":"691120","topic":"…","date_th":"วันศุกร์ที่ 20 พฤศจิกายน พ.ศ.2569","type":"การสอน","duration":"1H05M","description":"เทปบันทึก…","video":"/path/file.mp4","cover":"…","note":"…"}`<br>Errors:<br>- A code that already exists in stream_list or in the app records gives **409 duplicate**. `"replace": true` updates an app record only.<br>- An invalid code, topic or duration gives 400.<br>stream_list.xlsx is never modified. New records are searched together with it and are used by plan/engine text resolution. |
| DELETE | `/textdb/records?code=…` | Remove an app record (stream_list rows can't be removed). |

The plan (`POST /plan`) also accepts `share_text` (overrides the share template; `{variables}` allowed, link placeholders are kept) and `cover_text`.

## OBS scenes (scene editor)
| Method | Path | What it does |
|---|---|---|
| GET | `/scenes` | Scene definitions `{name: {name, note, sources:[{name, kind: image|text|media|browser, settings, transform}]}}`. |
| POST | `/scenes` | Create or update `{"scene": {...}, "old_name": "for renames"}` (or the scene itself). |
| POST | `/scenes/duplicate` | `{"name":"VDO","new_name":"VDO 2"}`. |
| DELETE | `/scenes?name=…` | Remove from the app list. Nothing is deleted in OBS. |
| POST | `/scenes/apply` | `{"name":"TALK","real":false}`. It returns the obs-websocket requests: `CreateScene`, `CreateInput`, `SetInputSettings`, `CreateSceneItem`, `SetSceneItemTransform`. Real only when `real` is true, global dry-run is off, and no run is live. The text kind is `text_gdiplus_v3` for a Windows OBS profile (`path_host: windows`, e.g. OBS-PC) and `text_ft2_source_v2` on Mac. Existing scenes and inputs are updated, not duplicated. |

## OBS connection profiles
| Method | Path | What it does |
|---|---|---|
| GET | `/obs/profiles` | Profiles with masked passwords, and the active one. |
| POST | `/obs/profiles` | `{"name","host","port","password","path_host":""|"mac"|"windows"}`. An empty password keeps the saved one. Stored 0600. |
| POST | `/obs/profiles/active` | `{"name":"OBS-PC"}` (empty = config.json default). |
| POST | `/obs/test` | `{"name": optional}`: connect and report the OBS version. |
| DELETE | `/obs/profiles?name=…` | Delete a profile. |

## Text templates, video locations, token, config
| Method | Path | What it does |
|---|---|---|
| GET/POST | `/templates` | RERUN text templates (title, description, share text …). |
| GET/POST | `/locations`, `/locations.csv` | Video source folders by priority. |
| GET | `/locations/find?tape=690320` | Where a tape's video and cover were found. |
| GET | `/token?probe=1` | Token fingerprint, remaining time, whether it works. Never the token itself. |
| GET | `/config` | Current config (no secrets). |
| POST | `/config` | Change `host_name, host_role (needs "confirm":"SWAP"), token_refresher, global_dry_run, obs, restream, timing, api, startup`. |

### Startup settings (`config.json` → `startup`)
```json
"startup": {"default_template": "rerun", "auto_arm_on_start": true, "auto_schedule_from_plan": true}
```
- When the app starts it logs a `STARTUP …` line and loads the next enabled run (plan.csv and schedules).
- If `auto_arm_on_start` is true, that run is armed automatically.
- While `global_dry_run` is true, the auto-armed run only logs what it would do.
- `default_template` is used for plan rows with an empty `template`.
- Change these with `POST /config {"startup": {...}}` or in GUI → ตั้งค่า.

## OBS host lock (v3.2) — one controller per OBS host:port

Lock file `~/GrokOBS/locks/obs_<host>_<port>.lock` (JSON: owner, pid, hostname, purpose, since, heartbeat, expires),
shared with the old-system scripts (`obslock.py`). Reads (Get*) never need it.

* The app takes it for its whole live window on REAL runs (from `timing.obs_lock_lead_s` = 1900 s before T until finish,
  renewed every 30 s, ttl 180 s) and for 30 s around any ad-hoc real write (manual action / scene apply).
  Dry-run / standby / unarmed never take it.
* `GET /status` → `obs_lock` {key, host, port, held, owner, pid, hostname, purpose, since, expires_in_s, mine, other_holds, stale, message_th}
* `GET /obs/lock` → same object.
* Real OBS write actions (`/action/stop|obs_setup|obs_restore|start_now`, `/scenes/apply` real) → **409**
  `{"ok":false,"error":"obs_locked","error_th":"ปฏิเสธคำสั่ง …: OBS … กำลังถูกควบคุมโดย <owner> (<purpose> …)","obs_lock":{…}}`
  when another controller holds the lock; `"error":"obs_busy_live"` for manual writes during this app's own live run
  (the safe `stop` is still allowed).
* `POST /obs/lock/release {"confirm":"RELEASE"}` frees a stale lock (holder dead / expired);
  `{"confirm":"FORCE"}` frees a live holder (only if it is stuck). Needs X-API-Key; logged in engine.log and locks/obs_locks.log.

## Restream accounts, show/channel mapping and live status panel (v3.5)

Several Restream accounts can be connected (each with its **own developer app**: Client ID + Client Secret). Exactly one is
**active**; only the active account is used by the flows (tokens, show, channels). The original account (`current`) keeps its
files in `~/GrokOBS/.restream/` and its show/channels in `config.json`; it is never moved, rewritten or deleted.
The first start of v3.5 writes `restream_accounts.json` and a backup copy of the original credential files in
`restream_backup_v35_<timestamp>/` (dir 0700, files 0600).

**Where the secrets are** (never returned by any endpoint, never logged; APIs show only a masked Client ID and 8-char fingerprints):
`<data>/restream_accounts/<id>/{client_id,client_secret,tokens.json,tokens.json.prev}` (dir 0700, files 0600).
`restream_accounts.json` (0600) holds only labels, the show/channel mapping and the active id.

| Method | Path | What it does |
|---|---|---|
| GET | `/restream/settings` | `{active, accounts[], redirect_uri_suggested, roles}`. Each account: `id,label,kind(legacy/oauth),active,connected,username,client_id_masked,client_id_fp,client_secret_set,client_secret_fp,redirect_uri,show_id,show_title,channels{role:id},mapping_ok,token{access_fp,refresh_fp,saved_at,access_remaining_s,saved_by,scope}`. |
| POST | `/restream/accounts` | Add `{label, client_id, client_secret, redirect_uri?, copy_from?}` → account view (secret not echoed). |
| POST | `/restream/accounts/update` | `{id, label?, client_id?, client_secret?, redirect_uri?}` (changing the Client ID moves the old tokens to `.prev` and requires reconnecting; `current` credentials are read-only). |
| POST | `/restream/accounts/connect` | `{id, redirect_uri?}` → `{url, redirect_uri, expires_in_s}`. Open `url` in a browser: Restream login → allow → Restream redirects to the app callback. |
| GET | `/oauth/restream/callback?code=…&state=…` | **Public** (no key; a browser redirect) but only accepts a one-time random `state` created by `/connect` (10 min). Exchanges the code (Basic auth, `grant_type=authorization_code`), writes `tokens.json` 0600, reads `/v2/user/profile` for the username, answers a Thai HTML page without any token. |
| POST | `/restream/accounts/activate` | `{id, confirm?}` Switch the account used by the flows. Needs tokens + show + channels mapped, and a working token (`channel/all` is probed first). **409** while a night is live/ending; **409** while a night is armed unless `"confirm":"SWITCH"`. Re-points the engine's Restream client and the in-memory `restream` config; `config.json` on disk is not written. |
| POST | `/restream/accounts/refresh` | Per-account token refresh (added accounts only; the original uses `/action/token_refresh`). Locked, rotation-safe, `tokens.json.prev` kept. |
| POST | `/restream/accounts/disconnect` | `{id}` removes the tokens, keeps Client ID/Secret. Refused for `current` and for the active account. |
| DELETE | `/restream/accounts?id=` | Delete an added account and its directory. Refused for `current` and the active account. |
| GET | `/restream/options?id=` | Drop-down data from the Restream API: `channels[]` (`GET /v2/user/channel/all`: id, displayName, identifier, streamingPlatformId → platform name from `/v2/platform/all`, enabled) and `shows[]` (distinct `showId` of `events/in-progress`, `events/upcoming`, `events/history?page=1&limit=50`, with the latest event title/status and upcoming events). Per-part failures go to `errors{}`. |
| POST | `/restream/accounts/mapping` | `{id, show_id, channels:{role:channelId}}` Roles: `yt_main` (YouTube ช่องหลัก), `yt_second` (YouTube ช่องที่สอง), `fb` (Facebook) or any `[a-z][a-z0-9_]{1,23}`. A channel cannot serve two roles. Refused for `current` (409) and for the active account while a night is live. |
| GET | `/restream/status` | **Read-only live channel panel** for the active account (below). |

`GET /token` additionally returns `account` (the active id) and `GET /status` returns `restream_account.active`.
`POST /config` never writes an added account's show/channels/cred_dir into `config.json` (those keys are ignored/restored while an added account is active).

### Live status panel (`GET /restream/status`)
Everything is derived from Restream responses; unavailable values are `null` (GUI shows `-`). Sources:
* REST (cached 4 s, shared by all GUI clients → 2 calls per 4 s at most; a 429 raises the cache to 30 s): `GET /v2/user/channel/all` (`enabled`), `GET /v2/user/events/in-progress` (`startedAt`, `destinations[].externalUrl` = watch link).
* Restream "Streaming Updates" WebSocket `wss://streaming.api.restream.io/ws` (one read-only connection per app, opened only while someone watches the panel, closed after 90 s without requests): `updateIncoming` (ingest bitrate/fps/size/codec), `updateOutgoing` (per-channel `CONNECTING|CONNECTED|DISCONNECTED`, bitrate), `updateStatuses` (viewers, online).
```json
{"ok":true,"at":"…","refresh_s":5,"account":{"id":"current","label":"…","username":"…"},"show_id":"…",
 "ingest":{"state":"receiving|stale|none|null","bitrate_kbps":2512.0,"video_kbps":…,"audio_kbps":…,"fps":29.97,"resolution":"1280x720","codec_video":"h264","codec_audio":"aac","loss_rate":0,"uptime_s":125},
 "event":{"id":"…","title":"…","status":"in-progress","started_at":…,"uptime_s":…,"is_mapped_show":true},
 "channels":[{"id":10000001,"name":"…","platform":"Youtube","role":"yt_main","role_th":"YouTube ช่องหลัก","mapped":true,"enabled":true,
              "state":"off|streaming|connecting|disconnected|waiting|null","state_th":"กำลังสตรีม","out_bitrate_kbps":2400.0,"viewers":7,"online":true,"watch_url":"…","channel_url":"…"}],
 "sources":{"rest":"ok|error","rest_errors":{},"rest_age_s":1.2,"ws":"connected|connecting|error","ws_error":null,"ws_last_msg_ago_s":1}}
```
`delete*` messages clear a channel/ingest; a websocket value not refreshed for 150 s is reported as `ingest.state:"stale"` / ignored for the channel state.
The panel never refreshes tokens of the original account (the engine owns that); an expired token shows the error instead.
Test: `tests/run_sim_rs35.py` (fake Restream with OAuth, REST and WebSocket in `tests/fake_restream.py`; env overrides
`RESTREAM_API_BASE`, `RESTREAM_OAUTH_TOKEN_URL`, `RESTREAM_OAUTH_LOGIN_URL`, `RESTREAM_WS_URL` exist for this).

## Folder picker, SSH storage and action queue (v3.6)

All endpoints need the API key. Errors are `{"error": "...", "error_th": "..."}`.

### Local folder picker (read-only)
- `GET /fs/roots` → `{roots:[{label,path}]}` (Home, `/Volumes/*` on macOS, drive letters on Windows, `/mnt`, `/media`, `/`).
- `GET /fs/list?path=<dir>[&files=1]` → `{path (realpath), parent, dirs:[{name,path}], files:[{name,size}]?}`. Directories only unless `files=1` (then up to 60 media files, for confirmation). Names starting with `.` or `$` and Windows hidden entries are filtered; max 1000 entries; NUL / over-long path → 400; not a folder → 400; no permission → 403. Nothing is ever written.

### SSH storage
Profiles live in `ssh_profiles.json` (0600; host, port, user, mode, pinned host-key fingerprint — **never a password**). Keys: `<data>/ssh/id_ed25519_<id>` (0600), app-owned `<data>/ssh/known_hosts`. Location rows use the path form `ssh://<profile id>/<remote folder>`.
- `POST /ssh/hostkey` `{host, port}` → `{token, fingerprints:[{type,fp}]}` (ssh-keyscan; host/port strictly validated: no leading `-`, no whitespace/shell characters).
- `POST /ssh/profiles` `{label, host, port, user, mode:"key"|"keychain", password, hostkey_token, accepted_fp}` → profile (no secrets). **Loopback clients only** (403 otherwise). `accepted_fp` must equal a fingerprint scanned for that token, otherwise nothing is sent. `key`: password used once (SSH_ASKPASS, child-process env only) to install the generated public key over SFTP, then discarded. `keychain`: stored with `security -i` (stdin) as a generic password and read back with `find-generic-password -w` when needed. Wrong password → error, nothing saved or installed.
- `GET /ssh/profiles` → `{profiles, keychain_available, cache:{dir,max_gb}}`; `DELETE /ssh/profiles?id=` removes profile, key files and Keychain entry (never touches the server's files).
- `POST /ssh/test` `{id}` → `{ok, ms, home, error}`.
- `GET /ssh/list?id=&path=[&files=1]` → `{path, parent, dirs, files}` (hidden filtered; control characters in paths refused; paths are quoted for sftp).
- `POST /ssh/fetch` `{id, path}` (or `path:"ssh://<id>/..."`) → job `{job,state:running|done|error|cached,size,done,local,error}`; `GET /ssh/fetch[?job=]`; resumable (`reget` of the `.part`), size-verified, atomic rename into the cache `<data>/ssh_cache/<id>/<path>` (config `ssh.cache_dir`, `ssh.cache_max_gb` default 50; also needs 2 GB free). Known limit: a stale `.part` of a *changed* remote file is continued blindly (delete it from the cache list if the remote file was replaced).
- `GET /ssh/cache` → `{dir,max_gb,files:[{path,name,size,partial,modified}]}`; `DELETE /ssh/cache?path=` only inside the cache dir.
- Finder: `GET /locations/find?tape=` candidates now carry `remote`, `cached`, `remote_path`. A remote file is returned as `path` only when cached; otherwise `path:""` + a warning. `GET /locations` rows for `ssh://` have `remote:true` (no free space).
- Host key changed → connection refused with a Thai message, no authentication is attempted.

### Action queue
- `GET /action-queue[?name=<template>]` → `{name,title,engine,rows:[{n,id,type,type_th,group,enabled,note,rel_s,rel,clock,trigger_th,after_media_end,summary,status,done_at}],night,start_clock,media_end_assumed_s,media_end_note}`. Rows sorted by nominal time (`rel_s` seconds from T; steps relative to the video end assume a 1 h video). `clock`/`status` are filled only when the loaded night uses that template. Default name = loaded night's template. Unknown → 404.

## Tape database editor (v3.7)

Menu **ฐานข้อมูลเทป**. Storage = the existing one: `stream_list.xlsx/.csv` (read-only, never written) + the app overlay `tapes_local.json`.
New tapes are full records (`Source: app`, same columns as stream_list; same as `POST /textdb/records`). Edits of a stream_list tape are
*edit records* `{"Recording date (BE yymmdd)": "691010", "_edit": true, "Short title": "...", "Edited": "..."}` holding only the changed
columns; `catalog.load_catalog` applies them on top (Source `stream_list+edit`, row key `_edited_cols`), so `/textdb/*`, `resolve_night` and the plan
editor use them. A column set back to its stream_list value is dropped; if nothing is left the record disappears.
**Every write** (`catalog.save_local_tapes`, also used by `POST/DELETE /textdb/records`) first copies the file to `tapes_local.json.bak-YYYYmmdd-HHMMSS[-n]` (keeps the newest 200) and then writes atomically. Errors: `{"error","error_th"}`.

Editable fields: `topic` (Short title, required, one line ≤200), `type` (≤120), `duration` (`1H23M` / `45M`, minutes < 60 with hours), `description` (≤20000), `video`, `cover` (absolute path or `ssh://<id>/path`; extension checked; missing file / name not starting `RERUN<code>` = warning only; paths that are not being changed are not re-checked), `note`. The Thai date text (`date_th`) and `day` are generated from the code (`วันเสาร์ที่ 10 ตุลาคม พ.ศ.2569`, `SAT (เสาร์)`); `fix_date: true` rewrites them for an existing tape. `code` = BE `yymmdd` (yy ≥ 40 → 25yy, else 26yy); impossible dates are refused; the code of an existing tape cannot change.

- `GET /tapedb/list?q=&source=all|edited|app|changed|nodesc&year=69&offset=&limit=&sort=code_desc|code_asc` → `{total, rows:[{tape_code,date_th,topic,type,length,has_description,source,edited,edited_cols,...}], years, counts:{all,edited,app}}`.
- `GET /tapedb/entry?code=` → `{code, source, edited_cols, in_stream_list, fields, original, date:{iso,be_year,date_th,day}, date_consistent, videos[], covers[] (candidates found in locations), media_warnings, detected_length, hash}`; `GET /tapedb/entry?new=1&code=|date=YYYY-MM-DD` → defaults + media candidates (409 if the code exists).
- `GET /tapedb/date?code=691010` or `?date=2026-10-10` → `{code, iso, be_year, date_th, day}` (400 if impossible).
- `POST /tapedb/diff` `{code, fields}` → `{ok, unchanged, kind: new|edit-xlsx|edit-app, changes:[{field,label,old,new}], errors[], warnings[], proposal_hash, base_hash, will_backup, note_th}`.
- `POST /tapedb/save` `{code, fields, proposal_hash, base_hash, confirm: true}` → `{ok, changed[], kind, backup, entry}`. 400 without `confirm: true` or with validation errors; **409** if the hashes do not match the current data (change after the diff, or concurrent edit → diff again). Appends to `tapedb_audit.log` (field names only).
- `POST /tapedb/preview` `{code, fields, live_code?}` → `{title, description, scroll_text, first_para, length_hm, length_th, live_code, used_generated_description, errors, warnings}` — same text builder as `resolve_night` (`catalog.render_texts`); nothing is saved. `live_code` defaults to the next planned night's code, else today's.
- `DELETE /tapedb/entry?code=&confirm=DELETE%20<code>` → app tape: record removed; stream_list tape with edits: edits removed (`reverted_to_stream_list: true`); stream_list tape without edits: 409. Response `files_untouched: true` — video/cover files are never deleted or modified.
- `GET /tapedb/backups` → `{dir,file,backups:[{name,size,modified,records}]}`; `POST /tapedb/restore` `{name, confirm:"RESTORE"}` (the current file is backed up first).
- `GET /tapedb/thumb?path=` → the image bytes (jpg/png ≤15 MB) of a cover; only files under a configured *local* location, the SSH cache, or a cover path already stored in the database (symlinks/`..` resolved with realpath; otherwise 403).
- Finder: a video/cover saved by the editor (or in an app-added tape) is returned first by `find_media` (candidate flag `db_pick`; location `ฐานข้อมูล (เลือกไว้)`).
- `GET /fs/list` and `GET /ssh/list` accept `fmax` (≤500) for the number of media files listed; the SSH list is now limited to media extensions.

## OBS direct mode — no Restream (v3.9)

Config `direct` (see `GET /direct/config`): `provider` `restream`|`obs_direct`, `multi` `builtin`|`aitum`|`multi_rtmp_sync`, `wait_start_s`, `use_keychain`, `youtube{privacy,auto_start,auto_stop,made_for_kids,latency}`, `facebook{key_mode:api|persistent,privacy}`, `tiktok{approved,key_ttl_s}`. **No endpoint ever returns a token, client secret or stream key**; the secret-writing endpoints (marked L) refuse non-loopback callers (403).

- `GET /direct/config` → `{config, modes, platforms, issues:{errors,warnings}, destinations, default_template}`; `POST /direct/config` (partial; unknown values ignored; switching `provider` switches `startup.default_template` to `rerun_direct` and back).
- `GET /direct/destinations`, `POST /direct/destinations {destinations:[{id,label,platform:youtube|facebook|tiktok|custom,target,enabled,link,role,note}]}` (400 + Thai text for a bad/duplicate id; stored in `destinations.json`, 0600, no secrets).
- `GET /direct/status` → `{provider, mode, main:{active,reconnecting,bitrate_kbps,dropped,dropped_pct,congestion,duration_s}, destinations:[{id,label,platform,state:live|stopped|sent|unknown|reconnecting|missing|skipped,state_th,bitrate_kbps,dropped,link,note}]}`; the same block is in `GET /status` as `direct` while the mode is active.
- `POST /direct/probe` → plugin check (`{ok,th,targets,version}`); `POST /direct/ready` → `{ok,checks,fails,warnings,plugin_th}` (what preflight `dest_ready` uses).
- `GET /platform/status` → YouTube/Facebook/TikTok state without secrets. YouTube: `POST /platform/youtube/client` (L) `{client_id,client_secret}`, `POST /platform/youtube/connect` (L) → `{url,redirect_uri,expires_in_s}`, `GET /oauth/youtube/callback` (no key; one-time `state`), `POST /platform/youtube/test|disconnect`. Facebook: `POST /platform/facebook/connect` (L) `{page_id,token}`, `/test`, `/disconnect`. TikTok: `POST /platform/tiktok/key` (L) `{server,key}` or `{clear:true}`, `POST /platform/tiktok/approved {approved}`, `GET /platform/tiktok/prep[?code=]` → copyable title/intro/cover/steps.
- Flow steps: `dest_prepare`, `dest_start`, `dest_links`, `dest_stop`, `dest_recheck` (template `rerun_direct`); validation rejects `dest_start` without `dest_stop`, `stop_stream` before `dest_stop`, `dest_start` before `start_stream`.

## Factory reset (v3.8)

Never automatic. GUI: **ตั้งค่า → ตั้งค่าขั้นสูง → คืนค่าโรงงาน**; CLI: `tools/factory_reset.sh [--dry-run] [--data DIR] [--keep-restream-creds]` (app must be stopped; asks for the phrase).
Removes from the data dir: tape DB (`tapes_local.json*`, `stream_list.*`, `tapedb_audit.log`), plan/schedules, edited text patterns, `video_locations.csv`, SSH profiles/keys/cache, Restream accounts (+ the legacy credential dir outside the data dir unless `--keep-restream-creds` / `include_restream:false`), Telegram/webhook files, `obs_profiles.json`/`scenes.json`, `api_key`, `config.json`, nights/share/logs/`copied_files.jsonl`. **Kept**: `templates/streams/*.json` (action templates) and the built-in defaults in the code. Never touched: video/cover files, OBS, the Restream account on restream.io, an SSH cache or OBS drop folder placed *outside* the data dir.
A full `tar.gz` backup (mode 0600, verified readable) is written **next to** the data dir (`<data>.factory_reset_backup_<time>.tar.gz`, contains secrets - keep it safe; the SSH cache is excluded) before anything is deleted; if the backup fails nothing is deleted.

- `GET /factory-reset/plan[?restream=0]` → `{data_dir, bytes, categories:[{th,count,bytes}], remove:[{path,th,size}], backups_of_tapedb, keep:[{path,th,size}], live_now, phrase:"FACTORY RESET", backup_dir}`.
- `POST /factory-reset` `{confirm:"FACTORY RESET", include_restream:true}` → report `{backup, backup_bytes, wiped, errors, restore_hint, restarting:true}`; the process exits ~2 s later and the service manager (launchd KeepAlive / `supervise`) starts it as a new install (new `api_key`). Errors: 400 wrong phrase, **403 not from loopback**, **409 a night is live** (status live/live(dry)/ending or already on air).

## OBS on another machine (v3.8)

`video_locations.csv` has a new column **`obs_path`**: this location's folder as the OBS machine sees it. `catalog.obs_map_info(path, kind)` → `{obs_path, how, label, remote}` with `how` = `local` (OBS on this machine) | `rule` (longest matching `obs_path` / SSH-cache / drop rule) | `drive` (already a Windows path) | `drop` (an identical copy exists in the OBS drop folder) | `paired` (v3.x rows of two hosts) | `none` (**OBS is remote and nothing maps this path**). Separator style follows the OBS path (`D:\x`, `\\nas\share`, `/mnt/x`). Config keys under `obs`: `cache_obs_path`, `drop:{app_path,obs_path,video_dir:"video",cover_dir:"cover"}`, `probe_in_dry:true`, `probe_always:false`, `probe_wait_s:8`.
Resolved nights carry `video_obs`, `video_obs_how`, `video_obs_map` (same for cover).

- `GET /obs/mapping[?tape=yymmdd]` → `{remote, obs_target, host_kind, rules:[{app,obs,label}], locations[], drop:{app_path,obs_path,video_dir,cover_dir,app_path_exists}, cache_obs_path, ssh_cache:{dir,max_gb,configured,default_dir}, defaults:{...}, tape:{video:{app_path,obs_path,how,label},cover:{...}}}`.
- `POST /obs/mapping` `{drop:{app_path,obs_path,video_dir?,cover_dir?}, cache_obs_path?, ssh_cache:{dir?,max_gb?}}` → same as GET. 400: `app_path` not an existing folder here, only one of app/obs path, bad sub-folder name (`..`, separators), relative/uncreatable cache dir. Changing a folder never moves or deletes existing files.
- `POST /obs/reach` `{tape}` → asks **OBS itself** (obs-websocket) whether it can open the files: creates scene `RERUN_PROBE` + disabled inputs `RERUN_probe_media` (ffmpeg_source, `close_when_inactive:false`; passes when `GetMediaInputStatus.mediaDuration > 0`) and `RERUN_probe_image`/`RERUN_probe_ctrl` (image_source; passes when its screenshot differs from the empty control), then removes everything. Never the program scene, never the real sources; leftovers of a crashed probe are removed first; **refused (`status:"skipped"`) while OBS streams**. → `{ok, failed[], th, video:{status: ok|fail|unknown|skipped, th, duration_ms?, app_path, obs_path, how}, cover:{...}, remote}`.
- Engine: `obs_setup` (≈30 min before the VDO switch) runs the probe when OBS is remote and logs/Telegrams a Thai warning (`⚠ ตรวจจากฝั่ง OBS: ไม่ผ่าน — …`); `preflight` (≈10 min before) repeats it (re-uses a result < 15 min old) and lists `video_reach_obs` / `cover_reach_obs` in `fails`; `reach_unknown` is a warning only. Flow `check` steps with `files` do the same.
- `POST /obs/copy` `{tape, kinds?:["video","cover"]}` → starts a background copy into `<drop app_path>/<video_dir|cover_dir>/` (409 + Thai message if no drop folder, missing folder, no space, or busy). `GET /obs/copy/status` → `{state: idle|running|done|error, total, done, files[], errors[]}`. Writes `<name>.part`, verifies size, renames; **never overwrites**: identical file present → reused, other file with the same name → `<stem> (size <bytes>)<ext>`, both taken → error. Sources are only read.

## Copied files (v3.8)

Every file the app copies by itself (SSH cache fetch, copy to the OBS drop folder) is recorded in `<data>/copied_files.jsonl` (0600, last 1000) and announced: GUI toast + list **ไฟล์ที่คัดลอก** (settings → ที่เก็บวิดีโอ), Telegram event `copied` (when Telegram is set up), engine log. A stale SSH-cache file of another size is replaced with a `replaced-stale` record, never silently.
- `GET /copies[?limit=100&since=<epoch>]` → `{items:[{at,ts,kind: ssh_fetch|obs_drop,status: done|replaced-stale|error,file,source,source_location,dest_folder,dest,size,free_after,note,error}], now}` (newest first).
- Defaults: SSH cache `<data>/ssh_cache/<ssh-profile-id>/<path on the server>/<file>` (config `ssh.cache_dir` / `ssh.cache_max_gb`, default 50 GB); OBS drop folder not set by default (`obs.drop`), files at `<app_path>/video/<file>` and `<app_path>/cover/<file>`.
