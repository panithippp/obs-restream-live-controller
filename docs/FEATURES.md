# Live Controller OBS (RERUN)

Pure Python 3 (stdlib only) controller for a nightly livestream. It talks to OBS through obs-websocket and to Restream, serves a local GUI (`app/gui.html`) and an HTTP API on `http://127.0.0.1:8765/`, and runs the night from a scheduler. Seed data lives in `seed_examples/` (plan CSV, video locations, templates). Design notes are in `DESIGN.md`, `FUNCTIONS.md`, and `PROGRESS.md`.

The Thai user guide is [USER_GUIDE_TH.md](USER_GUIDE_TH.md). The HTTP API is documented in [app/API.md](app/API.md) and is also served at `GET /api-docs`.

### v2

- **Stream templates.** Editable step lists in `app/stream_templates/` (`rerun` stays the read-only built-in engine; `generic_live` is a general livestream). Steps can be timed from the start (`T`), after another step, or from the end of the video. Unsafe orders (stop before channels off, create a new Restream event) are rejected.
- **Scene editor.** Define OBS scenes (image, text, media, browser) and apply them. Existing scenes and sources are updated; nothing in OBS is deleted.
- **Schedules.** One-off or recurring runs (daily or weekly) of any template, beside `plan.csv`.
- **Startup auto-arm.** On launch the app loads the next enabled run from the plan and schedules and can arm it (`startup.auto_arm_on_start`). Global dry-run still only logs what it would do.

### v3

- **Text templates in the plan editor.** Title, description, share text, OBS scroll text, and cover text each have a template panel. Built-in wording comes from `the built-in defaults`; templates you save live in the app data file `text_templates.json`.
- **Database search and pull.** Search the tape list by code, Thai date, topic, or type, then fill every variable from that record. A video file in the configured locations can supply the length.
- **Manual values.** A value you type overrides the database for that variable. The preview labels each value as database, typed, calculated, or filled at live time.
- **Add to the database.** A tape that is not in the spreadsheet is saved to `tapes_local.json` in the app data directory. `stream_list.xlsx` is never modified. Duplicate codes are refused. New records are searchable and used by the plan and the engine.
- **New API.** `GET/POST/DELETE /text-templates`, `POST /text-templates/render`, and `/textdb/search`, `/textdb/tape`, `/textdb/videos`, `/textdb/local`, `/textdb/records`. Plan rows also accept `share_text` and `cover_text`. See [app/API.md](app/API.md).

### v3.2


Runtime files the app creates (`api_key`, `config.json`, webhook files, Restream token files, `nights/*/state.json`, and `logs/*.log`) are gitignored. Do not commit them.

### v3.9

- **OBS direct mode (no Restream, optional).** `direct.provider = obs_direct` (GUI: Settings → Stream mode). OBS streams straight to YouTube / Facebook / TikTok: OBS built-in single stream, Aitum Multistream (per-output start/stop via the `aitum-multistream` websocket vendor — unverified on macOS), or obs-multi-rtmp in sync-start mode (read-only; plugin config files are never edited). Restream stays the default.
- **Platform preparation per night.** YouTube Data API (OAuth: reusable key, broadcast title/description/thumbnail, watch link, go live / complete), Facebook Page Graph API (`live_videos`: title/description/permalink/key, thumbnail best effort), TikTok prep sheet with copy buttons + short-lived paste-key (TikTok has no public API; account approval state is shown).
- **Secrets are write-only** (`app/secretstore.py`, 0600 files or the macOS Keychain); nothing returns or logs a token or stream key. New template `rerun_direct`, new flow steps `dest_prepare / dest_start / dest_links / dest_stop / dest_recheck`, preflight check `dest_ready`, live-tab destination status card, factory reset covers the new data. Tests: `tests/run_sim_direct39.py` (fake YouTube/Facebook/Aitum/multi-rtmp/Keychain).

### v3.8

- **Start-from-nothing guide + factory reset.** `GETTING_STARTED_TH.md` / `GETTING_STARTED.md` walk a brand-new user from install to the first live. **Factory reset** (GUI: ตั้งค่า → ตั้งค่าขั้นสูง → คืนค่าโรงงาน, or `tools/factory_reset.sh`) wipes the tape DB, plan, schedules, edited text patterns, locations, SSH profiles/keys/cache, Restream accounts/tokens, Telegram, api key, config, logs and nights, and **keeps only the action templates** and the built-in defaults. It needs the typed phrase `FACTORY RESET`, is refused while a night is live, never runs by itself, and writes a verified full backup (`<data>.factory_reset_backup_<time>.tar.gz`, 0600) next to the data folder first. Video/cover files are never touched.
- **Public edition.** `tools/build_public.sh` builds `live-controller-obs-public/` from this private tree: no personal data (real tapes, plan, ids, names, screenshots, PDFs), placeholder ids, generic defaults, invented test fixtures, then a PII/secret scan that fails the build on any hit. The public tree starts empty and passes the same tests.
- **OBS on another machine.** New location column `obs_path` (app path prefix -> path as OBS sees it, `D:\VDO`, `\\nas\share`, `/mnt/x`), mapping for the SSH cache and for an "OBS drop folder"; OBS-side file check with a hidden throw-away input (`POST /obs/reach`) run at `obs_setup` (~30 min before) and `preflight` (~10 min before) with a Thai warning; **copy to the OBS drop folder** when nothing maps (`POST /obs/copy`, never overwrites).
- **Copy announcements.** Every automatic copy (SSH cache fetch, copy to the OBS folder) is listed under "ไฟล์ที่คัดลอก", shown as a toast and sent to Telegram: file, source location, destination folder, created name, size, free space left. Folders are configurable (defaults: `<data>/ssh_cache/<profile>/...`, drop folder `<folder>/video/` and `<folder>/cover/`). Nothing is overwritten silently, originals are never deleted.
- Endpoints in `app/API.md` (Factory reset / OBS on another machine / Copied files). Tests: `tests/run_sim_factory38.py`, `tests/run_sim_obsmap38.py`; all suites: `tests/run_all.sh`.

### v3.7

