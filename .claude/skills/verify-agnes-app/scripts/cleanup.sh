#!/usr/bin/env bash
set -uo pipefail

PORT="${AGNES_VERIFY_PORT:-9100}"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"

if [[ -f "$RUN_DIR/bootstrap.pid" ]]; then
  PID="$(cat "$RUN_DIR/bootstrap.pid")"
  if ps -p "$PID" -o command= 2>/dev/null | grep -q "verify-agnes-app/scripts/bootstrap-admin.sh"; then
    pkill -TERM -P "$PID" 2>/dev/null || true
    kill "$PID" 2>/dev/null || true
  fi
  rm -f "$RUN_DIR/bootstrap.pid"
fi

if [[ -f "$RUN_DIR/uvicorn.pid" ]]; then
  PID="$(cat "$RUN_DIR/uvicorn.pid")"
  LISTENER="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
  if [[ "$LISTENER" == "$PID" ]] && ps -p "$PID" -o command= | grep -q "uvicorn app.main:app"; then
    kill "$PID"
    for _ in $(seq 1 20); do kill -0 "$PID" 2>/dev/null || break; sleep 0.5; done
    kill -0 "$PID" 2>/dev/null && echo "cleanup: uvicorn $PID still running after 10 s; stop it by hand" >&2
  fi
  rm -f "$RUN_DIR/uvicorn.pid"
fi

if [[ -f "$RUN_DIR/state/pg/PG_VERSION" ]]; then
  LC_ALL=C pg_ctl -D "$RUN_DIR/state/pg" -m fast stop >/dev/null 2>&1 || true
fi
rm -rf "$RUN_DIR/state" "$RUN_DIR/env" "$RUN_DIR/web-build.log"

echo "cleanup: instance and state removed; evidence kept in $RUN_DIR/evidence"
ls -R "$RUN_DIR/evidence" 2>/dev/null | head -40
