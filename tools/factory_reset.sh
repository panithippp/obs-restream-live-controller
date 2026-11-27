#!/bin/sh
# Factory reset (CLI). Stop the app first. Asks you to type FACTORY RESET; a full backup is written next to the data dir first.
# Options: --dry-run (only list)  --data DIR  --keep-restream-creds
exec python3 "$(dirname "$0")/../app/factoryreset.py" "$@"
