#!/usr/bin/env bash
set -eEuo pipefail

ROOT="$(cd "$(dirname "$0")/../../../.." && pwd -P)"
SCRIPTS="$ROOT/.claude/skills/verify-agnes-app/scripts"
cd "$ROOT"

die() { echo "launch: FAILED $*" >&2; exit 1; }
trap 'die "step exited $? at launch.sh line $LINENO: $BASH_COMMAND"' ERR

AUTH="${AGNES_VERIFY_AUTH:-dev}"
[[ "$AUTH" == dev || "$AUTH" == real ]] || die "AGNES_VERIFY_AUTH must be dev or real, not $AUTH"
ONLINE="${AGNES_VERIFY_ONLINE:-0}"
WEB_WATCH="${AGNES_VERIFY_WEB_WATCH:-1}"
START_TIMEOUT="${AGNES_VERIFY_START_TIMEOUT:-180}"
SEED="${AGNES_VERIFY_SEED:-}"
SEED_WHY="AGNES_VERIFY_SEED=0"
if [[ -z "$SEED" ]]; then
  if python3 "$ROOT/scripts/dev/prototype_mode.py" active >/dev/null 2>&1; then SEED=1; else SEED=0; fi
  SEED_WHY="not on a proto/* branch; AGNES_VERIFY_SEED=1 seeds it"
fi
[[ "$SEED" == 0 || "$SEED" == 1 ]] || die "AGNES_VERIFY_SEED must be 0 or 1, not $SEED"
TMP_ROOT="${TMPDIR:-/tmp}"

source "$SCRIPTS/pg-env.sh"
for tool in initdb pg_ctl createdb psql lsof curl; do
  command -v "$tool" >/dev/null || die "$tool not on PATH; $SCRIPTS/prereqs.sh lists what this machine lacks and --install installs it"
done
if command -v corepack >/dev/null; then PNPM=(env COREPACK_ENABLE_DOWNLOAD_PROMPT=0 corepack pnpm); else PNPM=(pnpm); fi
command -v "${PNPM[0]}" >/dev/null || die "neither corepack nor pnpm on PATH; $SCRIPTS/prereqs.sh lists what this machine lacks and --install installs it"

run_dir_for() { local dir="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$1}"; echo "${dir%/}"; }
listener_of() { lsof -nP -iTCP:"$1" -sTCP:LISTEN -t 2>/dev/null | head -1 || true; }
own_orphan() {
  local dir pid
  dir="$(run_dir_for "$1")"
  pid="$(listener_of "$1")"
  [[ -n "$pid" && "$("$SCRIPTS/owner.sh" "$dir")" == "$ROOT" && "$(cat "$dir/uvicorn.pid" 2>/dev/null)" == "$pid" ]] \
    && ps -p "$pid" -o command= 2>/dev/null | grep -Eq "uvicorn (app\.main|sandbox_app):app"
}
port_free_for_us() {
  local dir owner pg_pid
  [[ " $TRIED " != *" $1 "* ]] || return 1
  dir="$(run_dir_for "$1")"
  owner="$("$SCRIPTS/owner.sh" "$dir")"
  [[ -z "$owner" || "$owner" == "$ROOT" ]] || return 1
  [[ -z "$(listener_of "$1")" ]] || own_orphan "$1" || return 1
  pg_pid="$(listener_of $(($1 + 46000)))"
  [[ -z "$pg_pid" || "$owner" == "$ROOT" ]]
}
choose_port() {
  local recorded derived candidate step
  if [[ -n "$AUTO" ]]; then
    recorded="$("$SCRIPTS/port.sh" --auto 2>/dev/null | head -n 1 || true)"
  else
    recorded="$("$SCRIPTS/port.sh" --launched 2>/dev/null | head -n 1 || true)"
  fi
  derived="$("$SCRIPTS/port.sh" --derived)"
  for candidate in $recorded 9100 "$derived"; do
    [[ -z "$AUTO" || "$candidate" != 9100 ]] || continue
    if port_free_for_us "$candidate"; then echo "$candidate"; return 0; fi
  done
  for step in $(seq 1 79); do
    candidate=$((9110 + (derived - 9110 + step * 10) % 800))
    if port_free_for_us "$candidate"; then echo "$candidate"; return 0; fi
  done
  return 1
}

