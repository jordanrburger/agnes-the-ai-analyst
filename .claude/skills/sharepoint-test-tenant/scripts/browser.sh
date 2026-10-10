#!/usr/bin/env bash
set -euo pipefail
PROFILE="${M365_PROFILE:-$HOME/.chrome-profiles/m365-test-tenant}"
PORT="${M365_CDP_PORT:-9333}"
mkdir -p "$PROFILE"
if curl -fs "localhost:$PORT/json/version" >/dev/null; then
  owners=$(pgrep -ax chrome | grep -e "--remote-debugging-port=$PORT" || true)
  if [[ -z "$owners" ]] || grep -qv -e "--user-data-dir=$PROFILE" <<<"$owners"; then
    echo "Port $PORT is held by a Chrome without profile $PROFILE; close it or set M365_CDP_PORT" >&2
    exit 1
  fi
  echo "Chrome already listening on $PORT (profile $PROFILE)"
  exit 0
fi
nohup google-chrome --user-data-dir="$PROFILE" --remote-debugging-port="$PORT" --no-first-run \
  --no-default-browser-check --new-window "${1:-about:blank}" >/dev/null 2>&1 &
disown
for _ in $(seq 1 30); do
  if curl -fs "localhost:$PORT/json/version" >/dev/null; then
    echo "Chrome up on $PORT, profile $PROFILE"
    exit 0
  fi
  sleep 0.5
done
echo "Chrome did not start" >&2
exit 1
