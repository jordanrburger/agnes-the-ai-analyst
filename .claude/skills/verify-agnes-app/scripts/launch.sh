#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
cd "$ROOT"

PORT="$("$ROOT/.claude/skills/verify-agnes-app/scripts/port.sh")"
AUTH="${AGNES_VERIFY_AUTH:-dev}"
[[ "$AUTH" == dev || "$AUTH" == real ]] || { echo "launch: AGNES_VERIFY_AUTH must be dev or real, not $AUTH" >&2; exit 1; }
PG_PORT="${AGNES_VERIFY_PG_PORT:-$((PORT + 46000))}"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"
STATE="$RUN_DIR/state"
DB_URL="postgresql+psycopg://agnes@127.0.0.1:$PG_PORT/agnes"

source "$ROOT/.claude/skills/verify-agnes-app/scripts/pg-env.sh"
for tool in initdb pg_ctl createdb psql lsof curl; do
  command -v "$tool" >/dev/null || { echo "launch: $tool not on PATH (Postgres: brew install postgresql@18)" >&2; exit 1; }
done
if command -v corepack >/dev/null; then PNPM=(env COREPACK_ENABLE_DOWNLOAD_PROMPT=0 corepack pnpm); else PNPM=(pnpm); fi
command -v "${PNPM[0]}" >/dev/null || { echo "launch: neither corepack nor pnpm on PATH" >&2; exit 1; }
[[ -x .venv/bin/uvicorn ]] || "$ROOT/scripts/dev/worktree-link-shared.sh" "$ROOT" >&2 || true
if [[ ! -x .venv/bin/uvicorn ]]; then
  if [[ -e .venv && ! -L .venv ]]; then
    echo "launch: .venv in this checkout has no uvicorn and is not a link, so the shared one was not linked; remove it and launch again, or run here: uv sync --frozen --extra dev --extra server --extra extraction --extra session-analysis" >&2
  else
    echo "launch: .venv/bin/uvicorn missing after scripts/dev/worktree-link-shared.sh; in the main checkout run: uv sync --frozen --extra dev --extra server --extra extraction --extra session-analysis" >&2
  fi
  exit 1
fi
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "launch: port $PORT is already taken by a process this run did not start; pick AGNES_VERIFY_PORT" >&2
  exit 1
fi

owned_dir() { [[ -d "$1" && ! -L "$1" && -O "$1" ]] || { echo "launch: $1 is a link or belongs to another user; set AGNES_VERIFY_RUN_DIR to a directory of your own" >&2; exit 1; }; }
mkdir -p "$RUN_DIR"
owned_dir "$RUN_DIR"
mkdir -p "$STATE"
owned_dir "$STATE"
mkdir -p "$STATE/data" "$STATE/config" "$STATE/artifacts" "$RUN_DIR/evidence"
source "$ROOT/.claude/skills/verify-agnes-app/scripts/run-lock.sh"
LOCKED=0
lock_run_dir || LOCKED=$?
if [[ "$LOCKED" == 75 ]]; then
  echo "launch: $RUN_DIR is in use by another launch (pid $(cat "$RUN_DIR/launch.pid" 2>/dev/null || echo unknown)); wait for it, or set AGNES_VERIFY_PORT=auto for this checkout's own port and run dir. Do not run cleanup.sh: the run is not yours" >&2
  exit 1
fi
[[ "$LOCKED" == 0 ]] || { echo "launch: could not lock $RUN_DIR/launch.lock (exit $LOCKED); python3 with fcntl is needed" >&2; exit 1; }
echo $$ >"$RUN_DIR/launch.pid"
chmod 700 "$STATE"
if [[ ! -s "$STATE/auth.mode" ]]; then
  if [[ -f "$STATE/pg/PG_VERSION" ]]; then echo dev; else echo "$AUTH"; fi >"$STATE/auth.mode"
fi
[[ "$(cat "$STATE/auth.mode")" == "$AUTH" ]] \
  || { echo "launch: $RUN_DIR was created in $(cat "$STATE/auth.mode") auth mode; run cleanup.sh before launching with AGNES_VERIFY_AUTH=$AUTH" >&2; exit 1; }
echo "$ROOT" >"$RUN_DIR/owner"

if [[ "${AGNES_VERIFY_SKIP_WEB_BUILD:-0}" != 1 ]]; then
  [[ ! -L web/node_modules ]] || rm web/node_modules
  (cd web && "${PNPM[@]}" install --frozen-lockfile && "${PNPM[@]}" build) >"$RUN_DIR/web-build.log" 2>&1 \
    || { tail -20 "$RUN_DIR/web-build.log" >&2; exit 1; }