owned_dir() { [[ -d "$1" && ! -L "$1" && -O "$1" ]] || die "$1 is a link or belongs to another user; set AGNES_VERIFY_RUN_DIR to a directory of your own"; }
descendants() {
  local child
  for child in $(pgrep -P "$1" || true); do
    echo "$child"
    descendants "$child"
  done
}
stop_left_watch() {
  local pid
  pid="$(cat "$RUN_DIR/web-watch.pid" 2>/dev/null || true)"
  [[ -n "$pid" ]] && ps -p "$pid" -o command= 2>/dev/null | grep -q -- "vite build --watch" \
    && kill $(descendants "$pid") "$pid" 2>/dev/null && sleep 1 || true
}
source "$SCRIPTS/run-lock.sh"
TRIED=""
PINNED="${AGNES_VERIFY_PORT:-}"
AUTO=""
if [[ "$PINNED" == auto ]]; then
  AUTO=1
  PINNED=""
fi
MODE="${AGNES_VERIFY_LAUNCH_MODE:-}"
if [[ -n "$MODE" ]]; then
  [[ -n "$PINNED" && "$MODE" =~ ^(auto|pinned|free)$ ]] \
    || die "AGNES_VERIFY_LAUNCH_MODE=$MODE relaunches a named instance in the mode it had: it takes auto, pinned or free, and only with AGNES_VERIFY_PORT=<port>"
elif [[ -n "$AUTO" ]]; then
  MODE=auto
elif [[ -n "$PINNED" ]]; then
  MODE=pinned
else
  MODE=free
fi
while :; do
  if [[ -n "$PINNED" ]]; then
    PORT="$("$SCRIPTS/port.sh")"
  else
    PORT="$(choose_port)" || die "no free port between 9100 and 9900 for this checkout; stop an instance you own or set AGNES_VERIFY_PORT"
  fi
  RUN_DIR="$(run_dir_for "$PORT")"
  STATE="$RUN_DIR/state"
  if [[ -n "$(listener_of "$PORT")" ]] && ! own_orphan "$PORT"; then
    die "port $PORT is taken by pid $(listener_of "$PORT"), which this checkout did not launch; unset AGNES_VERIFY_PORT to let the launcher pick a free port"
  fi
  mkdir -p "$RUN_DIR"
  owned_dir "$RUN_DIR"
  LOCKED=0
  lock_run_dir || LOCKED=$?
  if [[ "$LOCKED" == 75 ]] && ! kill -0 "$(cat "$RUN_DIR/launch.pid" 2>/dev/null || echo 0)" 2>/dev/null \
    && [[ "$("$SCRIPTS/owner.sh" "$RUN_DIR")" == "$ROOT" ]]; then
    echo "launch: the launch that held $RUN_DIR is gone; stopping the web watcher it left holding the lock"
    stop_left_watch
    LOCKED=0
    lock_run_dir || LOCKED=$?
  fi
  [[ "$LOCKED" == 0 ]] && break
  [[ "$LOCKED" == 75 ]] || die "could not lock $RUN_DIR/launch.lock (exit $LOCKED); python3 with fcntl is needed"
  [[ -z "$PINNED" ]] || die "$RUN_DIR is in use by another launch (pid $(cat "$RUN_DIR/launch.pid" 2>/dev/null || echo unknown)); wait for it, or unset AGNES_VERIFY_PORT so the launcher picks a free port. Do not run cleanup.sh: the run is not yours"
  exec 9>&-
  TRIED="$TRIED $PORT"
done
if [[ -n "$AUTO" ]]; then
  echo "launch: AGNES_VERIFY_PORT=auto; this checkout uses port $PORT (helpers given AGNES_VERIFY_PORT=auto find it from the auto launch record; a launch that is not auto never changes it)"
elif [[ -z "$PINNED" && "$PORT" != 9100 ]]; then
  echo "launch: port 9100 is held by another instance or checkout; this checkout uses port $PORT (helpers find it without AGNES_VERIFY_PORT)"
fi
PG_PORT="${AGNES_VERIFY_PG_PORT:-$((PORT + 46000))}"
DB_URL="postgresql+psycopg://agnes@127.0.0.1:$PG_PORT/agnes"
mkdir -p "$STATE"
owned_dir "$STATE"
mkdir -p "$STATE/data" "$STATE/config" "$STATE/artifacts" "$RUN_DIR/evidence"

