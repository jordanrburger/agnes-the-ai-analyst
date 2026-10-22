#!/usr/bin/env bash
set -euo pipefail
PROFILE="${M365_PROFILE:-$HOME/.chrome-profiles/pbi-personas-headless}"
PORT="${M365_CDP_PORT:-9334}"
mkdir -p "$PROFILE"
if curl -fs "127.0.0.1:$PORT/json/version" >/dev/null; then
  echo "Something already listens on $PORT; cdp.py checks it is this profile" >&2
  exit 0
fi
nohup google-chrome --headless=new --user-data-dir="$PROFILE" --remote-debugging-port="$PORT" \
  --no-first-run --no-default-browser-check --window-size=1600,900 about:blank >/dev/null 2>&1 &
disown
for _ in $(seq 1 30); do
  curl -fs "127.0.0.1:$PORT/json/version" >/dev/null && { echo "headless Chrome on $PORT, profile $PROFILE"; exit 0; }
  sleep 0.5
done
echo "Chrome did not start" >&2
exit 1