- **Tape database menu (ฐานข้อมูลเทป).** Browse and search all tapes (code, Thai date, topic, type, description; filters: edited / added in the app / no description / year; paging), open one to edit or add a new tape. Fields: recording date (date picker ⇄ Buddhist-year `YYMMDD` code, kept consistent — typing the code sets the date and vice versa; impossible dates refused; the Thai date text and weekday are generated from the code and match all 244 existing rows), topic, type, length (`1H23M`/`45M`, hint from the video file name), description/body, notes, **video** and **cover** (dropdown of the files found for that tape in your locations, or a click-through file picker — local or SSH — with a **cover thumbnail preview**).
- **Safe saving.** *Validate → show diff (old/new per field) → tick confirm → save.* The save is rejected if anything changed after the diff (hash check). Every save first copies `tapes_local.json` to `tapes_local.json.bak-YYYYmmdd-HHMMSS`; backups can be listed and restored (typed `RESTORE`; the current file is backed up first). An audit line (no text content) is appended to `tapedb_audit.log`.
- **Extends the existing database, no fork.** `stream_list.xlsx` is still never written. Edits of its tapes are stored as small *edit records* (only the changed columns) in the app's `tapes_local.json` and applied on top by `catalog.load_catalog`, so the engine (`resolve_night`), the text templates (`/textdb/*`) and the plan editor see the new values; setting a value back to the stream_list one drops it. New tapes use the same record format as v3's add-to-database (`POST /textdb/records`, which now also makes backups). A video/cover chosen here is tried first by the finder (`db_pick`).
- **Live preview** of the rendered RERUN title, description and OBS scroll text for any live code, using the same code as the engine (tests assert preview = `resolve_night`); the draft is never saved by previewing.
- **Delete** needs the typed phrase `DELETE <code>` plus a second confirm: an app-added tape is removed; for a stream_list tape it only reverts the app's edits (the xlsx row cannot be deleted). **Video/cover files are never deleted or modified.**
- Endpoints `/tapedb/*`: see `app/API.md`. Tests: `tests/run_sim_tapedb37.py`.

### v3.6

