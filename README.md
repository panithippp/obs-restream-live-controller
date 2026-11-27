# OBS + Restream Live Controller (RERUN)

A small, dependency-free (Python 3 standard library only) controller for a **nightly rerun livestream**: it prepares OBS (media, scroll text, cover), sets titles/descriptions on your Restream channels, starts the stream, opens the channels, collects the watch links and builds the share text, switches to the video, then closes the channels and stops the stream. It has a Thai web GUI, an HTTP API, a simulation mode (fake OBS/Restream) and a full test suite.

> **Public / factory-reset edition.** This repository contains **no personal data**: no tape database, plan, accounts, tokens, channel ids or screenshots of real data. The app starts empty. All ids in the code and tests are placeholders and all test data is invented.

* **Start here:** [GETTING_STARTED_TH.md](GETTING_STARTED_TH.md) (Thai, step by step with screenshots) · [GETTING_STARTED.md](GETTING_STARTED.md) (short English).
* Feature list per version: [docs/FEATURES.md](docs/FEATURES.md) · design notes: [docs/DESIGN.md](docs/DESIGN.md), [docs/FUNCTIONS.md](docs/FUNCTIONS.md) · HTTP API: [app/API.md](app/API.md).

## What you get

* Live night engine with a time-line (token check → OBS setup → Restream texts → preflight → start → channels on → links → VDO → end) driven by **action templates** (`app/stream_templates/*.json`, editable in the GUI).
* Multi-account Restream connection (your own Restream developer app), channel status panel, token refresh.
* Tape database editor, text patterns with variables and live preview, plan/schedule editor, folder picker, SSH storage with local cache.
* OBS on another computer: path mapping, OBS-side file check, copy to an OBS-side folder, announcements of every copy.
* **OBS direct mode (v3.9, optional, no Restream):** OBS streams straight to YouTube / Facebook / TikTok (built-in stream, Aitum Multistream, or obs-multi-rtmp sync-start). YouTube and Facebook titles/descriptions/covers/keys are prepared through their APIs; TikTok is semi-manual. All tokens/keys are write-only. See section 15 of the getting-started guides.
* Telegram status messages (optional), dry-run everywhere by default, OBS single-controller lock.
* **Factory reset** (GUI or `tools/factory_reset.sh`): wipes everything you added, keeps only the action templates, writes a full backup first.

## Install

```bash
./install_mac.sh                 # macOS (launchd), starts in standby + dry-run
powershell -ExecutionPolicy Bypass -File install_windows.ps1   # Windows (Task Scheduler)
```

Run by hand for development: `python3 app/rerun_app.py --data /tmp/rerun-data --sim run` then open `http://127.0.0.1:8765/`.

## Tests

```bash
bash tests/run_all.sh        # every suite, simulation only (needs `pip install asyncssh` for the SSH suite)
```

The tests never touch real OBS/Restream accounts; they use temporary data folders and invented sample tapes (`tests/fixtures/make_sample_stream_list.py`).

## Security notes

* The web login key (`<data>/api_key`) and all tokens are generated per install, kept mode 0600 and never part of this repository. Do not commit your data folder (see `.gitignore`).
* Sensitive actions (passwords, factory reset) work only from the same machine (loopback).

## License

MIT License. Copyright (c) 2026 panithippp. See [LICENSE](LICENSE).
