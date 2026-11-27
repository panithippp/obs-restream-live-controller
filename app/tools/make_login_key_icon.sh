#!/bin/bash
# Install or refresh ~/Desktop/RERUN Login Key.command
# The icon shows the web login key in Terminal and copies it to the clipboard.
# Safe to re-run. Never prints the key itself during install. macOS only.
set -euo pipefail
if [ "$(uname -s)" != "Darwin" ]; then
  exit 0
fi
DEST="$HOME/Desktop/RERUN Login Key.command"
mkdir -p "$HOME/Desktop"
cat > "$DEST" << 'EOF'
#!/bin/bash
# Show the RERUN web login key on this Mac's screen and copy it to the clipboard.
KEYF="$HOME/GrokOBS/app/api_key"
LAN_IP=$(ipconfig getifaddr en0 2>/dev/null || true)
[ -z "$LAN_IP" ] && LAN_IP=$(ipconfig getifaddr en1 2>/dev/null || true)
[ -z "$LAN_IP" ] && LAN_IP=$(ifconfig 2>/dev/null | awk '/inet / && $2 != "127.0.0.1" {print $2; exit}')
echo "=== รหัสเข้าใช้หน้าเว็บ RERUN ==="
if [ -f "$KEYF" ]; then
  cat "$KEYF"; echo
  tr -d '\n' < "$KEYF" | pbcopy
  echo
  echo "คัดลอกไว้ในคลิปบอร์ดแล้ว นำไปวางในช่อง API key ของหน้าเว็บได้เลย"
  if [ -n "$LAN_IP" ]; then
    echo "หน้าเว็บ: http://127.0.0.1:8765/  หรือจากเครื่องอื่น http://${LAN_IP}:8765/"
  else
    echo "หน้าเว็บ: http://127.0.0.1:8765/"
  fi
else
  echo "ไม่พบไฟล์รหัส: $KEYF"
  echo "ถ้าเพิ่งติดตั้ง ให้รอให้โปรแกรมเปิดครั้งแรก แล้วลองอีกครั้ง"
fi
echo
read -n 1 -s -r -p "กดปุ่มใดก็ได้เพื่อปิด..."
echo
EOF
chmod +x "$DEST"
xattr -d com.apple.quarantine "$DEST" 2>/dev/null || true
echo "Created: $DEST"
