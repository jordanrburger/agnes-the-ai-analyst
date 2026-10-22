#!/usr/bin/env bash
set -euo pipefail
PROFILE="${M365_PROFILE:-$HOME/.chrome-profiles/pbi-personas-headless}"
PORT="${M365_CDP_PORT:-9334}"
mkdir -p "$PROFILE"
if curl -fs "127.0.0.1:$PORT/json/version" >/dev/null; then
  listeners=$(ss -ltnpH "sport = :$PORT")
  if grep -qv 'pid=' <<<"$listeners"; then
    echo "Port $PORT has a listener this user cannot inspect; set M365_CDP_PORT" >&2
    exit 1
  fi
  for pid in $(grep -o 'pid=[0-9]*' <<<"$listeners" | cut -d= -f2 | sort -u); do
    cmdline=" $(tr '\0' ' ' <"/proc/$pid/cmdline") "
    if [[ "$cmdline" != *" --user-data-dir=$PROFILE --"* && "$cmdline" != *" --user-data-dir=$PROFILE " ]]; then
      echo "Port $PORT is held by pid $pid, not the Chrome with profile $PROFILE; close it or set M365_CDP_PORT" >&2
      exit 1
    fi
  done
  echo "headless Chrome already on $PORT, profile $PROFILE"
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
