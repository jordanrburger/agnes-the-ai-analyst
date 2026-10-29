#!/usr/bin/env bash
set -euo pipefail

PORT="$("$(dirname "$0")/port.sh")"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"
STATE="$RUN_DIR/state"
BASE="http://127.0.0.1:$PORT"
ADMIN_EMAIL="admin@verify.localhost"

usage() { echo "usage: persona.sh <email> [<label> [<token request JSON, e.g. '{\"surface\":\"stack\"}'>]]" >&2; exit 2; }
[[ $# -ge 1 && $# -le 3 ]] || usage
EMAIL="$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
[[ "$EMAIL" =~ ^[a-z0-9._+-]+@[a-z0-9.-]+$ && "$EMAIL" != .* ]] || { echo "persona: '$1' is not a plain email address" >&2; exit 2; }
LABEL="${2:-general}"
EXTRA="${3:-}"
[[ -n "$EXTRA" ]] || EXTRA='{}'
[[ "$LABEL" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "persona: label must match [A-Za-z0-9_-]+" >&2; exit 2; }

"$(dirname "$0")/doctor.sh" >/dev/null || { "$(dirname "$0")/doctor.sh" >&2; exit 1; }
grep -qx 'AGNES_VERIFY_AUTH=real' "$RUN_DIR/env" \
  || { echo "persona: this run uses LOCAL_DEV_MODE, where every request is dev@localhost; launch with AGNES_VERIFY_AUTH=real" >&2; exit 1; }

umask 077
DIR="$STATE/personas/$EMAIL"
mkdir -p "$DIR"
WORK="$(mktemp -d "$STATE/persona.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT
python3 -c 'import sys; print("Authorization: Bearer " + open(sys.argv[1]).read().strip())' "$STATE/cli.token" >"$WORK/admin.header"
call() {
  local method="$1" path="$2" header="$3" out="$4" auth=()
  [[ -z "$header" ]] || auth=(-H @"$header")
  curl -s --max-time 30 -o "$out" -w '%{http_code}' -X "$method" "$BASE$path" ${auth[@]+"${auth[@]}"} -H 'Content-Type: application/json' -d @-
}
detail() { python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("detail"))' "$1" 2>/dev/null; }

if [[ "$EMAIL" == "$ADMIN_EMAIL" ]]; then
  PASSWORD_FILE="$STATE/admin.password"
else
  PASSWORD_FILE="$DIR/password"
fi

SETUP_FILE="$DIR/setup.json"
if [[ ! -s "$PASSWORD_FILE" ]]; then
  if [[ ! -s "$SETUP_FILE" ]]; then
    STATUS="$(EMAIL="$EMAIL" python3 -c 'import json,os; e=os.environ["EMAIL"]; print(json.dumps({"email": e, "name": e.split("@")[0], "send_invite": True}))' \
      | call POST /api/users "$WORK/admin.header" "$WORK/user.json")"
    [[ "$STATUS" == 201 ]] || { echo "persona: POST /api/users answered $STATUS: $(detail "$WORK/user.json"); a user this helper did not finish has no invite left, so pick another email" >&2; exit 1; }
    python3 -c 'import json,secrets,sys; from urllib.parse import parse_qs,urlparse; q=parse_qs(urlparse(json.load(open(sys.argv[1]))["invite_url"]).query); print(json.dumps({"email": q["email"][0], "token": q["token"][0], "password": secrets.token_urlsafe(18)}))' \
      "$WORK/user.json" >"$WORK/setup.json"
    mv "$WORK/setup.json" "$SETUP_FILE"
  fi
  STATUS="$(call POST /auth/password/login "" "$WORK/session.json" <"$SETUP_FILE")"
  [[ "$STATUS" == 200 ]] || STATUS="$(call POST /auth/password/setup "" "$WORK/session.json" <"$SETUP_FILE")"
  [[ "$STATUS" == 200 ]] || { echo "persona: POST /auth/password/setup answered $STATUS: $(detail "$WORK/session.json"); a rerun retries the same invite, and if setup answers 400 (expired or used invite) pick another email" >&2; exit 1; }
  python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["password"])' "$SETUP_FILE" >"$WORK/password"
  mv "$WORK/password" "$PASSWORD_FILE"
  rm -f "$SETUP_FILE"
else
  STATUS="$(EMAIL="$EMAIL" python3 -c 'import json,os,sys; print(json.dumps({"email": os.environ["EMAIL"], "password": open(sys.argv[1]).read().strip()}))' "$PASSWORD_FILE" \
    | call POST /auth/password/login "" "$WORK/session.json")"
  [[ "$STATUS" == 200 ]] || { echo "persona: POST /auth/password/login answered $STATUS: $(detail "$WORK/session.json")" >&2; exit 1; }
fi
python3 -c 'import json,sys; print("Authorization: Bearer " + json.load(open(sys.argv[1]))["access_token"])' "$WORK/session.json" >"$WORK/session.header"

STATUS="$(LABEL="$LABEL" EXTRA="$EXTRA" python3 -c 'import json,os; body={"name": "persona " + os.environ["LABEL"]}; body.update(json.loads(os.environ["EXTRA"])); print(json.dumps(body))' \
  | call POST /auth/tokens "$WORK/session.header" "$WORK/pat.json")"
[[ "$STATUS" == 201 ]] || { echo "persona: POST /auth/tokens answered $STATUS: $(detail "$WORK/pat.json")" >&2; exit 1; }
python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["token"])' "$WORK/pat.json" >"$DIR/$LABEL.token"
echo "persona: $EMAIL PAT '$LABEL' in $DIR/$LABEL.token, password in $PASSWORD_FILE"
