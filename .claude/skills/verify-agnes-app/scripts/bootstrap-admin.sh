#!/usr/bin/env bash
set -euo pipefail

PORT="$("$(dirname "$0")/port.sh")"
RUN_DIR="$("$(dirname "$0")/port.sh" --run-dir)"
STATE="$RUN_DIR/state"
BASE="http://127.0.0.1:$PORT"
ADMIN_EMAIL="admin@verify.localhost"
TOKEN_FILE="$STATE/cli.token"
PASSWORD_FILE="$STATE/admin.password"
PID_FILE="$RUN_DIR/bootstrap.pid"
release_pid() { [[ "$(cat "$PID_FILE" 2>/dev/null)" != "$$" ]] || rm -f "$PID_FILE"; }
trap release_pid EXIT

if [[ -s "$TOKEN_FILE" ]]; then
  echo "bootstrap: $TOKEN_FILE already holds the admin PAT"
  exit 0
fi
for _ in $(seq 1 120); do
  curl -sf --max-time 2 "$BASE/api/health" >/dev/null && break
  sleep 1
done
curl -sf --max-time 2 "$BASE/api/health" >/dev/null || { echo "bootstrap: $BASE/api/health never answered" >&2; exit 1; }

umask 077
WORK="$(mktemp -d "$STATE/bootstrap.XXXXXX")"
trap 'rm -rf "$WORK"; release_pid' EXIT
[[ -s "$PASSWORD_FILE" ]] || python3 -c 'import secrets; print(secrets.token_urlsafe(24))' >"$PASSWORD_FILE"

ADMIN_EMAIL="$ADMIN_EMAIL" python3 -c 'import json,os,sys; print(json.dumps({"email": os.environ["ADMIN_EMAIL"], "name": "Verify Admin", "password": open(sys.argv[1]).read().strip()}))' "$PASSWORD_FILE" >"$WORK/request.json"
for ROUTE in /auth/password/login /auth/bootstrap; do
  curl -s --max-time 30 -o "$WORK/session.json" -w '%{http_code}' -X POST "$BASE$ROUTE" -H 'Content-Type: application/json' \
    -d @"$WORK/request.json" >"$WORK/status"
  [[ "$(cat "$WORK/status")" != 200 ]] || break
  [[ "$(cat "$WORK/status")" != 429 ]] || { echo "bootstrap: POST $ROUTE is rate limited (429); wait a minute and run bootstrap-admin.sh again" >&2; exit 1; }
done
if [[ "$(cat "$WORK/status")" != 200 ]]; then
  echo "bootstrap: POST $ROUTE answered $(cat "$WORK/status"): $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("detail"))' "$WORK/session.json" 2>/dev/null)" >&2
  echo "bootstrap: a run dir reused from an earlier launch already has an admin; run AGNES_VERIFY_PORT=$PORT AGNES_VERIFY_RUN_DIR=$(printf %q "$RUN_DIR") $(dirname "$0")/cleanup.sh and launch again" >&2
  exit 1
fi
python3 -c 'import json,sys; print("Authorization: Bearer " + json.load(open(sys.argv[1]))["access_token"])' "$WORK/session.json" >"$WORK/auth.header"

curl -sf --max-time 30 -X POST "$BASE/auth/tokens" -H @"$WORK/auth.header" -H 'Content-Type: application/json' \
  -d '{"name":"verify-agnes-app"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' >"$WORK/token"
mv "$WORK/token" "$TOKEN_FILE"
echo "bootstrap: $ADMIN_EMAIL signed in through $ROUTE; PAT in $TOKEN_FILE, password in $PASSWORD_FILE"
