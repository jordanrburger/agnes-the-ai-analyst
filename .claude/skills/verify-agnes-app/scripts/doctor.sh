#!/usr/bin/env bash
set -uo pipefail

PORT="$("$(dirname "$0")/port.sh")"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"
BASE="http://127.0.0.1:$PORT"
fail() { echo "doctor: FAIL $*"; exit 1; }

[[ -f "$RUN_DIR/uvicorn.pid" ]] || fail "no $RUN_DIR/uvicorn.pid; this run did not launch an instance on port $PORT"
PID="$(cat "$RUN_DIR/uvicorn.pid")"
kill -0 "$PID" 2>/dev/null || fail "launched process $PID is gone; read $RUN_DIR/state/*.log or the launch output"
LISTENER="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
[[ "$LISTENER" == "$PID" ]] || fail "port $PORT is owned by pid ${LISTENER:-none}, not by launched pid $PID"

HEALTH="$(curl -sf --max-time 5 "$BASE/api/health")" || fail "$BASE/api/health does not answer"
VERSION="$(curl -sf --max-time 5 "$BASE/api/version")" || fail "$BASE/api/version does not answer"
AUTH="$(sed -n 's/^AGNES_VERIFY_AUTH=//p' "$RUN_DIR/env" 2>/dev/null)"
AUTH="${AUTH:-dev}"
if [[ "$AUTH" == real ]]; then
  ANON="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE/api/me/profile")"
  [[ "$ANON" == 401 ]] || fail "$BASE/api/me/profile without a token answered $ANON, expected 401 in real-auth mode"
  [[ -s "$RUN_DIR/state/cli.token" ]] || fail "admin bootstrap has not finished; read $RUN_DIR/state/bootstrap.log"
  ME="$(python3 -c 'import sys; print("Authorization: Bearer " + open(sys.argv[1]).read().strip())' "$RUN_DIR/state/cli.token" \
    | curl -sf --max-time 5 -H @- "$BASE/api/me/profile")" || fail "$BASE/api/me/profile refuses the admin PAT in state/cli.token; delete that file and run bootstrap-admin.sh to mint a new one"
  EXPECTED="admin@verify.localhost"
else
  ME="$(curl -sf --max-time 5 "$BASE/api/me/profile")" || fail "$BASE/api/me/profile does not answer; LOCAL_DEV_MODE is off?"
  EXPECTED="dev@localhost"
fi

HEALTH="$HEALTH" ME="$ME" VERSION="$VERSION" EXPECTED="$EXPECTED" AUTH="$AUTH" python3 - <<'PY' || exit 1
import json, os, sys
h = json.loads(os.environ["HEALTH"])
me = json.loads(os.environ["ME"])
v = json.loads(os.environ["VERSION"])
problems = []
if h.get("status") != "ok":
    problems.append(f"health status {h.get('status')!r}")
if h.get("db_schema") != "ok" or h.get("current") != h.get("expected"):
    problems.append(f"Postgres schema {h.get('current')} is not at head {h.get('expected')}")
email = (me.get("account") or {}).get("email")
if email != os.environ["EXPECTED"]:
    problems.append(f"signed-in user is {email!r}, expected {os.environ['EXPECTED']}")
if problems:
    print("doctor: FAIL " + "; ".join(problems))
    sys.exit(1)
print(f"doctor: OK schema {h['current'][0]}, user {email}, auth {os.environ['AUTH']}, version {v.get('version')}")
PY