- **Folder picker (ที่เก็บวิดีโอ tab).** Each location row has a **📁 เลือก…** button: click through drives/folders (read-only server endpoint `/fs/*`, hidden `.`/`$` names filtered, directories only, media files shown for confirmation). The path box is read-only (✎ to type by hand).
- **SSH storage (“ตั้งค่าที่เก็บผ่าน SSH”).** Add host/IP, port, user → *check host key* (fingerprint shown, you confirm it; then pinned with `StrictHostKeyChecking=yes` in the app's own `known_hosts`) → enter the password **once**: the app generates an ed25519 key, installs its public half into `~/.ssh/authorized_keys` over SFTP (works without a remote shell) and **does not keep the password**. Fallback mode: password in the macOS Keychain (`security` CLI; never a file, never returned by the API). Browse remote folders by clicking, test the connection, and add the folder as a location row (`ssh://<profile>/<folder>`). The video finder lists/searches it over SFTP (depth 3).
- **Playback.** OBS cannot play a file that lives on another machine. A video found over SSH is only offered as `path` after it has been **copied into the local cache** (`⬇ ดึงไฟล์มาที่เครื่อง`: resumable `reget`, size verified, atomic rename, disk-space and `ssh.cache_max_gb` guards). Alternative that needs no code: mount the share yourself (SMB/NFS/sshfs) and pick it as a normal folder under `/Volumes`.
- **Password endpoint is loopback-only** (403 from LAN clients, because the GUI is plain http there).
- **Action queue.** The แอ็กชัน tab opens on the easy-read queue: one line per step in time order (T-relative time, real clock when a night using that template is loaded, Thai name, what it does, status). **⚙ ตั้งค่าแอ็กชัน** opens the v3.4 actions editor (all actions, edit/add/remove); **← กลับ** returns to the queue. `GET /action-queue`.
- Endpoints `/fs/*`, `/ssh/*`, `/action-queue`: see `app/API.md`. Tests: `tests/run_sim_ssh36.py` (needs `pip install asyncssh` for the *test-only* fake SSH server; the app itself uses only the system `ssh`/`sftp`/`ssh-keyscan`).
- Not implemented: sshfs/SMB auto-mount, Windows hosts reached over SSH with drive-letter paths, uploading to remote storage.

### v3.5

- **Restream accounts (ตั้งค่า → ตั้งค่า Restream).** Other people can use their own Restream account: create a Restream developer app, enter its Client ID and Client Secret (stored 0600 under `restream_accounts/<id>/`, never shown or returned again — only a masked ID and fingerprints), register the redirect URI shown in the page, press **Connect Restream account** (OAuth authorization-code flow back to this app), then pick the **show** and map the **channel roles** (the 3 RERUN channels) from drop-downs filled from the Restream API. List, switch (★ active account), refresh and disconnect accounts. The existing account keeps working unchanged and is shown as "บัญชีเดิม"; migration is non-destructive (nothing moved, a backup copy in `restream_backup_v35_<time>/`). Tokens refresh per account; only the active account is used by flows. Switching is refused while a night is live (and needs confirmation while one is armed). `config.json` is never rewritten with another account's values.
- **Live channel status panel (คืนนี้ tab).** Read-only table of all channels: enabled on/off, connection state (streaming/connecting/disconnected), outgoing bitrate, viewers, watch link, plus ingest bitrate, fps, resolution, codec and uptime — only what Restream really sends (`-` otherwise). Refreshes every 5 s with a shared 4 s server cache and a single lazy WebSocket, so it is rate-limit friendly.
- New endpoints under `/restream/*` and `/oauth/restream/callback`: see `app/API.md`. Tests: `tests/run_sim_rs35.py` (fake Restream).

#### How another person creates a Restream developer app and connects it

1. Sign in at <https://developers.restream.io> with your Restream account → **Create App**.
2. Copy the **Client ID** and **Client Secret**.
3. Under **Redirect URI's** add exactly the URI shown in the app (default `http://127.0.0.1:8765/oauth/restream/callback`; if you open the GUI from another computer use the address you really browse with, e.g. `http://192.0.2.20:8765/oauth/restream/callback`).
4. Under **Scopes** tick `profile.read`, `channels.read`, `channels.write`, `stream.read`, `events.read`, `events.write` (the ones your plan offers) and save.
5. In the GUI: **ตั้งค่า → ตั้งค่า Restream → เพิ่มบัญชี Restream**, paste the two values, then **เชื่อมต่อบัญชี Restream**, log in and allow. You return to the app automatically.
6. Press **ตั้งค่า show/ช่อง**, choose the show and map the channels, save, then **ใช้บัญชีนี้**.

Rollback: stop the app and restore `~/GrokOBS/app/code.bak-v35pre-<time>` (the old code ignores the extra files); delete `restream_accounts.json` if you want to forget the accounts. The original `~/GrokOBS/.restream/` is never modified by v3.5.

### v3.4

- **Drop-downs instead of typing.** Plan form and schedule form: start time, date (calendar), tape code (searchable list from the database), video and cover (files found for the tape), template, repeat days and extra schedule values are chosen from lists. The schedule "values" JSON box is now a form (JSON kept under *Advanced*).
- **Variable helper.** Every text field has an *Insert variable* list (only the variables that really work in that field) and a Thai warning for unknown or not-expanded `{variables}`. Legend with examples and the date-code explanation (`RERUN<code>`, Thai Buddhist-year `YYMMDD`, e.g. 30 Nov 2026 = `691130`) is in the **แม่แบบข้อความ** tab; the variable list comes from `texttpl.py` (`VAR_DOC`, `RERUN_ALLOWED`, `GENERIC_ALLOWED`).
- **Pattern manager.** New / duplicate / rename / delete (with confirm) for your own text patterns with a live preview; ★ default patterns can be edited but not deleted or renamed. Saving a RERUN pattern with an unknown variable is refused.
- **Actions menu (แอ็กชัน tab).** Add, edit, reorder, duplicate and delete the steps ("actions") of a live template with a drop-down for the action type, Thai description, structured parameter forms (scene/source/channel/check lists), validation of the parameters, confirm before overwriting, and *duplicate to edit* for the built-in `rerun` flow (it stays read-only; `duplicate`/`create_only` never overwrite an existing template).
- New endpoints: `GET /text-templates/variables`, `GET /form-options`, `GET /action-options`, `POST /text-templates/duplicate`, `POST /text-templates/rename`, `create_only` on `POST /stream-templates` (see `app/API.md`). Test: `tests/run_sim_gui34.py`.

### v3.3

- **Startup auto-arm.** On launch the app arms a loaded night only when the plan row is enabled, the date is today (Bangkok), the start time is still ahead, and the night's status is `loaded`.
- **Telegram alerts.** Optional notify-only messages (live started, the share text, VDO switched, channels off, ended, and problem alerts) using `telegram_token` and `telegram_chat_id` in the app data directory. Those files are gitignored.
- **Web login key help.** The key is random per install per host (see below). The macOS installer — and the app at startup if the icon is missing — creates a Desktop icon **RERUN Login Key** that shows the key in Terminal. The GUI explains how to find the key on first login and if a stored key is rejected (401). Loopback still logs in automatically.

## Install on macOS

From the repo root. This copies the app to `~/GrokOBS/app/code`, initializes data, and loads a launchd agent (standby, global dry-run).

```bash
./install_mac.sh
```

Copy and init only, without launchd:

```bash
./install_mac.sh --no-launchd
```

Unload the launchd agent (keeps data):

```bash
./install_mac.sh --uninstall
```

Then open `http://127.0.0.1:8765/`. On the same Mac the page logs in automatically. The installer also creates a Desktop icon **RERUN Login Key**. See [Web login key](#web-login-key-random-per-install-per-host).

## Install on Windows

Run in PowerShell from the repo root. This copies the app to `%USERPROFILE%\GrokOBS\app\code`, initializes data, and registers a logon scheduled task (standby, global dry-run). No admin required.

```powershell
powershell -ExecutionPolicy Bypass -File install_windows.ps1
```

Copy and init only, without the scheduled task:

```powershell
powershell -ExecutionPolicy Bypass -File install_windows.ps1 -NoTask
```

Remove the task (keeps data):

```powershell
powershell -ExecutionPolicy Bypass -File install_windows.ps1 -Uninstall
```

Then open `http://127.0.0.1:8765/`. On that PC the page logs in automatically; from another device use the key in `%USERPROFILE%\GrokOBS\app\api_key`. See [Web login key](#web-login-key-random-per-install-per-host). On this streaming PC, OBS WebSocket is often port 4456 — set that in the GUI under ตั้งค่า.

## Web login key (random per install per host)

The web login key is **random per install per host**. It is not in the repo. Never commit or publish the actual key value. Full details are in [app/API.md](app/API.md).

- **Location:** `~/GrokOBS/app/api_key` (Windows: `%USERPROFILE%\GrokOBS\app\api_key`), mode 0600.
- **Created** on first start if the file is missing or empty (`secrets.token_urlsafe(24)`).
- **Persists** across code updates and restarts unless you delete the file.
- **View it:** on the Mac running the app, double-click **RERUN Login Key** on the Desktop (created by `./install_mac.sh` or by the app if the icon is missing), or run `cat ~/GrokOBS/app/api_key` in Terminal.
- **Reuse on another machine:** copy the `api_key` file to the same path there.
- **Reset:** delete the file and restart the app, for example `launchctl kickstart -k gui/$(id -u)/com.grokobs.rerun-app`. A new key is generated; other devices must enter the new one.
- Opening `http://127.0.0.1:8765/` on the same machine logs in automatically. Other devices on the LAN must paste the key.

---

# Live Controller OBS (RERUN)

แอป Python 3 ล้วน (ใช้เฉพาะไลบรารีมาตรฐาน) สำหรับควบคุมไลฟ์สดรายคืน สั่ง OBS ผ่าน obs-websocket และสั่ง Restream มีหน้าจอควบคุม (`app/gui.html`) และ HTTP API ที่ `http://127.0.0.1:8765/` พร้อมตัวจัดตารางคืนไลฟ์ ไฟล์ตั้งต้นอยู่ใน `seed_examples/` (แผน CSV, ที่เก็บวิดีโอ, แม่แบบ) รายละเอียดการออกแบบอยู่ใน `DESIGN.md`, `FUNCTIONS.md`, และ `PROGRESS.md`

คู่มือใช้งานภาษาไทย: [USER_GUIDE_TH.md](USER_GUIDE_TH.md) เอกสาร HTTP API: [app/API.md](app/API.md) และให้บริการที่ `GET /api-docs` ด้วย

### ฉบับ 2

- **แม่แบบไลฟ์.** ลำดับขั้นตอนที่แก้ได้ใน `app/stream_templates/` (`rerun` เป็นเครื่องยนต์เดิม ดูได้อย่างเดียว; `generic_live` เป็นตัวอย่างไลฟ์ทั่วไป) ตั้งเวลาได้แบบเทียบเวลาเริ่ม (`T`), หลังขั้นอื่น, หรือเทียบเวลาวิดีโอจบ ลำดับที่ไม่ปลอดภัย (หยุดสตรีมก่อนปิดช่อง, สร้างอีเวนต์ใหม่) จะบันทึกไม่ได้
- **ตัวแก้ไขฉาก.** กำหนดฉาก OBS (รูป, ข้อความ, วิดีโอ, เว็บ) แล้วส่งไป OBS ฉากและแหล่งที่มีอยู่จะถูกอัปเดต ไม่มีอะไรใน OBS ถูกลบ
- **ตารางไลฟ์.** นัดไลฟ์ครั้งเดียว หรือซ้ำทุกวัน/รายสัปดาห์ ด้วยแม่แบบใดก็ได้ คู่กับ `plan.csv`
- **arm อัตโนมัติตอนเปิดโปรแกรม.** ตอนเริ่มแอปจะโหลดไลฟ์ถัดไปที่เปิดใช้จากแผนและตาราง แล้ว arm ให้ได้ (`startup.auto_arm_on_start`) ถ้าเปิดโหมดทดลองทั้งระบบ จะบันทึกแค่สิ่งที่จะทำ

### ฉบับ 3

- **แม่แบบข้อความในหน้าแผน.** ชื่อเรื่อง, คำอธิบาย, ข้อความแชร์, ข้อความวิ่ง OBS และข้อความบนปก มีแผงแม่แบบ แม่แบบมาตรฐานมาจาก `the built-in defaults` แม่แบบที่บันทึกเองอยู่ในไฟล์ข้อมูลแอป `text_templates.json`
- **ค้นและดึงจากฐานข้อมูล.** ค้นด้วยรหัสเทป, วันที่ภาษาไทย, หัวข้อ หรือประเภท แล้วเติมตัวแปรจากเทปนั้น ไฟล์วิดีโอในที่เก็บที่ตั้งไว้ใช้หาความยาวได้
- **ค่าที่พิมพ์เอง.** ค่าที่พิมพ์ทับค่าจากฐานข้อมูลของตัวแปรนั้น ตัวอย่างข้อความป้ายที่มาว่ามาจากฐานข้อมูล, พิมพ์เอง, คำนวณ หรือเติมตอนไลฟ์
- **เพิ่มลงฐานข้อมูล.** เทปที่ไม่มีในสเปรดชีตถูกบันทึกที่ `tapes_local.json` ในโฟลเดอร์ข้อมูลของแอป ไม่มีการแก้ `stream_list.xlsx` รหัสซ้ำจะถูกปฏิเสธ รายการใหม่ค้นหาเจอและใช้ในแผนกับเอนจินได้ทันที
- **API ใหม่.** `GET/POST/DELETE /text-templates`, `POST /text-templates/render` และ `/textdb/search`, `/textdb/tape`, `/textdb/videos`, `/textdb/local`, `/textdb/records` แถวแผนรับ `share_text` และ `cover_text` ดู [app/API.md](app/API.md)

### ฉบับ 3.2


ไฟล์ที่แอปสร้างตอนรัน (`api_key`, `config.json`, ไฟล์ webhook, ไฟล์โทเคน Restream, `nights/*/state.json`, และ `logs/*.log`) ถูกกันไว้ใน `.gitignore` อย่าคอมมิตไฟล์เหล่านี้

### ฉบับ 3.9

- **โหมด OBS ตรง (ไม่ใช้ Restream, ไม่บังคับ).** `direct.provider = obs_direct` (หน้าเว็บ: ตั้งค่า → โหมดสตรีม) OBS ส่งตรงไป YouTube / Facebook / TikTok: สตรีมในตัวของ OBS, Aitum Multistream (สั่งเริ่ม/หยุดรายช่องผ่าน WebSocket vendor `aitum-multistream` — ยังไม่ยืนยันบน macOS) หรือ obs-multi-rtmp แบบ sync-start (อ่านอย่างเดียว ไม่แก้ไฟล์ปลั๊กอิน). ค่าเริ่มต้นยังเป็น Restream.
- **เตรียมฝั่งแพลตฟอร์มทุกคืน.** YouTube Data API (OAuth: คีย์คงที่, ชื่อ/คำอธิบาย/ปก, ลิงก์ดู, ขึ้นไลฟ์/จบ), Facebook Graph API ของเพจ (`live_videos`: ชื่อ/คำอธิบาย/ลิงก์/คีย์, ปกแบบลองทำ), TikTok แผ่นเตรียมไลฟ์พร้อมปุ่มคัดลอก + ช่องวางคีย์อายุสั้น (TikTok ไม่มี API สาธารณะ แสดงสถานะการอนุมัติบัญชี).
- **รหัสลับเป็นเขียนอย่างเดียว** (`app/secretstore.py` ไฟล์ 0600 หรือ Keychain ของ macOS) ไม่มีส่วนใดคืนหรือบันทึกโทเคน/คีย์สตรีม. แม่แบบใหม่ `rerun_direct`, ขั้นตอนใหม่ `dest_prepare / dest_start / dest_links / dest_stop / dest_recheck`, ตัวตรวจ preflight `dest_ready`, การ์ดสถานะปลายทางในหน้า “คืนนี้”, คืนค่าโรงงานครอบคลุมข้อมูลใหม่. ทดสอบ: `tests/run_sim_direct39.py`.

### ฉบับ 3.8

- **คู่มือเริ่มจากศูนย์ + คืนค่าโรงงาน.** `GETTING_STARTED_TH.md` / `GETTING_STARTED.md` พาผู้ใช้ใหม่ตั้งแต่ติดตั้งจนไลฟ์ครั้งแรก **คืนค่าโรงงาน** (หน้าเว็บ: ตั้งค่า → ตั้งค่าขั้นสูง → คืนค่าโรงงาน หรือ `tools/factory_reset.sh`) ล้างฐานข้อมูลเทป แผน ตารางไลฟ์ แม่แบบข้อความที่แก้ ที่เก็บวิดีโอ โปรไฟล์/กุญแจ/แคช SSH บัญชี/โทเคน Restream Telegram รหัสเข้าใช้ ค่าตั้งค่า ล็อกและประวัติคืนไลฟ์ **เก็บไว้เฉพาะแม่แบบแอ็กชัน** กับค่ามาตรฐานในโปรแกรม ต้องพิมพ์ `FACTORY RESET` ทำไม่ได้ขณะกำลังไลฟ์ ไม่ทำเองอัตโนมัติ และสำรองทั้งหมดเป็น `.tar.gz` (สิทธิ์ 0600 ตรวจอ่านได้แล้ว) ไว้ข้างโฟลเดอร์ข้อมูลก่อนลบ ไม่แตะไฟล์วิดีโอ/ปก
- **ฉบับสาธารณะ.** `tools/build_public.sh` สร้าง `live-controller-obs-public/` จากต้นไม้ส่วนตัว: ไม่มีข้อมูลส่วนตัว (เทปจริง แผน รหัส ชื่อ ภาพหน้าจอ PDF) ใช้รหัสตัวอย่าง ค่ามาตรฐานทั่วไป ข้อมูลทดสอบสมมติ แล้วสแกน PII/ความลับ ถ้าเจอแม้แต่จุดเดียวจะ build ไม่ผ่าน ฉบับนี้เริ่มจากว่างเปล่าและผ่านชุดทดสอบเดียวกัน
- **OBS อยู่คนละเครื่อง.** คอลัมน์ใหม่ `obs_path` ในที่เก็บวิดีโอ (พาธบนเครื่องนี้ → พาธที่ OBS เห็น เช่น `D:\VDO`, `\\nas\share`, `/mnt/x`) แมปแคช SSH และ “โฟลเดอร์ฝั่ง OBS” ตรวจว่า OBS เปิดไฟล์ได้จริงด้วยอินพุตทดสอบที่ซ่อนและลบทิ้ง (`POST /obs/reach`) ตอน `obs_setup` (~30 นาทีก่อน) และ `preflight` (~10 นาทีก่อน) พร้อมคำเตือนภาษาไทย ถ้าแมปไม่ได้ **คัดลอกไปโฟลเดอร์ฝั่ง OBS** (`POST /obs/copy` ไม่เขียนทับ)
- **แจ้งทุกครั้งที่คัดลอก.** ทุกการคัดลอกอัตโนมัติ (ดึงจาก SSH เข้าแคช, คัดลอกไปโฟลเดอร์ฝั่ง OBS) ขึ้นในรายการ “ไฟล์ที่คัดลอก” เป็น toast และส่ง Telegram: ไฟล์ ที่มา โฟลเดอร์ปลายทาง ชื่อที่สร้าง ขนาด พื้นที่ว่างที่เหลือ ตั้งโฟลเดอร์ได้ (ค่าเริ่มต้น `<data>/ssh_cache/<ที่เก็บ>/...` และ `<โฟลเดอร์>/video/` กับ `<โฟลเดอร์>/cover/`) ไม่เขียนทับเงียบ ๆ ไม่ลบต้นฉบับ
- endpoint ดู `app/API.md` · ทดสอบ `tests/run_sim_factory38.py`, `tests/run_sim_obsmap38.py` · รันทั้งหมด `tests/run_all.sh`

### ฉบับ 3.7

- **เมนูฐานข้อมูลเทป.** เรียกดู/ค้นหาเทปทั้งหมด (รหัส วันที่ไทย หัวข้อ ประเภท คำอธิบาย · กรอง: ที่แก้ไขแล้ว / ที่เพิ่มในแอป / ยังไม่มีคำอธิบาย / ปี · แบ่งหน้า) แล้วเปิดเพื่อแก้ไข หรือเพิ่มเทปใหม่ ช่องที่แก้ได้: วันที่บันทึก (เลือกจากปฏิทิน ⇄ รหัส `ปปดดวว` ปี พ.ศ. ผูกกันตลอด — พิมพ์รหัสแล้ววันที่เปลี่ยนตาม และกลับกัน · วันที่ที่ไม่มีจริงจะถูกปฏิเสธ · ข้อความวันที่ไทยและวันในสัปดาห์สร้างจากรหัส ตรงกับเทปเดิมทั้ง 244 รายการ) หัวข้อ ประเภท ความยาว (`1H23M`/`45M` มีคำใบ้จากชื่อไฟล์วิดีโอ) คำอธิบาย/เนื้อหา หมายเหตุ **ไฟล์วิดีโอ** และ **ไฟล์ปก** (เลือกจากรายการไฟล์ที่พบของเทปนั้นในที่เก็บ หรือคลิกเลือกจากโฟลเดอร์ — ในเครื่องหรือ SSH — พร้อม **ตัวอย่างภาพปก**)
- **บันทึกอย่างปลอดภัย.** *ตรวจความถูกต้อง → แสดงความต่าง (เดิม/ใหม่ทีละช่อง) → ติ๊กยืนยัน → บันทึก* ถ้ามีอะไรเปลี่ยนหลังดูความต่างจะไม่ยอมบันทึก (ตรวจ hash) ทุกครั้งที่บันทึกระบบสำรอง `tapes_local.json` เป็น `tapes_local.json.bak-ปปปปดดวว-ชชนนวว` ก่อน ดู/กู้คืนไฟล์สำรองได้ (พิมพ์ `RESTORE` และสำรองไฟล์ปัจจุบันให้ก่อน) และมีบันทึกการใช้งานใน `tapedb_audit.log` (ไม่เก็บเนื้อหาข้อความ)
- **ต่อยอดฐานข้อมูลเดิม ไม่แยกระบบ.** ไฟล์ `stream_list.xlsx` ยังไม่ถูกเขียนทับ การแก้เทปในไฟล์นั้นเก็บเป็น “รายการแก้ไข” เล็กๆ (เฉพาะช่องที่เปลี่ยน) ใน `tapes_local.json` ของแอป แล้ว `catalog.load_catalog` นำไปทับให้ ทำให้เครื่องยนต์ (`resolve_night`) แม่แบบข้อความ (`/textdb/*`) และตัวแก้แผนเห็นค่าใหม่ทั้งหมด · ตั้งค่ากลับเป็นค่าเดิมของ stream_list รายการแก้ไขจะหายไปเอง · เทปใหม่ใช้รูปแบบเดียวกับ “เพิ่มลงฐานข้อมูล” ของ v3 (`POST /textdb/records` ซึ่งตอนนี้สำรองไฟล์ให้ด้วย) · ไฟล์วิดีโอ/ปกที่เลือกไว้ที่นี่ตัวค้นหาใช้ก่อนเสมอ
- **ตัวอย่างสด** ของชื่อไลฟ์ RERUN คำอธิบาย และข้อความวิ่ง OBS สำหรับรหัสไลฟ์ใดก็ได้ ใช้โค้ดเดียวกับเครื่องยนต์ (เทสต์ยืนยันว่าตรงกับ `resolve_night`) และไม่บันทึกอะไรเลย
- **ลบ** ต้องพิมพ์ `DELETE <รหัส>` และกดยืนยันอีกครั้ง: เทปที่เพิ่มในแอปจะถูกลบรายการ ส่วนเทปจาก stream_list จะเป็นการ “ย้อนกลับการแก้ไข” เท่านั้น (ลบแถวใน xlsx ไม่ได้) **ไม่มีการลบหรือแก้ไฟล์วิดีโอ/ปกจริง**
- endpoint `/tapedb/*` ดู `app/API.md` · ทดสอบด้วย `tests/run_sim_tapedb37.py`

### ฉบับ 3.6

- **เลือกโฟลเดอร์ด้วยการคลิก (แท็บ ที่เก็บวิดีโอ).** ทุกแถวมีปุ่ม **📁 เลือก…** คลิกเข้าไดรฟ์/โฟลเดอร์ได้เลย (อ่านอย่างเดียว ซ่อนชื่อที่ขึ้นต้นด้วย `.`/`$` แสดงเฉพาะโฟลเดอร์ + ไฟล์วิดีโอ/รูปให้ดูยืนยัน) ช่องพาธอ่านอย่างเดียว (กด ✎ ถ้าอยากพิมพ์เอง)
- **ที่เก็บผ่าน SSH (“ตั้งค่าที่เก็บผ่าน SSH”).** ใส่โฮสต์/IP พอร์ต ชื่อผู้ใช้ → ตรวจกุญแจเครื่องปลายทาง (แสดงลายนิ้วมือให้ยืนยัน แล้วล็อกไว้ใน `known_hosts` ของแอป) → ใส่รหัสผ่าน **ครั้งเดียว** ระบบสร้างกุญแจ ed25519 และติดตั้งฝั่งสาธารณะลง `~/.ssh/authorized_keys` ผ่าน SFTP โดย **ไม่เก็บรหัสผ่าน** · โหมดสำรอง: เก็บรหัสผ่านใน Keychain ของ macOS (ไม่เขียนลงไฟล์ ไม่ส่งกลับทาง API) · คลิกเลือกโฟลเดอร์บนเซิร์ฟเวอร์ ทดสอบการเชื่อมต่อ แล้วเพิ่มเป็นแถวที่เก็บ (`ssh://<โปรไฟล์>/<โฟลเดอร์>`) ตัวค้นหาเทปค้นผ่าน SFTP ได้ (ลึก 3 ชั้น)
- **การเล่นไฟล์.** OBS เล่นไฟล์ที่อยู่เครื่องอื่นตรงๆ ไม่ได้ ไฟล์ที่เจอทาง SSH จะถูกใช้เล่นได้ก็ต่อเมื่อ **ดึงมาไว้ในแคชของเครื่องนี้** แล้ว (ปุ่ม ⬇ ดึงไฟล์มาที่เครื่อง: ต่อจากที่ค้างได้ ตรวจขนาด เปลี่ยนชื่อแบบอะตอมมิก ตรวจที่ว่างดิสก์และเพดาน `ssh.cache_max_gb`) · ทางเลือกอื่น: เมานต์ SMB/NFS/sshfs เองแล้วเลือกเป็นโฟลเดอร์ปกติใต้ `/Volumes`
- **ใส่รหัสผ่านได้จากเครื่องที่รันโปรแกรมเท่านั้น** (เปิด 127.0.0.1) — ผ่าน LAN จะถูกปฏิเสธ (403) เพราะเป็น http ที่ไม่เข้ารหัส
- **คิวแอ็กชัน.** แท็บ แอ็กชัน เปิดมาเป็นคิวอ่านง่าย: หนึ่งบรรทัดต่อหนึ่งขั้นตอน เรียงตามเวลา (เวลาเทียบ T, นาฬิกาจริงเมื่อโหลดคืนที่ใช้แม่แบบนั้น, ชื่อไทย, ทำอะไร, สถานะ) · ปุ่ม **⚙ ตั้งค่าแอ็กชัน** เปิดหน้าแก้แอ็กชันทั้งหมดของ v3.4 · ปุ่ม **← กลับ** กลับมาที่คิว
- endpoint `/fs/*`, `/ssh/*`, `/action-queue` ดู `app/API.md` · ทดสอบด้วย `tests/run_sim_ssh36.py` (ต้อง `pip install asyncssh` เฉพาะเซิร์ฟเวอร์ SSH จำลองสำหรับทดสอบ ตัวแอปใช้ `ssh`/`sftp`/`ssh-keyscan` ของระบบเท่านั้น)
- ยังไม่ทำ: เมานต์ sshfs/SMB อัตโนมัติ, เครื่อง Windows ที่เข้าผ่าน SSH ด้วยพาธตัวอักษรไดรฟ์, การอัปโหลดขึ้นที่เก็บระยะไกล

### ฉบับ 3.5

- **บัญชี Restream หลายบัญชี (ตั้งค่า → ตั้งค่า Restream).** ผู้ใช้อื่นนำบัญชี Restream ของตัวเองมาใช้ได้: สร้างแอป developer ที่ Restream ใส่ Client ID และ Client Secret (เก็บไฟล์สิทธิ์ 0600 ใน `restream_accounts/<id>/` ไม่แสดงและไม่ส่งกลับ มีแค่ ID ที่ปิดบังกับลายนิ้วมือ) ลงทะเบียน Redirect URI ที่หน้าจอแสดง กด **เชื่อมต่อบัญชี Restream** (OAuth authorization-code กลับมาที่แอปนี้) แล้วเลือก **show** และจับคู่ **บทบาทของช่อง** (3 ช่อง RERUN) จากรายการที่ดึงจาก Restream API ดูรายการ สลับบัญชีที่ใช้งาน (★) ต่ออายุโทเคน และถอดการเชื่อมต่อได้ บัญชีเดิมใช้ต่อได้เหมือนเดิมและแสดงเป็น "บัญชีเดิม" การย้ายข้อมูลไม่ทำลายของเดิม (ไม่ย้ายไฟล์ มีสำเนาสำรองใน `restream_backup_v35_<เวลา>/`) โทเคนต่ออายุแยกตามบัญชี และไลฟ์ใช้เฉพาะบัญชีที่ใช้งานอยู่ สลับไม่ได้ขณะกำลังไลฟ์ (และต้องยืนยันถ้ามีรายการ arm ไว้) `config.json` ไม่ถูกเขียนทับด้วยค่าของบัญชีอื่น
- **แผงสถานะช่องสด (แท็บ คืนนี้).** ตารางอ่านอย่างเดียวของทุกช่อง: เปิด/ปิด สถานะการเชื่อมต่อ (กำลังสตรีม/กำลังเชื่อมต่อ/หลุด) บิตเรตขาออก ผู้ชม ลิงก์ดู และข้อมูลสัญญาณเข้า (บิตเรต เฟรมเรต ความละเอียด โคเดก เวลาที่ออนแอร์) — แสดงเฉพาะที่ Restream ส่งมาจริง ไม่มีค่าแสดง `-` รีเฟรชทุก 5 วินาที แคชฝั่งเซิร์ฟเวอร์ 4 วินาทีและใช้ WebSocket เดียวแบบเปิดเมื่อมีคนดู จึงไม่ยิง API ถี่
- endpoint ใหม่ `/restream/*` และ `/oauth/restream/callback` ดู `app/API.md` · ทดสอบด้วย `tests/run_sim_rs35.py` (Restream จำลอง)

#### วิธีสร้างแอป Restream (developer app) และเชื่อมต่อ

1. เข้า <https://developers.restream.io> ด้วยบัญชี Restream ของคุณ → **Create App**
2. คัดลอก **Client ID** และ **Client Secret**
3. ที่ **Redirect URI's** เพิ่ม URI ตามที่แอปแสดงเป๊ะ ๆ (ค่าเริ่มต้น `http://127.0.0.1:8765/oauth/restream/callback` ถ้าเปิดหน้าเว็บจากเครื่องอื่นให้ใช้ที่อยู่ที่เปิดจริง เช่น `http://192.0.2.20:8765/oauth/restream/callback`)
4. ที่ **Scopes** ติ๊ก `profile.read`, `channels.read`, `channels.write`, `stream.read`, `events.read`, `events.write` (เท่าที่แผนของคุณมี) แล้วบันทึก
5. ในหน้าเว็บ: **ตั้งค่า → ตั้งค่า Restream → เพิ่มบัญชี Restream** วางค่าทั้งสอง แล้วกด **เชื่อมต่อบัญชี Restream** ล็อกอินและกดอนุญาต ระบบจะพากลับมาที่แอปเอง
6. กด **ตั้งค่า show/ช่อง** เลือก show และจับคู่ช่อง บันทึก แล้วกด **ใช้บัญชีนี้**

วิธีย้อนกลับ: หยุดแอปแล้วคืนโค้ดจาก `~/GrokOBS/app/code.bak-v35pre-<เวลา>` (โค้ดเก่าไม่สนใจไฟล์ที่เพิ่ม) ลบ `restream_accounts.json` ถ้าต้องการลืมบัญชีที่เพิ่ม โฟลเดอร์เดิม `~/GrokOBS/.restream/` ไม่ถูกแก้โดย v3.5

### ฉบับ 3.4

- **เลือกจากรายการแทนการพิมพ์.** ฟอร์มแผนล่วงหน้าและตารางไลฟ์: เวลาเริ่ม วันที่ (ปฏิทิน) รหัสเทป (ค้นหาจากฐานข้อมูลได้) ไฟล์วิดีโอ/ปก (ไฟล์ที่ค้นเจอของเทปนั้น) แม่แบบ วันที่ซ้ำ และค่าเพิ่มเติมของตาราง เลือกจากรายการทั้งหมด ช่อง JSON "ค่าสำหรับแต่ละครั้ง" กลายเป็นฟอร์ม (ยังดู/นำเข้า JSON ได้ในหัวข้อขั้นสูง)
- **ตัวช่วยตัวแปร.** ทุกช่องข้อความมีปุ่ม “แทรกตัวแปร” (แสดงเฉพาะตัวแปรที่ใช้ได้จริงในช่องนั้น) และเตือนเป็นภาษาไทยเมื่อพิมพ์ตัวแปรที่ไม่รู้จักหรือไม่ถูกแทนค่า ในแท็บ **แม่แบบข้อความ** มีคู่มือตัวแปรพร้อมตัวอย่างจริงและคำอธิบายรหัสวันที่ (`RERUN<รหัส>` = ปี พ.ศ. 2 หลักท้าย+เดือน+วัน เช่น 30 พ.ย. 2026 = `691130`) รายการตัวแปรมาจากโค้ด `texttpl.py`
- **จัดการรูปแบบข้อความ.** สร้างใหม่ / ทำสำเนา / เปลี่ยนชื่อ / ลบ (ถามยืนยัน) พร้อมตัวอย่างสด รูปแบบมาตรฐาน ★ แก้ได้แต่ลบหรือเปลี่ยนชื่อไม่ได้ และบันทึกรูปแบบ RERUN ที่มีตัวแปรไม่รู้จักไม่ได้
- **เมนูแอ็กชัน.** เพิ่ม/แก้/เรียง/ทำซ้ำ/ลบแอ็กชัน (ขั้นตอน) ของแม่แบบไลฟ์ เลือกชนิดจากรายการพร้อมคำอธิบายไทย ฟอร์มค่าของแต่ละชนิด (ฉาก/แหล่ง/ช่อง/รายการเช็ก) ตรวจความถูกต้องก่อนบันทึก ถามยืนยันก่อนบันทึกทับ และ “ทำสำเนาเพื่อแก้ไข” สำหรับแม่แบบ `rerun` ตั้งต้น (ยังเป็นแบบอ่านอย่างเดียว ไม่ถูกทับหรือลบ)
- endpoint ใหม่: ดู `app/API.md` · ทดสอบด้วย `tests/run_sim_gui34.py`

### ฉบับ 3.3

- **arm อัตโนมัติเมื่อเปิดโปรแกรม.** จะ arm คืนที่โหลดไว้แล้วเท่านั้น ถ้าแถวในแผนเปิดใช้ วันที่เป็นวันนี้ (เขตเวลาไทย) เวลาเริ่มยังมาไม่ถึง และสถานะเป็น `loaded`
- **แจ้งเตือนเทเลแกรม.** ส่งข้อความสถานะได้อย่างเดียว (เริ่มไลฟ์, ข้อความแชร์, เปลี่ยนเป็น VDO, ปิดช่อง, จบไลฟ์, และแจ้งปัญหา) จากไฟล์ `telegram_token` และ `telegram_chat_id` ในโฟลเดอร์ข้อมูล ไฟล์เหล่านี้ถูกกันใน `.gitignore`
- **วิธีหารหัสเข้าใช้หน้าเว็บ.** รหัสสุ่มใหม่ต่อเครื่องต่อครั้งที่ติดตั้ง (ดูด้านล่าง) สคริปต์ติดตั้งบนแมค — และตัวโปรแกรมตอนเปิด ถ้ายังไม่มีไอคอน — จะสร้างไอคอน **RERUN Login Key** บนเดสก์ท็อปให้ หน้าเว็บจะบอกวิธีหารหัสตอนล็อกอินครั้งแรก และเมื่อรหัสที่บันทึกไว้ใช้ไม่ได้ (401) การเปิดจากเครื่องเดียวกันที่ 127.0.0.1 ยังเข้าอัตโนมัติ

## ติดตั้งบน macOS

รันจากโฟลเดอร์รากของรีโป สคริปต์จะคัดลอกแอปไปที่ `~/GrokOBS/app/code` เตรียมข้อมูล และโหลด launchd agent (ค่าเริ่มต้นเป็นเครื่องสำรอง และโหมดทดลองทั้งระบบ)

```bash
./install_mac.sh
```

คัดลอกและเตรียมข้อมูลอย่างเดียว ไม่ติดตั้ง launchd:

```bash
./install_mac.sh --no-launchd
```

ถอด launchd agent (ข้อมูลเก่ายังอยู่):

```bash
./install_mac.sh --uninstall
```

จากนั้นเปิด `http://127.0.0.1:8765/` ถ้าเปิดจากเครื่องเดียวกันจะเข้าได้เลย สคริปต์ติดตั้งจะสร้างไอคอน **RERUN Login Key** บนเดสก์ท็อปให้ด้วย ดูที่ [วิธีหารหัสเข้าใช้หน้าเว็บ](#วิธีหารหัสเข้าใช้หน้าเว็บ-สุ่มต่อเครื่องต่อครั้งที่ติดตั้ง)

## ติดตั้งบน Windows

รันใน PowerShell จากโฟลเดอร์รากของรีโป สคริปต์จะคัดลอกแอปไปที่ `%USERPROFILE%\GrokOBS\app\code` เตรียมข้อมูล และลงทะเบียน scheduled task ตอนล็อกอิน (ค่าเริ่มต้นเป็นเครื่องสำรอง และโหมดทดลองทั้งระบบ) ไม่ต้องใช้สิทธิ์ผู้ดูแล

```powershell
powershell -ExecutionPolicy Bypass -File install_windows.ps1
```

คัดลอกและเตรียมข้อมูลอย่างเดียว ไม่สร้าง scheduled task:

```powershell
powershell -ExecutionPolicy Bypass -File install_windows.ps1 -NoTask
```

ลบ task (ข้อมูลเก่ายังอยู่):

```powershell
powershell -ExecutionPolicy Bypass -File install_windows.ps1 -Uninstall
```

จากนั้นเปิด `http://127.0.0.1:8765/` ถ้าเปิดจากเครื่องนั้นจะเข้าได้เลย ถ้าเปิดจากเครื่องอื่นให้ใช้รหัสใน `%USERPROFILE%\GrokOBS\app\api_key` ดูที่ [วิธีหารหัสเข้าใช้หน้าเว็บ](#วิธีหารหัสเข้าใช้หน้าเว็บ-สุ่มต่อเครื่องต่อครั้งที่ติดตั้ง) บนเครื่องสตรีมนี้ OBS WebSocket มักใช้พอร์ต 4456 — ตั้งในหน้า GUI หัวข้อ ตั้งค่า

## วิธีหารหัสเข้าใช้หน้าเว็บ (สุ่มต่อเครื่องต่อครั้งที่ติดตั้ง)

รหัสเข้าใช้หน้าเว็บถูกสุ่มใหม่ **ต่อเครื่อง ต่อครั้งที่ติดตั้ง** ไม่ได้ฝังไว้ในรีโป และห้ามใส่ค่ารหัสจริงลงในเอกสารหรือใน repo รายละเอียดเต็มอยู่ใน [app/API.md](app/API.md)

- **ไฟล์อยู่ที่** `~/GrokOBS/app/api_key` (Windows: `%USERPROFILE%\GrokOBS\app\api_key`) สิทธิ์ 0600
- **สร้างเมื่อ** โปรแกรมเปิดครั้งแรก ถ้าไฟล์ยังไม่มีหรือว่าง (`secrets.token_urlsafe(24)`)
- **ไม่เปลี่ยน** เมื่ออัปเดตโค้ดหรือรีสตาร์ตเครื่อง ตราบใดที่ยังไม่ลบไฟล์นี้
- **วิธีดูรหัส:** ที่ Mac ที่รันโปรแกรม ให้ดับเบิลคลิกไอคอน **RERUN Login Key** บนเดสก์ท็อป (สคริปต์ `./install_mac.sh` หรือตัวโปรแกรมจะสร้างให้ถ้ายังไม่มี) หรือรัน `cat ~/GrokOBS/app/api_key` ใน Terminal
- **ใช้รหัสเดียวกันบนเครื่องอื่น:** คัดลอกไฟล์ `api_key` ไปวางที่ตำแหน่งเดียวกันบนเครื่องนั้น
- **รีเซ็ตรหัส:** ลบไฟล์แล้วสั่งโปรแกรมเปิดใหม่ เช่น `launchctl kickstart -k gui/$(id -u)/com.grokobs.rerun-app` — จะสุ่มรหัสใหม่ เครื่องอื่นต้องใส่รหัสใหม่
- เปิด `http://127.0.0.1:8765/` จากเครื่องเดียวกันไม่ต้องใส่รหัส (โปรแกรมใส่ให้เอง) ถ้าเปิดจากเครื่องอื่นในวง LAN ต้องใส่รหัส
