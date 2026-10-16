#!/usr/bin/env bash
set -uo pipefail

PORT="${AGNES_VERIFY_PORT:-9100}"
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
ME="$(curl -sf --max-time 5 "$BASE/api/me/profile")" || fail "$BASE/api/me/profile does not answer; LOCAL_DEV_MODE is off?"

HEALTH="$HEALTH" ME="$ME" VERSION="$VERSION" python3 - <<'PY' || exit 1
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
if email != "dev@localhost":
    problems.append(f"signed-in user is {email!r}, expected dev@localhost")
if problems:
    print("doctor: FAIL " + "; ".join(problems))
    sys.exit(1)
print(f"doctor: OK schema {h['current'][0]}, user {email}, version {v.get('version')}")
PY