"$ROOT/scripts/dev/worktree-link-shared.sh" "$ROOT" >&2 || true
if [[ ! -x .venv/bin/uvicorn ]]; then
  command -v uv >/dev/null || die "the Python environment .venv is missing and uv is not installed to create it; $SCRIPTS/prereqs.sh --install installs it, then launch again"
  [[ ! -L .venv ]] || rm .venv
  echo "launch: creating the Python environment in $ROOT/.venv with uv sync (a few minutes on a cold cache)"
  env -u VIRTUAL_ENV -u UV_PROJECT_ENVIRONMENT uv sync --frozen --extra dev --extra server --extra extraction --extra session-analysis >"$RUN_DIR/uv-sync.log" 2>&1 9>&- \
    || die "uv sync failed: $(tail -1 "$RUN_DIR/uv-sync.log"); full log in $RUN_DIR/uv-sync.log"
  [[ -x .venv/bin/uvicorn ]] || die "uv sync finished but .venv/bin/uvicorn is still missing; read $RUN_DIR/uv-sync.log"
fi

echo $$ >"$RUN_DIR/launch.pid"
chmod 700 "$STATE"
if [[ ! -s "$STATE/auth.mode" ]]; then
  if [[ -f "$STATE/pg/PG_VERSION" ]]; then echo dev; else echo "$AUTH"; fi >"$STATE/auth.mode"
fi
[[ "$(cat "$STATE/auth.mode")" == "$AUTH" ]] \
  || die "$RUN_DIR was created in $(cat "$STATE/auth.mode") auth mode; run AGNES_VERIFY_PORT=$PORT AGNES_VERIFY_RUN_DIR=$(printf %q "$RUN_DIR") $SCRIPTS/cleanup.sh before launching with AGNES_VERIFY_AUTH=$AUTH"
echo "$ROOT" >"$RUN_DIR/owner"
echo "$MODE" >"$RUN_DIR/launch-mode"
rm -f "$RUN_DIR/scenario.json"
RECORD="$("$SCRIPTS/port.sh" --record-file)"
mkdir -p -m 700 "$(dirname "$RECORD")"
owned_dir "$(dirname "$RECORD")"
echo "$PORT" >"$RECORD.$$"
mv -f "$RECORD.$$" "$RECORD"
RUN_RECORD="$("$SCRIPTS/port.sh" --run-record-file)"
echo "$RUN_DIR" >"$RUN_RECORD.$$"
mv -f "$RUN_RECORD.$$" "$RUN_RECORD"
if [[ "$MODE" == auto ]]; then
  AUTO_RECORD="$("$SCRIPTS/port.sh" --auto-record-file)"
  printf '%s\n%s\n' "$PORT" "$RUN_DIR" >"$AUTO_RECORD.$$"
  mv -f "$AUTO_RECORD.$$" "$AUTO_RECORD"
fi

if own_orphan "$PORT"; then
  ORPHAN="$(listener_of "$PORT")"
  echo "launch: stopping uvicorn $ORPHAN left on port $PORT by an earlier launch of this checkout"
  kill "$ORPHAN"
  for _ in $(seq 1 20); do kill -0 "$ORPHAN" 2>/dev/null || break; sleep 0.5; done
  kill -0 "$ORPHAN" 2>/dev/null && die "uvicorn $ORPHAN from an earlier launch did not stop within 10 s"
fi
rm -f "$RUN_DIR/uvicorn.pid" "$RUN_DIR/offline.armed" "$RUN_DIR/ready" "$RUN_DIR/seeded"

if [[ "${AGNES_VERIFY_SKIP_WEB_BUILD:-0}" != 1 ]]; then
  [[ ! -L web/node_modules ]] || rm web/node_modules
  (cd web && "${PNPM[@]}" install --frozen-lockfile && "${PNPM[@]}" build) >"$RUN_DIR/web-build.log" 2>&1 9>&- \
    || die "web build failed: $(grep -m1 -iE 'error|ERR_' "$RUN_DIR/web-build.log" || tail -1 "$RUN_DIR/web-build.log"); full log in $RUN_DIR/web-build.log"
