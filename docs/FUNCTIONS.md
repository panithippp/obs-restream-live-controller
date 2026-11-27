# RERUN controller — research notes and function list

## 1. Similar open-source projects (GitHub, checked 25 Nov 2026)

| Repo | Stars | Last push | License | Key functions | What we borrowed |
|---|---|---|---|---|---|
| [WarmUpTill/SceneSwitcher](https://github.com/WarmUpTill/SceneSwitcher) (Advanced Scene Switcher) | 1,623 | 2026-11-25 | GPL-2.0 | OBS plugin: macro engine of conditions (time, media state/end, stream state, file) → actions (switch scene, start/stop stream, set source settings), time-of-day triggers | Condition/action thinking: "media ENDED or cursor ≥ duration − 0.3 s or t_end+2 s" for VDO end; "stream active" checks before StartStream |
| [ffplayout/ffplayout](https://github.com/ffplayout/ffplayout) | 608 | 2026-11-24 | GPL-3.0 | 24/7 Rust playout: daily JSON playlists, filler for missing clips, web frontend, runs as a system service, custom day-start | Per-day plan file + missing-file warnings; run as a service (launchd / Task Scheduler); web GUI |
| [Elektordi/obs-websocket-py](https://github.com/Elektordi/obs-websocket-py) | 275 | 2024-08-09 | MIT | Python OBS websocket client (v5) | Not used (we keep the zero-dependency client already proven in `~/GrokOBS/obsws.py`) |
| [aatikturk/obsws-python](https://github.com/aatikturk/obsws-python) | 134 | 2026-10-31 | GPL-3.0 | Python SDK for obs-websocket v5, request/event clients | Request names / response fields (`GetMediaInputStatus`, `GetStreamStatus.outputActive`) |
| [cmorillas/scenescheduler](https://github.com/cmorillas/scenescheduler) | 5 | 2026-09-03 | CC BY-NC 4.0 | Go 24/7 OBS scheduler: schedule.json, built-in HTTP server + web UI, event bus | Built-in HTTP server serving both API and GUI from one process |
| [cyberboy666/obs_scheduler](https://github.com/cyberboy666/obs_scheduler) | 2 | 2024-06-13 | GPL-3.0 | Flask web page: start/end time + playlist → OBS streams it, program-times list | Simple "night = start time + tape" model and program timeline view |
| [peterfdej/OBSscheduler](https://github.com/peterfdej/OBSscheduler) | 2 | 2023-05-02 | MIT | MySQL schedule rules + PHP web editor + Python runner for scene switching | Editable schedule table in the GUI (we use CSV, no DB) |
| [goodtune/restream](https://github.com/goodtune/restream) (pyrestream + `restream.io` CLI) | 1 | 2025-12-01 | BSD-3 | Restream REST/WebSocket client: channels list/get/set, channel-meta get/set, events list, streaming monitor | Endpoint map: `PATCH /v2/user/channel/{id}` `{active}`, `channel-meta`, events |
| [tonygeb23/restream-a11y](https://github.com/tonygeb23/restream-a11y) | 3 | 2026-09-07 (archived) | MIT | Desktop Restream app: channel toggles, titles, live status, OAuth refresh | Confirmed endpoint/scope table (`channels.write`, `/oauth/token` refresh) |
| [KPLiveDE/24-7-Playout-Plugin](https://github.com/KPLiveDE/24-7-Playout-Plugin) | 1 | 2026-07-13 | GPL-2.0 | OBS plugin: rundown with planned start/end, resume support, Discord notifications, auto-reconnect (Windows only) | Resume-after-restart and push notifications (our webhook to RERUN Bot) |

None of them does our whole flow (OBS + Restream channel on/off + direct watch links + share text + guaranteed "channels OFF before StopStream"), so the app is purpose-built, stdlib-only, and reuses our proven code.

## 2. Functions of OUR app (`~/GrokOBS/app/code`, `%USERPROFILE%\GrokOBS\app\code`)

Legend: **B** = idea borrowed from the projects above, **O** = from our own working scripts (live_<code>.py, golive_watch.py, night_watch.py, channels_off.py).

### Engine (engine.py) — runs on the active host's wall clock
| Function | What it does | Inputs | Outputs | API | GUI |
|---|---|---|---|---|---|
| Checkpoint loop (O, B: SceneSwitcher macros) | Wakes every 0.25 s, status tick every 5 s, ARMs a step 3 ticks ahead (pre-connects OBS), fires at due time, persists done-state; resumes after restart with no repeats/skips | nights/<code>/state.json, config timing | state.json, heartbeat.json, engine.log | GET /status | Timeline table |
| token_pre (T−35 min) | Active refresher: refresh if <65 min left; everyone: probe token works; alert on failure | tokens.json | step result (fingerprints only), `error` webhook | /status, /token | Token line |
| obs_setup (T−30) | Sets Media Source = tape, Text = scroll text + 15 spaces, Image = cover; readback; refuses if stream active | resolved night | step result | POST /action/obs_setup | button "ตั้งค่า OBS" |
| restream_text (T−30) | PATCH channel-meta (3 channels) + the ONE upcoming show event; readback; never creates events | title, description | step result | (auto) | timeline |
| preflight (T−10) | Checks OBS idle, tape/scroll/cover match, server = Restream, channels OFF, token, location free space, text rules | – | `preflight` webhook | POST /action/preflight | "เช็กก่อนไลฟ์" |
| baseline (T−60 s) (O) | Stores old event_url values so stale links are never shared | – | state.baseline | – | – |
| startstream (T) (O) | Scene "IMAGE with Audio" + StartStream, verify outputActive; skip if already live; refuse if > T+15 min | – | events | – | timeline |
| channels_on (T…T+1:30) (O) | Poll in-progress event of the show; on signal PATCH active=true ×3 + readback; force ON at T+1:30 | – | readback | POST /action/channels_on | "เปิด 3 ช่อง" |
| links (O) | Collect destinations[].externalUrl (fallback new event_url), write share text, `share_ready` webhook; partial at T+3:30, give up T+10 | – | share_<code>.txt, webhook | POST /action/collect_links, GET /share | Share box + Copy button |
| vdo (T+5) (O) | Scene VDO, verify media PLAYING (reload up to 3×), compute t_end = now − cursor + duration | – | t_end | – | "วิดีโอจบ" time |
| token_end (end−20) | Refresh so the token covers the whole end sequence | – | – | – | – |
| vdo_end (O, B) | At media ENDED / cursor≥duration / t_end+2 s → "IMAGE with Audio" (3-min hold) | – | – | – | – |
| channels_off (end+3) (O) | PATCH active=false ×3, readback, retry every 5 s until all OFF; last-resort token refresh after 60 s of 401 (never in dry-run) | – | readback | POST /action/channels_off | "ปิด 3 ช่อง" |
| stopstream (end+5) (O) | StopStream ONLY after channels_off is done (waits otherwise) | – | – | POST /action/stop (safe stop) | "ปิดช่อง+หยุดสตรีม" |
| recheck (+60 s) (O) | Channels still OFF? flip back OFF if needed | – | – | – | – |
| finish | Quit OBS (config), `ended` webhook with timeline, load + arm the next enabled planned night (B: ffplayout daily playlists) | plan.csv | `ended`, `armed` webhooks | – | Plan table |

### Plan, catalog, templates, locations (catalog.py)
| Function | What it does | API | GUI |
|---|---|---|---|
| Night plan (plan.csv) | date, start (20:55/20:25), code, tape_code, title, description, scroll_text, cover, video, enabled, dry_run, note; filled fields override, empty fields are generated | GET/POST/DELETE /plan, GET/POST /plan.csv, POST /night | "แผนล่วงหน้า" table, edit form, import/export CSV |
| Catalog lookup | Reads `stream_list.xlsx` (stdlib XLSX reader) or `.csv` by tape code: topic, Thai date, type, length, catalog description | – | – |
| Text templates (templates.json) | `{code} {tape_code} {topic} {day_th} {date_th} {type_th} {duration} {length_hm} {length_th} {body} {desc_footer} {desc_first_para} {desc_first_para_nocode} {fb_link} {yt_main_link} {yt_second_link}`; proofreading `fixes`; checks: title/description/share start with RERUN<code>, scroll text starts with เทปบันทึก and has no RERUN | GET/POST /templates, GET /plan/preview?code= | "แม่แบบข้อความ", "ดูตัวอย่างข้อความ" |
| Video locations (video_locations.csv) (B: ffplayout storage) | priority, label, path, host (mac/windows/any), kind (video/cover/any), enabled, note; search RERUN<tape>* in priority order, warn missing / duplicate with different sizes, free space per location | GET/POST /locations, GET/POST /locations.csv, GET /locations/find?tape= | "ที่เก็บวิดีโอ" table, CSV import/export, search box |

### Server, notifier, services
| Function | What it does | API | GUI |
|---|---|---|---|
| Local API (server.py) (B: scenescheduler) | 127.0.0.1:8765 (LAN optional), X-API-Key from `api_key` (0600) | all | – |
| GUI (gui.html) | Thai single-page app, any browser, refresh 5 s | GET / | all tabs |
| Arm / disarm | Arm current or a given code (optional dry_run); disarm stops automatic steps | POST /arm, POST /disarm | Arm/Disarm buttons |
| Webhook notifier (notify.py) (B: 24/7 Playout Discord notify) | Persistent outbox, exponential retry, HMAC-SHA256 `X-Signature`; events share_ready, share_partial, ended, error, preflight, armed, test | POST /action/notify_test | "ทดสอบส่งถึง RERUN Bot" |
| Host role + token refresher | Only `host_role=active` runs steps; only active+`token_refresher` refreshes; role change needs `confirm: "SWAP"` | GET/POST /config, GET /token | "ตั้งค่า" tab |
| Service | macOS launchd KeepAlive agent; Windows Task Scheduler at-logon + restart-on-failure running `supervise`; single-instance lock | – | – |
| Simulator (sim.py) | Fake OBS + Restream world persisted on disk for full real-path tests incl. kill/restart | `--sim` | SIM badge |
