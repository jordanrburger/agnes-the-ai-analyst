#!/usr/bin/env bash
# Start / stop the dev-mode Agnes server the frontend gates run against.
#
#   web/gates/serve.sh start   # LOCAL_DEV_MODE=1 uvicorn on :8000, waits for /api/health
#   web/gates/serve.sh stop
#   web/gates/serve.sh url     # prints the base URL the gates should use
#
# LOCAL_DEV_MODE seeds the dev user as an admin at startup, so every admin page
# renders without minting a cookie. A fresh DATA_DIR per start — its own per
# port — keeps the two sides of a comparison in the same (empty) state. Resolves uvicorn from the
# ACTIVATED virtualenv first ($VIRTUAL_ENV), then $ROOT/.venv, then PATH: a git
# worktree can carry a .venv of its own that is not the one you activated, and
# CI installs into the system interpreter with no .venv at all.
#
# Every off-by-default PAGE switch is turned on: with a switch off the router
# answers its pages with a 302 to `/`, Playwright follows it, and the gate
# would audit the home page under the gated route's name. `assertLanded`
# (lib/render.ts) fails on any such redirect, so a new switch shows up here as
# a red gate naming the route — add the variable below, or `skip` the page
# with a reason.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$ROOT/web/gates/output"
PORT="${AGNES_GATES_PORT:-8000}"
# A port is a number. It is interpolated into uvicorn's --port and into every per-port path
# below, including the directory `start` deletes, so the one place to establish that it is a
# number is before anything is built out of it — a value that is not one is a mistake to
# refuse, never a path fragment to pass on to `rm -rf`.
case "$PORT" in
  ''|*[!0-9]*) echo "AGNES_GATES_PORT must be a port number, got '$PORT'" >&2; exit 2 ;;