fi

if [[ ${#AS_PG[@]} -gt 0 ]]; then
  chmod 711 "$STATE"
  mkdir -p "$STATE/pg" && touch "$STATE/pg.log"
  chown postgres "$STATE/pg" "$STATE/pg.log" && chmod 700 "$STATE/pg"
  "${AS_PG[@]}" test -w "$STATE/pg" \
    || { echo "launch: the postgres user cannot reach $STATE/pg; set AGNES_VERIFY_RUN_DIR under a directory it can traverse, such as /tmp" >&2; exit 1; }
fi
pg_ready() { [[ -f "$STATE/pg/PG_VERSION" && ( -f "$STATE/pg.ready" || -f "$STATE/pg/postmaster.opts" ) ]]; }
if ! pg_ready; then
  [[ ! -L "$STATE/pg" ]] || { echo "launch: $STATE/pg is a link; run cleanup.sh" >&2; exit 1; }
  [[ ! -d "$STATE/pg" ]] || ${AS_PG[@]+"${AS_PG[@]}"} find "$STATE/pg" -mindepth 1 -delete
  LC_ALL=C ${AS_PG[@]+"${AS_PG[@]}"} initdb -D "$STATE/pg" -U agnes --auth=trust --locale=C -E UTF8 >"$STATE/initdb.log"
  touch "$STATE/pg.ready"
fi
if ! LC_ALL=C ${AS_PG[@]+"${AS_PG[@]}"} pg_ctl -D "$STATE/pg" status >/dev/null 2>&1; then
  LC_ALL=C ${AS_PG[@]+"${AS_PG[@]}"} pg_ctl -D "$STATE/pg" -w -l "$STATE/pg.log" \
    -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" start >/dev/null 9>&-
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

export DATA_DIR="$STATE/data"
export SESSION_DATA_DIR="$STATE/data/user_sessions"
export STATE_DIR="$STATE/data/state"
export CONFIG_DIR="$STATE/config"
export DATABASE_URL="$DB_URL"
export AGNES_MCP_INTERNAL_URL="http://127.0.0.1:$PORT"
export TESTING=1 DEBUG=0 AGNES_CHAT_ENABLED="${AGNES_CHAT_ENABLED:-true}"
if [[ "$AUTH" == dev ]]; then
  export LOCAL_DEV_MODE=1
else
  unset LOCAL_DEV_MODE UVICORN_ENV_FILE SEED_ADMIN_EMAIL SEED_ADMIN_PASSWORD SMTP_HOST AGNES_AUTH_PROVIDERS
  [[ -s "$STATE/jwt.secret" ]] || ( umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(48))' >"$STATE/jwt.secret" )
  JWT_SECRET_KEY="$(cat "$STATE/jwt.secret")"
  export JWT_SECRET_KEY
fi

.venv/bin/python -m app.db_migrate >"$STATE/migrate.log" 2>&1 || { tail -20 "$STATE/migrate.log" >&2; exit 1; }

if [[ "${AGNES_VERIFY_WEB_WATCH:-0}" == 1 ]]; then
  (cd web && exec nohup "${PNPM[@]}" exec vite build --watch >"$RUN_DIR/web-watch.log" 2>&1 </dev/null 9>&-) &
  echo $! >"$RUN_DIR/web-watch.pid"
fi

cat >"$RUN_DIR/env" <<ENV
AGNES_VERIFY_RUN_DIR=$RUN_DIR
AGNES_VERIFY_PORT=$PORT
AGNES_VERIFY_PG_PORT=$PG_PORT
AGNES_SERVER=http://127.0.0.1:$PORT
AGNES_VERIFY_AUTH=$AUTH
ENV
echo $$ >"$RUN_DIR/uvicorn.pid"
if [[ "$AUTH" == real ]]; then
  AGNES_VERIFY_PORT="$PORT" AGNES_VERIFY_RUN_DIR="$RUN_DIR" "$ROOT/.claude/skills/verify-agnes-app/scripts/bootstrap-admin.sh" \
    >"$STATE/bootstrap.log" 2>&1 </dev/null 9>&- &
  echo $! >"$RUN_DIR/bootstrap.pid"
fi
echo "launch: run dir $RUN_DIR, app http://127.0.0.1:$PORT, Postgres 127.0.0.1:$PG_PORT, auth $AUTH"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