fi

PG=(${AS_PG[@]+"${AS_PG[@]}"})
pg_dir_for_postgres_user() {
  [[ ${#AS_PG[@]} -gt 0 ]] || return 0
  chmod 711 "$STATE"
  mkdir -p "$STATE/pg" && touch "$STATE/pg.log"
  chown postgres "$STATE/pg" "$STATE/pg.log" && chmod 700 "$STATE/pg"
  "${AS_PG[@]}" test -w "$STATE/pg" \
    || die "the postgres user cannot reach $STATE/pg; set AGNES_VERIFY_RUN_DIR under a directory it can traverse, such as /tmp"
}
pg_init() {
  [[ ! -L "$STATE/pg" ]] || die "$STATE/pg is a link; run AGNES_VERIFY_PORT=$PORT AGNES_VERIFY_RUN_DIR=$(printf %q "$RUN_DIR") $SCRIPTS/cleanup.sh"
  pg_dir_for_postgres_user
  [[ ! -d "$STATE/pg" ]] || ${PG[@]+"${PG[@]}"} find "$STATE/pg" -mindepth 1 -delete
  LC_ALL=C ${PG[@]+"${PG[@]}"} initdb -D "$STATE/pg" -U agnes --auth=trust --locale=C -E UTF8 >"$STATE/initdb.log" 2>&1 \
    || die "initdb failed: $(tail -1 "$STATE/initdb.log")"
  touch "$STATE/pg.ready"
}
pg_running() { LC_ALL=C ${PG[@]+"${PG[@]}"} pg_ctl -D "$STATE/pg" status >/dev/null 2>&1; }
pg_start() {
  LC_ALL=C ${PG[@]+"${PG[@]}"} pg_ctl -D "$STATE/pg" -w -t 60 -l "$STATE/pg.log" \
    -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" start >/dev/null 2>&1 9>&-
}
pg_ready() { [[ -f "$STATE/pg/PG_VERSION" && ( -f "$STATE/pg.ready" || -f "$STATE/pg/postmaster.opts" ) ]]; }

pg_dir_for_postgres_user
pg_ready || pg_init
if ! pg_running; then
  PG_HOLDER="$(listener_of "$PG_PORT")"
  [[ -z "$PG_HOLDER" ]] || die "Postgres port $PG_PORT is taken by pid $PG_HOLDER, which is not this run's cluster; unset AGNES_VERIFY_PORT or set AGNES_VERIFY_PG_PORT"
  if ! pg_start; then
    STALE="$(head -1 "$STATE/pg/postmaster.pid" 2>/dev/null || true)"
    if [[ -n "$STALE" ]] && ! kill -0 "$STALE" 2>/dev/null; then rm -f "$STATE/pg/postmaster.pid"; fi
    if ! pg_start; then
      BROKEN="$STATE/pg.broken.$(date +%Y%m%d%H%M%S)"
      echo "launch: REPAIR Postgres in $STATE/pg did not start ($(tail -1 "$STATE/pg.log" 2>/dev/null)); moved it to $BROKEN and created a fresh cluster"
      mv "$STATE/pg" "$BROKEN"
      rm -f "$STATE/pg.ready"
      pg_init
      pg_start || die "a fresh Postgres cluster did not start either: $(tail -1 "$STATE/pg.log"); full log in $STATE/pg.log"
    fi
  fi
fi
psql -h 127.0.0.1 -p "$PG_PORT" -U agnes -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='agnes'" | grep -q 1 \
  || createdb -h 127.0.0.1 -p "$PG_PORT" -U agnes agnes

cat >"$STATE/config/instance.yaml" <<YAML
config_version: 1
server:
  public_url: http://127.0.0.1:$PORT
artifacts:
  enabled: true
  host: artifacts.localhost
  object_store:
    backend: local
    root: $STATE/artifacts
YAML

APP_ENV=(
  "DATA_DIR=$STATE/data"
  "SESSION_DATA_DIR=$STATE/data/user_sessions"
  "STATE_DIR=$STATE/data/state"
  "CONFIG_DIR=$STATE/config"
  "DATABASE_URL=$DB_URL"
  "AGNES_MCP_INTERNAL_URL=http://127.0.0.1:$PORT"
  "TESTING=1"
  "DEBUG=0"
  "AGNES_CHAT_ENABLED=${AGNES_CHAT_ENABLED:-true}"
  "AGNES_VERIFY_SCENARIO_FILE=$RUN_DIR/scenario.json"
)
if [[ "$AUTH" == dev ]]; then
  APP_ENV+=("LOCAL_DEV_MODE=1")
else
  unset LOCAL_DEV_MODE UVICORN_ENV_FILE SEED_ADMIN_EMAIL SEED_ADMIN_PASSWORD SMTP_HOST AGNES_AUTH_PROVIDERS
  [[ -s "$STATE/jwt.secret" ]] || ( umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(48))' >"$STATE/jwt.secret" )
  APP_ENV+=("JWT_SECRET_KEY=$(cat "$STATE/jwt.secret")")
fi

PASSED=()
if [[ "$ONLINE" == 1 ]]; then
  echo "launch: WARNING AGNES_VERIFY_ONLINE=1: the app inherits this shell's environment and may reach the network, send email and deliver webhooks"
  CLEAN_ENV=0
  APP_ENV+=("PYTHONPATH=$SCRIPTS/sandbox${PYTHONPATH:+:$PYTHONPATH}")
else
  : >"$RUN_DIR/offline.log"
  DEAD_PROXY="http://127.0.0.1:9"
  LOCAL_HOSTS="localhost,127.0.0.1,::1,.localhost"
  APP_ENV+=(
    "PYTHONPATH=$SCRIPTS/offline:$SCRIPTS/sandbox"
    "AGNES_VERIFY_OFFLINE_LOG=$RUN_DIR/offline.log"
    "AGNES_VERIFY_OFFLINE_ARMED=$RUN_DIR/offline.armed"
    "HTTP_PROXY=$DEAD_PROXY" "HTTPS_PROXY=$DEAD_PROXY" "ALL_PROXY=$DEAD_PROXY"
    "http_proxy=$DEAD_PROXY" "https_proxy=$DEAD_PROXY" "all_proxy=$DEAD_PROXY"
    "NO_PROXY=$LOCAL_HOSTS" "no_proxy=$LOCAL_HOSTS"
  )
  for name in PATH HOME USER LOGNAME SHELL TMPDIR LANG LC_ALL LC_CTYPE TERM TZ; do
    [[ -z "${!name+x}" ]] || APP_ENV+=("$name=${!name}")
  done
  for name in $(compgen -e | grep -E '^AGNES_[A-Z0-9_]+_ENABLED$' | grep -vx AGNES_CHAT_ENABLED || true) ${AGNES_VERIFY_PASS_ENV:-}; do
    [[ "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || die "AGNES_VERIFY_PASS_ENV holds '$name', which is not a variable name"
    [[ -z "${!name+x}" ]] || { APP_ENV+=("$name=${!name}"); PASSED+=("$name"); }
  done
  CLEAN_ENV=1
fi
apply_app_env() {
  if [[ "$CLEAN_ENV" == 1 ]]; then
    for name in $(compgen -e); do unset "$name" 2>/dev/null || true; done
  fi
  for pair in "${APP_ENV[@]}"; do export "$pair"; done
}

(apply_app_env; exec .venv/bin/python -m app.db_migrate) >"$STATE/migrate.log" 2>&1 9>&- \
  || die "migration failed: $(grep -m1 -E 'Error|Exception' "$STATE/migrate.log" || tail -1 "$STATE/migrate.log"); full log in $STATE/migrate.log"

if [[ "$WEB_WATCH" == 1 ]]; then
  stop_left_watch
  (exec 9>&-; cd web && exec nohup "${PNPM[@]}" exec vite build --watch >"$RUN_DIR/web-watch.log" 2>&1 </dev/null) &
  echo $! >"$RUN_DIR/web-watch.pid"
fi

cat >"$RUN_DIR/env" <<ENV
AGNES_VERIFY_RUN_DIR=$RUN_DIR
AGNES_VERIFY_PORT=$PORT
AGNES_VERIFY_PG_PORT=$PG_PORT
AGNES_SERVER=http://127.0.0.1:$PORT
AGNES_VERIFY_AUTH=$AUTH
AGNES_VERIFY_ONLINE=$ONLINE
AGNES_VERIFY_WEB_WATCH=$WEB_WATCH
AGNES_VERIFY_PASSED_ENV=${PASSED[*]:-}
ENV

APP_LOG="$RUN_DIR/app.log"
: >"$APP_LOG"
(apply_app_env; exec "$ROOT/.venv/bin/uvicorn" sandbox_app:app --host 127.0.0.1 --port "$PORT" --loop asyncio) >>"$APP_LOG" 2>&1 </dev/null 9>&- &
APP_PID=$!
echo "$APP_PID" >"$RUN_DIR/uvicorn.pid"
tail -n +1 -f "$APP_LOG" 9>&- &
TAIL_PID=$!
stop_children() {
  kill "$TAIL_PID" 2>/dev/null || true
  if kill -0 "$APP_PID" 2>/dev/null; then
    kill "$APP_PID" 2>/dev/null || true
    for _ in $(seq 1 20); do kill -0 "$APP_PID" 2>/dev/null || break; sleep 0.5; done
  fi
}
trap stop_children EXIT
trap 'exit 143' TERM INT HUP
trap - ERR
last_error() { grep -E 'Error|Exception|error:' "$APP_LOG" | tail -1 || true; }
app_died() { die "the app process $APP_PID exited during start: $(last_error || tail -1 "$APP_LOG"); full log in $APP_LOG"; }

echo "launch: run dir $RUN_DIR, Postgres 127.0.0.1:$PG_PORT, auth $AUTH, web watch $WEB_WATCH; waiting for http://127.0.0.1:$PORT"
DEADLINE=$((SECONDS + START_TIMEOUT))
until curl -sf --max-time 2 "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; do
  kill -0 "$APP_PID" 2>/dev/null || app_died
  ((SECONDS < DEADLINE)) || die "the app did not answer /api/health within $START_TIMEOUT s: $(last_error); full log in $APP_LOG"
  sleep 1
done
if [[ "$AUTH" == real ]]; then
  AGNES_VERIFY_PORT="$PORT" AGNES_VERIFY_RUN_DIR="$RUN_DIR" "$SCRIPTS/bootstrap-admin.sh" >"$STATE/bootstrap.log" 2>&1 </dev/null 9>&- \
    || die "admin bootstrap failed: $(tail -1 "$STATE/bootstrap.log")"
fi
DOCTOR="$(AGNES_VERIFY_PORT="$PORT" AGNES_VERIFY_RUN_DIR="$RUN_DIR" "$SCRIPTS/doctor.sh" 9>&- 2>&1)" \
  || die "${DOCTOR#doctor: FAIL }"
echo "$DOCTOR"
if [[ "$SEED" == 1 ]]; then
  AGNES_VERIFY_PORT="$PORT" AGNES_VERIFY_RUN_DIR="$RUN_DIR" "$SCRIPTS/seed-demo.sh" >"$RUN_DIR/seed.log" 2>&1 </dev/null 9>&- \
    || die "demo world seed failed: $(grep -m1 -E 'Error|seed-demo:' "$RUN_DIR/seed.log" || tail -1 "$RUN_DIR/seed.log"); full log in $RUN_DIR/seed.log; a prototype needs this data, so fix the cause, or launch with AGNES_VERIFY_SEED=0 for an empty instance"
  grep '^seed-demo:' "$RUN_DIR/seed.log" | sed 's/^seed-demo:/launch: demo world:/'
  : >"$RUN_DIR/seeded"
else
  echo "launch: demo world not seeded ($SEED_WHY); the instance is empty"
fi
: >"$RUN_DIR/ready"
echo "launch: READY http://127.0.0.1:$PORT (started in ${SECONDS} s)"
echo "launch: this instance is AGNES_VERIFY_PORT=$PORT AGNES_VERIFY_RUN_DIR=$(printf %q "$RUN_DIR"); give helpers both to name it"
set +e
wait "$APP_PID"
CODE=$?
CAUSE="exited with code $CODE"
((CODE <= 128)) || CAUSE="was killed by signal $((CODE - 128))"
echo "launch: STOPPED the app process $APP_PID $CAUSE; last log line: $(tail -1 "$APP_LOG" | cut -c1-300); full log in $APP_LOG" >&2
exit 1
