#!/usr/bin/env bash
set -uo pipefail

TMP_ROOT="${TMPDIR:-/tmp}"
if [[ "${AGNES_VERIFY_PORT:-}" == auto ]]; then
  TARGET="$("$(dirname "$0")/port.sh" --auto)" || { echo "cleanup: nothing removed; name the instance with AGNES_VERIFY_PORT=<port>" >&2; exit 1; }
  PORT="$(sed -n 1p <<<"$TARGET")"
  RUN_DIR="$(sed -n 2p <<<"$TARGET")"
  if [[ -n "${AGNES_VERIFY_RUN_DIR:-}" && "${AGNES_VERIFY_RUN_DIR%/}" != "${RUN_DIR%/}" ]]; then
    echo "cleanup: AGNES_VERIFY_RUN_DIR=$AGNES_VERIFY_RUN_DIR is not the run dir of the auto launch ($RUN_DIR); nothing removed" >&2
    exit 1
  fi
else
  PORT="$("$(dirname "$0")/port.sh")"
  RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
fi
RUN_DIR="${RUN_DIR%/}"
[[ -n "$RUN_DIR" ]] || { echo "cleanup: the run dir resolves to an empty path; nothing removed" >&2; exit 1; }
ROOT="$(cd "$(dirname "$0")/../../../.." && pwd -P)"
OWNER="$("$(dirname "$0")/owner.sh" "$RUN_DIR")"
if [[ -n "$OWNER" && "$OWNER" != "$ROOT" ]]; then
  echo "cleanup: $RUN_DIR belongs to the launch from $OWNER, not to this checkout; nothing removed" >&2
  exit 1
fi

if [[ -f "$RUN_DIR/bootstrap.pid" ]]; then
  PID="$(cat "$RUN_DIR/bootstrap.pid")"
  if ps -p "$PID" -o command= 2>/dev/null | grep -q "verify-agnes-app/scripts/bootstrap-admin.sh"; then
    pkill -TERM -P "$PID" 2>/dev/null || true
    kill "$PID" 2>/dev/null || true
  fi
  rm -f "$RUN_DIR/bootstrap.pid"
fi

descendants() {
  local child
  for child in $(pgrep -P "$1"); do
    echo "$child"
    descendants "$child"
  done
}

stop_recorded() {
  local file="$RUN_DIR/$1.pid" pattern="$2" pid
  [[ -f "$file" ]] || return 0
  pid="$(cat "$file")"
  if ps -p "$pid" -o command= 2>/dev/null | grep -q -- "$pattern"; then
    kill $(descendants "$pid") "$pid" 2>/dev/null || true
  fi
  rm -f "$file"
}
stop_recorded web-watch "vite build --watch"

if [[ -f "$RUN_DIR/uvicorn.pid" ]]; then
  PID="$(cat "$RUN_DIR/uvicorn.pid")"
  LISTENER="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
  if [[ "$LISTENER" == "$PID" ]] && ps -p "$PID" -o command= | grep -Eq "uvicorn (app\.main|sandbox_app):app"; then
    kill "$PID"
    for _ in $(seq 1 20); do kill -0 "$PID" 2>/dev/null || break; sleep 0.5; done
    kill -0 "$PID" 2>/dev/null && echo "cleanup: uvicorn $PID still running after 10 s; stop it by hand" >&2
  fi
  rm -f "$RUN_DIR/uvicorn.pid"
fi

if [[ -d "$RUN_DIR" ]]; then
  source "$(dirname "$0")/run-lock.sh"
  LOCKED=0
  lock_run_dir || LOCKED=$?
  if [[ "$LOCKED" == 75 ]]; then
    echo "cleanup: a launch still holds $RUN_DIR (pid $(cat "$RUN_DIR/launch.pid" 2>/dev/null || echo unknown)); stop it first; nothing removed" >&2
    exit 1
  fi
  [[ "$LOCKED" == 0 ]] || { echo "cleanup: could not lock $RUN_DIR/launch.lock (exit $LOCKED); python3 with fcntl is needed; nothing removed" >&2; exit 1; }
fi
if [[ -f "$RUN_DIR/state/pg/PG_VERSION" ]]; then
  source "$(dirname "$0")/pg-env.sh"
  LC_ALL=C ${AS_PG[@]+"${AS_PG[@]}"} pg_ctl -D "$RUN_DIR/state/pg" -m fast stop >/dev/null 2>&1 || true
fi
AUTO_RECORD="$("$(dirname "$0")/port.sh" --auto-record-file)"
if [[ -f "$AUTO_RECORD" && "$(sed -n 2p "$AUTO_RECORD")" == "$RUN_DIR" ]]; then rm -f "$AUTO_RECORD"; fi
rm -rf "$RUN_DIR/state" "$RUN_DIR/env" "$RUN_DIR/launch.pid" "$RUN_DIR/owner" "$RUN_DIR/launch-mode" "$RUN_DIR/web-build.log" "$RUN_DIR/web-watch.log" \
  "$RUN_DIR/app.log" "$RUN_DIR/offline.log" "$RUN_DIR/offline.armed" "$RUN_DIR/uv-sync.log" "$RUN_DIR/seed.log" "$RUN_DIR/ready" "$RUN_DIR/seeded" \
  "$RUN_DIR/scenario.json"

echo "cleanup: instance and state removed; evidence kept in $RUN_DIR/evidence"
ls -R "$RUN_DIR/evidence" 2>/dev/null | head -40
