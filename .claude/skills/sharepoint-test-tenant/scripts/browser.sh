#!/usr/bin/env bash
# Launch a VISIBLE Chrome with its own profile and a CDP port, for all work in the
# test tenant. A fresh profile is the point: a browser that already holds a
# production Microsoft session can silently open the production admin center.
#
# Usage: ./browser.sh [url]
#   M365_PROFILE  profile dir (default ~/.chrome-profiles/m365-test-tenant)
#   M365_CDP_PORT CDP port    (default 9333)
set -euo pipefail
PROFILE="${M365_PROFILE:-$HOME/.chrome-profiles/m365-test-tenant}"
PORT="${M365_CDP_PORT:-9333}"
mkdir -p "$PROFILE"
if curl -fs "localhost:$PORT/json/version" >/dev/null; then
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
