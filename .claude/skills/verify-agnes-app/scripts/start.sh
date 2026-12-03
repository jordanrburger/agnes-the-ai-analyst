#!/usr/bin/env bash
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPTS/../../../.." && pwd -P)"
RECORD="$("$SCRIPTS/port.sh" --record-file)"
LOG="${RECORD%.port}.launch.log"
LIMIT="$(( ${AGNES_VERIFY_START_TIMEOUT:-180} + 420 ))"
fail() { echo "start: FAILED $*" >&2; exit 1; }

run_dir() { "$SCRIPTS/port.sh" --run-dir 2>/dev/null; }
port_of() { "$SCRIPTS/port.sh" 2>/dev/null; }
named() {
  local port dir
  port="$(port_of)" && dir="$(run_dir)" || return 1
  AGNES_VERIFY_PORT="$port" AGNES_VERIFY_RUN_DIR="$dir" "$@"
}
instance() { echo "AGNES_VERIFY_PORT=$(port_of) AGNES_VERIFY_RUN_DIR=$(printf %q "$(run_dir)")"; }
ours() {
  local dir
  dir="$(run_dir)" || return 1
  [[ "$("$SCRIPTS/owner.sh" "$dir")" == "$ROOT" ]]
}
launched_by() {
  local dir
  dir="$(run_dir)" || return 1
  [[ "$(cat "$dir/launch.pid" 2>/dev/null)" == "$1" ]]
}
launch_in_progress() {
  local dir pid
  ours || return 1
  dir="$(run_dir)" || return 1
  pid="$(cat "$dir/launch.pid" 2>/dev/null || true)"
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null && ps -p "$pid" -o command= 2>/dev/null | grep -q 'launch\.sh' && echo "$pid"
}
ready() {
  local dir
  dir="$(run_dir)" || return 1
  ours && [[ -f "$dir/ready" ]] && named "$SCRIPTS/doctor.sh" >/dev/null 2>&1
}
seed_wanted() {
  case "${AGNES_VERIFY_SEED:-}" in
    1) return 0 ;;
    0) return 1 ;;
  esac
  (cd "$ROOT" && python3 scripts/dev/prototype_mode.py active) >/dev/null 2>&1
}
seed_if_missing() {
  local dir
  dir="$(run_dir)"
  if seed_wanted && [[ ! -f "$dir/seeded" ]]; then
    echo "start: this instance has no demo world yet; seeding it"
    named "$SCRIPTS/seed-demo.sh" >"$dir/seed.log" 2>&1 </dev/null || fail "demo world seed failed; read $dir/seed.log"
    : >"$dir/seeded"
  fi
}

if ready; then
  seed_if_missing
  echo "start: already running on http://127.0.0.1:$(port_of); this instance is $(instance); stop it with $(instance) $SCRIPTS/cleanup.sh"
  exit 0
fi

if PID="$(launch_in_progress)"; then
  echo "start: a launch of this checkout is already in progress (pid $PID); waiting for it"
else
  LOG_DIR="$(dirname "$LOG")"
  mkdir -p "$LOG_DIR"
  [[ -d "$LOG_DIR" && ! -L "$LOG_DIR" && -O "$LOG_DIR" ]] || fail "$LOG_DIR is not a directory of this user"
  [[ ! -L "$LOG" && ( ! -e "$LOG" || -O "$LOG" ) ]] || fail "$LOG is a link or belongs to someone else; remove it"
  : >"$LOG"
  if ours && STALE="$(run_dir)"; then rm -f "$STALE/ready" "$STALE/seeded"; fi
  python3 -c 'import os, sys; os.setsid(); os.execvp(sys.argv[1], sys.argv[1:])' "$SCRIPTS/launch.sh" "$@" >"$LOG" 2>&1 </dev/null &
  PID=$!
fi

for ((waited = 0; waited < LIMIT; waited += 2)); do
  if launched_by "$PID" && ours && [[ -f "$(run_dir)/ready" ]]; then break; fi
  if grep -q -E '^launch: (FAILED|STOPPED)' "$LOG" 2>/dev/null; then break; fi
  if ! kill -0 "$PID" 2>/dev/null; then break; fi
  sleep 2
done
grep -E '^launch: ' "$LOG" 2>/dev/null || true
if launched_by "$PID" && ready; then
  seed_if_missing
  echo "start: running on http://127.0.0.1:$(port_of); it keeps running after this command returns; log $LOG; this instance is $(instance); stop it with $(instance) $SCRIPTS/cleanup.sh"
  exit 0
fi
if kill -0 "$PID" 2>/dev/null; then
  fail "the instance did not come up within ${LIMIT} s (launch $PID is still running); read $LOG"
fi
echo "start: FAILED the launch exited without a running instance; the end of $LOG:" >&2
tail -n 15 "$LOG" >&2 2>/dev/null || true
exit 1
