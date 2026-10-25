#!/usr/bin/env bash
set -euo pipefail

PORT="${AGNES_VERIFY_PORT:-9100}"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"
STATE="$RUN_DIR/state"
BASE="http://127.0.0.1:$PORT"
ADMIN_EMAIL="admin@verify.localhost"
TOKEN_FILE="$STATE/cli.token"
PASSWORD_FILE="$STATE/admin.password"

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
trap 'rm -rf "$WORK"' EXIT
[[ -s "$PASSWORD_FILE" ]] || python3 -c 'import secrets; print(secrets.token_urlsafe(24))' >"$PASSWORD_FILE"

ADMIN_EMAIL="$ADMIN_EMAIL" python3 -c 'import json,os,sys; print(json.dumps({"email": os.environ["ADMIN_EMAIL"], "name": "Verify Admin", "password": open(sys.argv[1]).read().strip()}))' "$PASSWORD_FILE" \
  | curl -s -o "$WORK/bootstrap.json" -w '%{http_code}' -X POST "$BASE/auth/bootstrap" -H 'Content-Type: application/json' -d @- >"$WORK/status"
if [[ "$(cat "$WORK/status")" != 200 ]]; then
  echo "bootstrap: POST /auth/bootstrap answered $(cat "$WORK/status"): $(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("detail"))' "$WORK/bootstrap.json" 2>/dev/null)" >&2
  echo "bootstrap: a run dir reused from an earlier launch already has an admin; run cleanup.sh and launch again" >&2
  exit 1
fi
python3 -c 'import json,sys; print("Authorization: Bearer " + json.load(open(sys.argv[1]))["access_token"])' "$WORK/bootstrap.json" >"$WORK/auth.header"

curl -sf -X POST "$BASE/auth/tokens" -H @"$WORK/auth.header" -H 'Content-Type: application/json' \
  -d '{"name":"verify-agnes-app"}' \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' >"$WORK/token"
mv "$WORK/token" "$TOKEN_FILE"
echo "bootstrap: $ADMIN_EMAIL is the first admin; PAT in $TOKEN_FILE, password in $PASSWORD_FILE"
