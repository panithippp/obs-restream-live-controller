#!/bin/bash
# Install / update the RERUN app on a Mac. Safe defaults: standby + global dry-run.
#   ./install_mac.sh            copy code to ~/GrokOBS/app/code, init data, (re)load launchd agent
#   ./install_mac.sh --no-launchd   copy + init only
#   ./install_mac.sh --uninstall    unload launchd agent (keeps all data)
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)/app"
APP="$HOME/GrokOBS/app"; CODE="$APP/code"
LABEL=com.grokobs.rerun-app; PL="$HOME/Library/LaunchAgents/$LABEL.plist"
PY=/usr/bin/python3
if [ "${1:-}" = "--uninstall" ]; then launchctl bootout gui/$(id -u)/$LABEL 2>/dev/null || true; echo unloaded; exit 0; fi
mkdir -p "$CODE"; chmod 700 "$APP"
[ -d "$CODE" ] && [ -n "$(ls -A "$CODE" 2>/dev/null)" ] && cp -R "$CODE" "$APP/code.bak-$(date +%Y%m%d%H%M%S)"
cp "$SRC"/*.py "$SRC"/gui.html "$SRC"/API.md "$CODE"/
mkdir -p "$CODE/stream_templates" && cp "$SRC"/stream_templates/*.json "$CODE/stream_templates/"
if [ -d "$SRC/tools" ]; then
  mkdir -p "$CODE/tools"
  cp "$SRC"/tools/* "$CODE/tools/"
  chmod +x "$CODE/tools/"*.sh 2>/dev/null || true
fi
$PY "$CODE/rerun_app.py" --data "$APP" init
if [ -x "$CODE/tools/make_login_key_icon.sh" ]; then
  "$CODE/tools/make_login_key_icon.sh" || true
fi
[ "${1:-}" = "--no-launchd" ] && exit 0
cat > "$PL" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
 <key>Label</key><string>$LABEL</string>
 <key>ProgramArguments</key><array><string>$PY</string><string>-u</string><string>$CODE/rerun_app.py</string><string>--data</string><string>$APP</string><string>run</string></array>
 <key>WorkingDirectory</key><string>$CODE</string>
 <key>RunAtLoad</key><true/>
 <key>KeepAlive</key><true/>
 <key>ThrottleInterval</key><integer>10</integer>
 <key>ProcessType</key><string>Interactive</string>
 <key>StandardOutPath</key><string>$APP/launchd.out</string>
 <key>StandardErrorPath</key><string>$APP/launchd.err</string>
 <key>EnvironmentVariables</key><dict><key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
</dict></plist>
PLIST
launchctl bootout gui/$(id -u)/$LABEL 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PL"
sleep 3; launchctl print gui/$(id -u)/$LABEL | grep -E "state|pid" | head -3
curl -s http://127.0.0.1:8765/health; echo
echo "GUI: http://127.0.0.1:8765/   (API key: $APP/api_key, 0600)"