esac
if [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
  echo "AGNES_GATES_PORT must be between 1 and 65535, got '$PORT'" >&2; exit 2
fi
# Per port, not per checkout: two sessions share this output directory, and with one
# pidfile between them the second `start` reads the first session's live pid, says
# "already running", and leaves its own port with nothing listening on it.
PIDFILE="$OUT/uvicorn-$PORT.pid"
STUB_PORT="${AGNES_GATES_STUB_PORT:-$((PORT + 3000))}"
STUB_PIDFILE="$OUT/kai-stub-$PORT.pid"
STUB_LOG="$OUT/kai-stub-$PORT.log"
LOG="$OUT/uvicorn-$PORT.log"
# Per port for the same reason, and a sharper one: `start` DELETES this directory to
# put both sides of a comparison in the same empty state. Shared between ports, that
# delete lands on the database of a server that is still running.
DATA="${AGNES_GATES_DATA_DIR:-$OUT/data-$PORT}"
# Made absolute here, once, because this single value is read from two different working
# directories: `reset_data` runs in the caller's, while the uvicorn subshell below `cd`s to
# $ROOT before handing it on as DATA_DIR. A relative override would therefore name two
# directories — the one this script wipes and stamps, and the one the server actually writes
# — so `start` would report a fresh state while leaving the server's real one to accumulate
# across runs, which is the same "both sides of a comparison start empty" promise the per-port
# path exists to keep. Relative to the caller's directory, the way a path typed at a shell is.
case "$DATA" in
  /*) ;;
  *) DATA="$PWD/$DATA" ;;
esac
# Stamped into every data directory this script creates, and required before it deletes one
# it did not create itself: AGNES_GATES_DATA_DIR exists to move the server's state somewhere
# else, and a value naming a directory that is somebody's real state — a home directory, a
# live DATA_DIR, a mistyped path — must stop the run, not be recursed into. It holds the port
# that stamped it, because the marker's presence alone only rules out a directory this script
# never made: two ports pointed at the SAME explicit AGNES_GATES_DATA_DIR both find their own
# marker, and the second `start` deletes the first server's live state underneath it.
DATA_MARKER=".agnes-gate-data"
LOCKFILE="$OUT/start-$PORT.lock"
# Beside the data directory rather than under $OUT, because it has to be the SAME lock for
# every port pointed at that directory. The marker above says which port owns the data, but a
# start that has stamped it and not yet launched uvicorn owns it invisibly: no pidfile, no
# process to find, nothing `other_port_running` can see. A second port reads "owned by a server
# that is not running" and deletes the state the first one is still building. This lock is what
# spans that window.
DATA_LOCKFILE="$DATA.lock"
HELD_LOCK=""
HELD_DATA_LOCK=""
READY_TIMEOUT="${AGNES_GATES_READY_TIMEOUT:-90}"
STOP_TIMEOUT="${AGNES_GATES_STOP_TIMEOUT:-15}"
# How long to wait for a process to disappear after SIGKILL. Short, because a process that has
# not gone by now is stuck in the kernel and waiting longer will not free the port either.
KILL_TIMEOUT="${AGNES_GATES_KILL_TIMEOUT:-5}"

PG_URL="${AGNES_GATES_PG_URL:-}"

if [ -n "${VIRTUAL_ENV:-}" ] && [ -x "$VIRTUAL_ENV/bin/uvicorn" ]; then
  UVICORN="$VIRTUAL_ENV/bin/uvicorn"
elif [ -x "$ROOT/.venv/bin/uvicorn" ]; then
  UVICORN="$ROOT/.venv/bin/uvicorn"
else
  UVICORN="uvicorn"
fi
PYTHON="python3"
if [ -x "$(dirname "$UVICORN")/python" ]; then PYTHON="$(dirname "$UVICORN")/python"; fi

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }
# Is pid $1 the uvicorn THIS script started on THIS port? A pidfile outlives the process it
# names and the OS reuses pid numbers, so `kill -0` proves a pid is alive, never that it is
# ours. Without this, a pidfile left behind by a server that died would make `stop` — including
# the workflow's unconditional cleanup — send SIGTERM to whatever process inherited the number.
is_ours() { ps -ww -o command= -p "$1" 2>/dev/null | grep -qE -- "app\.main:app.*--port $PORT([^0-9]|\$)"; }
port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }
# Is the server this script started on port $1 still alive? The same two questions `running`
# and `is_ours` ask about our own port, since a pidfile outlives its process and the OS reuses
# pid numbers — asked here so `reset_data` can tell a stale marker from a live server's.
other_port_running() {
  local pidfile="$OUT/uvicorn-$1.pid" pid
  [ -f "$pidfile" ] || return 1
  pid="$(cat "$pidfile" 2>/dev/null)" || return 1
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || return 1
  ps -ww -o command= -p "$pid" 2>/dev/null | grep -qE -- "app\.main:app.*--port $1([^0-9]|\$)"
}
# Bounded on purpose. A listener that accepts the connection and never answers holds curl
# open with no deadline of its own, and every timeout below counts iterations rather than
# seconds — so one stalled probe would hang `start` past the readiness deadline it is
# supposed to enforce, instead of killing the server and printing its log.
healthy() { curl -fsS --connect-timeout 2 --max-time 5 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; }
# Which pid is LISTENING on $PORT. `lsof` is the only portable way to ask; where it is not
# installed we return "cannot tell" (exit 1) rather than guess, so the checks below keep
# their previous behavior instead of refusing every reuse.
port_owner() { command -v lsof >/dev/null 2>&1 || return 1; lsof -t -i "TCP:$PORT" -sTCP:LISTEN 2>/dev/null | head -1; }
# True only when we can SEE the port is held by a process other than $1. A health answer is
# a fact about whoever holds the port, not about our pid: the two can be different processes,
# and then every green gate is a measurement of someone else's server.
port_stolen() { local owner; owner="$(port_owner)" || return 1; [ -n "$owner" ] && [ "$owner" != "$1" ]; }
# Take pid $1 down and return only once it is GONE — the promise both callers owe, because
# both are followed by something that probes the port. `kill` returns when the signal is
# delivered, not when uvicorn has released its listening socket, and `wait` is no help: the
# server is `nohup`ed inside a subshell, so it is not this shell's child and `wait` returns
# immediately whatever it is doing. So poll the pid, escalate to SIGKILL when SIGTERM is
# ignored, and report failure rather than claim a port we could not free.
kill_and_wait() {
  local pid="$1" waited=0
  kill "$pid" 2>/dev/null || true
  while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt "$STOP_TIMEOUT" ]; do
    sleep 1
    waited=$((waited + 1))
  done
  if kill -0 "$pid" 2>/dev/null; then
    # A server wedged past SIGTERM is not a reason to leave the port occupied: the point of
    # `stop` is that the port is free afterwards.
    echo "pid $pid ignored SIGTERM for ${STOP_TIMEOUT}s; killing it." >&2
    kill -9 "$pid" 2>/dev/null || true
    # SIGKILL cannot be ignored, but it is not instantaneous either, and this path owes the
    # same promise as the one above: when `stop` says stopped, the port is free. Reporting
    # success the moment the signal was delivered put the chained `start` back in the window
    # this wait exists to close -- it would probe the port, find the dying server still
    # holding its socket, and refuse. A process that outlives SIGKILL is stuck in the kernel
    # and nothing here can free the port, so say that instead of claiming it is free.
    waited=0
    while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt "$KILL_TIMEOUT" ]; do
      sleep 1
      waited=$((waited + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
      echo "pid $pid survived SIGKILL for ${KILL_TIMEOUT}s; port $PORT may still be held." >&2
      return 1
    fi
  fi
  return 0
}

# Take pid $1 down and forget it — but only in that order, and only if the first part worked.
# The pidfile is the sole record of WHICH pid holds the port, and `serve.sh stop` is the only
# command that can act on it. Dropping it for a process that is still there turns a recoverable
# failure into an occupied port nothing has a handle on, so a failed takedown keeps the file and
# says so through its exit status. Both callers go through here because both owe that promise.
stop_pid_and_clear() {
  kill_and_wait "$1" || return 1
  rm -f "$PIDFILE"
}

# Do not leave a server we started behind: a live pid that never answers health is exactly
# the state the `running` guard above exists for, and the next `start` would inherit it.
give_up() {
  echo "$1" >&2
  stop_pid_and_clear "$2" || true
  if [ -f "$STUB_PIDFILE" ]; then
    kill "$(cat "$STUB_PIDFILE")" 2>/dev/null || true
    rm -f "$STUB_PIDFILE"
  fi
  tail -40 "$LOG" >&2 || true
  exit 1
}

# The locks themselves are the kernel's to drop, and it drops them when this process ends,
# however it ends. All that is left here is to blank the line naming the holder, so a start
# refused a moment from now cannot read a pid that has already gone. The files stay where they
# are: unlinking a lock file while holding it hands the next contender a lock on an inode
# nobody else will ever open.
release_start_lock() {
  [ -n "$HELD_LOCK" ] && : >"$LOCKFILE"
  [ -n "$HELD_DATA_LOCK" ] && : >"$DATA_LOCKFILE"
  return 0
}

# How long to wait for a lock that is held to say WHO holds it. Taking a lock is two steps —
# the lock itself, then the pid write — and a contender refused in between finds a file with
# nothing in it. Who to wait for is the whole of what a refusal has to offer, so it is worth a
# few seconds rather than reporting "someone, somewhere". Nothing is DECIDED by this wait: the
# refusal came from the kernel, which cannot be caught between the two steps.
LOCK_PID_GRACE="${AGNES_GATES_LOCK_GRACE:-5}"

# The pid holding lock $1, or nothing. A pid is a number: anything else in that file is a
# half-written or foreign one, and says as little about who holds the lock as an empty file.
lock_holder() {
  local holder
  holder="$(cat "$1" 2>/dev/null || true)"
  case "$holder" in ''|*[!0-9]*) return 1 ;; esac
  printf '%s\n' "$holder"
}

# The pid holding $1 once its holder has had the grace period to write it. Taking the lock and
# naming yourself in it are two steps, so a lock caught between them looks ownerless.
settled_holder() {
  local waited=0 holder=""
  while :; do
    holder="$(lock_holder "$1" || true)"
    [ -n "$holder" ] && break
    [ "$waited" -ge "$LOCK_PID_GRACE" ] && break
    sleep 1
    waited=$((waited + 1))
  done
  printf '%s\n' "$holder"
}

# The exclusive lock on file descriptor $1, or a non-zero exit if somebody else holds it. The
# descriptor is inherited rather than opened here, and that is the point: an `flock` belongs to
# the open file DESCRIPTION, so a lock taken through an inherited copy of one outlives the
# child that took it and is released only when the last descriptor onto that description is
# closed — which is this script exiting. `flock(1)` would say it in a word, but it ships with
# util-linux and there is none on macOS; python3 is already what this repository is written in.
flock_fd() {
  python3 -c 'import fcntl, sys

try:
    fcntl.flock(int(sys.argv[1]), fcntl.LOCK_EX | fcntl.LOCK_NB)
except OSError:
    sys.exit(1)
' "$1"
}

# Reserve $1 for the length of this `start`, or explain and exit. The reservation is an `flock`
# on that file, taken through descriptor $2 and held by the kernel until this process ends —
# finished, killed, or crashed. $3 names what is already in flight and $4 says what to do
# instead.
#
# Why the kernel rather than a lock directory: a lock that outlives its holder has to be
# recognised as abandoned and cleared, and "delete this if it is still the stale one I just
# read" is not an operation a filesystem offers. The directory protocol this replaces built one
# out of a second lock — an exclusive claim on the right to bury one particular corpse — and it
# was wrong in the same way as the thing it was guarding: two starts that both found the CLAIM
# abandoned could each delete what the other had just created, and both would then go on to
# bury the lock, take the path, and wipe the data directory the other was filling. A kernel
# lock cannot be observed between its halves and leaves nothing behind to reclaim, so none of
# that has to be gotten right.
take_lock() {
  local file="$1" fd="$2" busy="$3" advice="$4" holder=""
  command -v python3 >/dev/null 2>&1 || {
    echo "python3 is required to lock the gate server's port and data directory" >&2
    exit 1
  }
  mkdir -p "$(dirname "$file")"
  if [ -d "$file" ]; then
    echo "$file is a directory — the lock an older version of this script took." >&2
    echo "Nothing reads it any more. Remove it and start again:  rm -rf $file" >&2
    exit 1
  fi
  # Opened for append, never truncated: `>` empties the file at the moment of opening, before
  # the lock is so much as attempted, and what is in that file is the name of the holder every
  # refusal owes its caller.
  eval "exec $fd>>\"\$file\""
  if ! flock_fd "$fd"; then
    holder="$(settled_holder "$file")"
    if [ -n "$holder" ]; then
      echo "$busy (pid $holder)." >&2
    else
      echo "$busy." >&2
    fi
    echo "$advice" >&2
    exit 1
  fi
  printf '%s\n' "$$" >"$file"
  return 0
}

# Reserve this port — and the directory it is about to empty — for the length of a `start`.
# `running` and `port_busy` below are checks, not reservations: nothing between them and the
# bind stops a SECOND `start` from passing the very same checks, and both would then reach the
# `rm -rf` below — each deleting the data directory the other is initializing, each reporting a
# green server on a database with half of itself missing.
acquire_start_lock() {
  trap release_start_lock EXIT
  take_lock "$LOCKFILE" 9 \
    "another \`serve.sh start\` is already starting port $PORT" \
    "Two starts on one port delete each other's data directory. Wait for it, or give
this session a port of its own:
  AGNES_GATES_PORT=8101 web/gates/serve.sh start"
  HELD_LOCK=1
  # The port lock reserves the port; this one reserves the DIRECTORY, which two ports can share
  # by way of AGNES_GATES_DATA_DIR. `reset_data` can tell a live server's directory from an
  # abandoned one, but not from one a start on another port is still filling. Held from before
  # the wipe until this script exits — which, on the path that matters, is after the server is
  # up and answering, and so visible to every check that looks for a running process.
  take_lock "$DATA_LOCKFILE" 8 \
    "another \`serve.sh start\` is already using $DATA" \
    "\`start\` empties its data directory before it launches, so this run would delete the
state that start is still building. Wait for it, or give this port a directory of its own:
  AGNES_GATES_DATA_DIR=\$(mktemp -d)/gates AGNES_GATES_PORT=$PORT web/gates/serve.sh start"
  HELD_DATA_LOCK=1
}

# Empty the data directory so both sides of a comparison start from the same state — but
# only ever this script's own. The default path is ours by construction; any other one has
# to carry the port-stamped marker, which is to say this script created it on an earlier run.
reset_data() {
  owner=""
  [ -e "$DATA/$DATA_MARKER" ] && owner="$(cat "$DATA/$DATA_MARKER" 2>/dev/null || true)"
  # The marker proves provenance only when it holds what this script writes into it: the port
  # of the run that created the directory. A file of that name holding anything else — a stale
  # marker from before the stamp existed, a coincidence, a truncated write — is not evidence
  # this script ever made the directory, and evidence is the only thing standing between
  # `rm -rf` and whatever the variable was pointed at by mistake. So an unreadable marker is
  # treated as no marker at all rather than adopted.
  case "$owner" in *[!0-9]*) owner="" ;; esac
  if [ "$DATA" != "$OUT/data-$PORT" ] && [ -e "$DATA" ] && [ -z "$owner" ]; then
    echo "AGNES_GATES_DATA_DIR points at $DATA, which this script did not create" >&2
    echo "(no $DATA_MARKER in it holding the port of the run that made it). \`start\` wipes its" >&2
    echo "data directory on every run, so it refuses to delete that one. Point it at a" >&2
    echo "directory of its own:" >&2
    echo "  AGNES_GATES_DATA_DIR=\$(mktemp -d)/gates AGNES_GATES_PORT=$PORT web/gates/serve.sh start" >&2
    exit 1
  fi
  if [ -n "$owner" ] && [ "$owner" != "$PORT" ] && other_port_running "$owner"; then
    echo "AGNES_GATES_DATA_DIR points at $DATA, which the server still running on port" >&2
    echo "$owner is using. \`start\` wipes its data directory, so this run would delete a" >&2
    echo "live server's state. Give this port its own directory, or stop that server:" >&2
    echo "  AGNES_GATES_PORT=$owner web/gates/serve.sh stop" >&2
    exit 1
  fi
  rm -rf "$DATA"
  mkdir -p "$DATA/state"
  cat >"$DATA/state/instance.yaml" <<'YAML'
features:
  plugins_destination_enabled: true
  issue_reports_enabled: true
  chat_user_memory: true
  personal_artifact_agent_enabled: true
  telemetry_health: true
  agent_workflows: true
  cant_answer_reports: true
  chat_channels_enabled: true
  agent_conversations_enabled: true
  metric_governance_enabled: true
wallet:
  enabled: true
corporate_memory_v2:
  enabled: true
session_analysis:
  findings:
    enabled: true
company_decisions:
  enabled: true
graph:
  enabled: true
artifacts:
  enabled: true
  host: artifacts.localhost
  object_store:
    backend: local
YAML
  echo "$PORT" >"$DATA/$DATA_MARKER"
}

GATES_DB="agnes_gates_$PORT"

PG_DATA="$OUT/pg-$PORT"

start_pgserver() {
  mkdir -p "$PG_DATA"
  "$PYTHON" - "$PG_DATA" <<'PY'
import sys

import pixeltable_pgserver as pgserver

print(pgserver.get_server(sys.argv[1], cleanup_mode=None).get_uri())
PY
}

stop_pgserver() {
  [ -f "$PG_DATA/postmaster.pid" ] || return 0
  "$PYTHON" - "$PG_DATA" <<'PY'
import sys

from pixeltable_pgserver.pgexec import pgexec

pgexec("pg_ctl", ("-w", "-D", sys.argv[1], "stop", "-m", "fast"))
PY
}

reset_database() {
  "$PYTHON" - "$PG_URL" "$GATES_DB" <<'PY'
import sys

import sqlalchemy as sa

url = sa.engine.make_url(sys.argv[1]).set(drivername="postgresql+psycopg")
name = sys.argv[2]
engine = sa.create_engine(url, isolation_level="AUTOCOMMIT")
with engine.connect() as conn:
    conn.execute(sa.text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    conn.execute(sa.text(f'CREATE DATABASE "{name}"'))
engine.dispose()
print(url.set(database=name).render_as_string(hide_password=False))
PY
}

case "${1:-}" in
  start)
    acquire_start_lock
    # `kill -0` proves a pid is alive, never that it is ours: pid numbers are reused and a
    # pidfile outlives the process it names. `stop` has always asked `is_ours` before acting on
    # one; `start` did not, so a server that crashed and had its number recycled by an unrelated
    # process left every later `start` refusing — on a port that was free, with nothing to take
    # down, and only an explicit `stop` able to clear the marker. Treat an unowned pid as what
    # it is, a stale file, and let the start below proceed.
    if running && ! is_ours "$(cat "$PIDFILE")"; then
      echo "pidfile names pid $(cat "$PIDFILE"), which is not this script's uvicorn on port" >&2
      echo "$PORT — the pidfile is stale; removing it and starting a server." >&2
      rm -f "$PIDFILE"
    fi
    if running; then
      # A live pid is not a usable server: a wedged one, or one whose startup timed out
      # before this guard existed, would be adopted here and the gates would run against
      # a server that never answered. Say so and stop rather than hand it to them.
      RUNNING_PID="$(cat "$PIDFILE")"
      # Health first, ownership second: a healthy answer only proves SOMETHING is serving
      # this port. If that something is not our pid, the gates would measure the other
      # session's server — its data, its switches, its session — and report green.
      if healthy; then
        if ! port_stolen "$RUNNING_PID"; then
          echo "gates server already running (pid $RUNNING_PID)"; exit 0
        fi
        echo "port $PORT answers /api/health, but it is held by pid $(port_owner), not by" >&2
        echo "our pid $RUNNING_PID. The gates would measure that server instead of this one." >&2
        echo "Clear the stale pidfile and give this session a port of its own:" >&2
        echo "  AGNES_GATES_PORT=$PORT web/gates/serve.sh stop" >&2
        echo "  AGNES_GATES_PORT=8101 web/gates/serve.sh start" >&2
        exit 1
      fi
      echo "pid $RUNNING_PID is alive on port $PORT but /api/health does not answer." >&2
      echo "Refusing to hand the gates an unhealthy server. Take it down first:" >&2
      echo "  AGNES_GATES_PORT=$PORT web/gates/serve.sh stop" >&2
      exit 1
    fi
    # Adopting a server that is already there is the one failure mode that stays silent:
    # uvicorn would exit on the bind, the health probe below would be answered by the
    # OTHER server, and the gates would screenshot and axe-audit ITS data, ITS switches
    # and ITS session while reporting green about a server this script never configured.
    if port_busy; then
      echo "port $PORT already has something listening on it — refusing to start." >&2
      echo "The gates would measure that server instead of this one. Give this session a" >&2
      echo "port of its own, and point the gates at it:" >&2
      echo "  AGNES_GATES_PORT=8101 web/gates/serve.sh start" >&2
      echo "  AGNES_GATES_BASE_URL=\$(AGNES_GATES_PORT=8101 web/gates/serve.sh url) pnpm --dir web gates" >&2
      exit 1
    fi
    reset_data
    if [ -z "$PG_URL" ]; then PG_URL="$(start_pgserver)"; fi
    DATABASE_URL="$(reset_database)"
    (
      cd "$ROOT"
      # The server is handed an environment this script ENUMERATES, not the one it inherited.
      # It runs with LOCAL_DEV_MODE=1 — no authentication, every request an admin — so anything
      # the caller exported for a real instance would reach it unguarded. Pinning the few
      # variables that were known to matter was the wrong shape for that: the app resolves
      # dozens of AGNES_* settings, its vault and OAuth encryption keys, a coordination backend
      # and a Redis URL straight from the environment, and the list grows with the app. `env -i`
      # inverts the default, so a variable nobody thought of here is absent rather than silently
      # in force, and one added to the app tomorrow needs no change here to stay out. Carried
      # over is only what a process needs to run at all; every setting below is set outright.
      # The signing key is generated per start rather
      # than taken from the caller — a disposable server on a disposable data directory has no
      # reason to share a real instance's secret.
      CARRY=(PATH="$PATH" HOME="$HOME")
      for inherited in TMPDIR LANG LC_ALL; do
        if [ -n "${!inherited:-}" ]; then CARRY+=("$inherited=${!inherited}"); fi
      done
      KAI_SECRET="$(openssl rand -hex 32)"
      nohup env -i "${CARRY[@]}" \
      KAI_HOST_JWT_SECRET="$KAI_SECRET" KAI_STUB_HOST=127.0.0.1 KAI_STUB_PORT="$STUB_PORT" \
      "$PYTHON" -m services.kai_engine_stub >"$STUB_LOG" 2>&1 9>&- 8>&- &
      echo $! >"$STUB_PIDFILE"
      nohup env -i "${CARRY[@]}" \
      LOCAL_DEV_MODE=1 TESTING=1 \
      AGNES_KNOWLEDGE_DIGESTS_ENABLED=1 AGNES_NEWS_ENABLED=1 AGNES_STUDIO_ENABLED=1 \
      AGNES_AGENT_PROFILES_ENABLED=1 AGNES_MCP_CONNECTOR_UI_ENABLED=1 \
      AGNES_CHAT_PROVIDER=kai-agent AGNES_CHAT_KAI_AGENT_URL="http://127.0.0.1:$STUB_PORT" KAI_HOST_JWT_SECRET="$KAI_SECRET" \
      AGNES_CHAT_ENABLED=1 AGNES_CONTRIBUTE_SKILL_ENABLED=1 AGNES_STORE_MODERATION_ENABLED=1 \
      AGNES_NAMED_BROWSE_DESTINATIONS=1 AGNES_DATA_APPS_ENABLED=1 \
      DATABASE_URL="$DATABASE_URL" JWT_SECRET_KEY="$(openssl rand -hex 32)" DATA_DIR="$DATA" SESSION_DATA_DIR="$DATA/user_sessions" \
      STATE_DIR="$DATA/state" CONFIG_DIR="$ROOT/config" \
      "$UVICORN" app.main:app --host 127.0.0.1 --port "$PORT" >"$LOG" 2>&1 9>&- 8>&- &
      echo $! >"$PIDFILE"
    )
    PID="$(cat "$PIDFILE")"
    for _ in $(seq 1 "$READY_TIMEOUT"); do
      # Liveness before health, in that order: a healthy answer proves only that SOME
      # server holds the port. If ours is gone, whatever answered is not the one the
      # gates were told to measure, and the honest report is the log it died with.
      if ! kill -0 "$PID" 2>/dev/null; then
        echo "gates server exited before it was healthy; tail of $LOG:" >&2
        tail -40 "$LOG" >&2 || true
        rm -f "$PIDFILE"
        exit 1
      fi
      if healthy; then
        # Same reason as the short-circuit above: our pid being alive and the port
        # answering are two facts about what may be two processes. A server that lost
        # the bind race keeps running and dying slowly while the other one answers.
        if port_stolen "$PID"; then
          give_up "port $PORT is answering, but it is held by pid $(port_owner), not by our pid $PID; killing ours. Tail of $LOG:" "$PID"
        fi
        echo "gates server ready on http://127.0.0.1:$PORT"; exit 0
      fi
      sleep 1
    done
    give_up "gates server did not become healthy in ${READY_TIMEOUT}s; killing pid $PID. Tail of $LOG:" "$PID" ;;
  stop)
    if [ -f "$STUB_PIDFILE" ]; then
      STUB_PID="$(cat "$STUB_PIDFILE" 2>/dev/null || true)"
      if [ -n "$STUB_PID" ] && ps -ww -o command= -p "$STUB_PID" 2>/dev/null | grep -q "services.kai_engine_stub"; then
        kill_and_wait "$STUB_PID" || true
      fi
      rm -f "$STUB_PIDFILE"
    fi
    if running; then
      STOP_PID="$(cat "$PIDFILE")"
      if is_ours "$STOP_PID"; then
        # `kill` returns the moment the signal is delivered, but uvicorn holds the listening
        # socket until it has finished shutting down. Printing "stopped" into that window made
        # the obvious next command fail: `start` probes the port, finds the server it was just
        # told to stop still listening, and refuses with "port 8100 already has something
        # listening on it" — accurate, unhelpful, and indistinguishable from someone else's
        # server. Wait for the process to go, so "stopped" describes what the next command finds.
        if ! stop_pid_and_clear "$STOP_PID"; then
          exit 1
        fi
        echo "stopped"
      else
        # Not a refusal to clean up — a stale pidfile IS the whole thing to clean up here, and
        # removing it is what lets the next `start` past the "already running" guard.
        echo "pid $STOP_PID is alive but is not this script's uvicorn on port $PORT — the pidfile" >&2
        echo "is stale; removing it without signalling that process." >&2
      fi
    fi
    rm -f "$PIDFILE"
    stop_pgserver ;;
  url)
    echo "http://127.0.0.1:$PORT" ;;
  *)
    echo "usage: $0 start|stop|url" >&2; exit 2 ;;
esac
