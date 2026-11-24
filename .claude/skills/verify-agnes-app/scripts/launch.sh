#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
cd "$ROOT"

PORT="$("$ROOT/.claude/skills/verify-agnes-app/scripts/port.sh")"
AUTH="${AGNES_VERIFY_AUTH:-dev}"
[[ "$AUTH" == dev || "$AUTH" == real ]] || { echo "launch: AGNES_VERIFY_AUTH must be dev or real, not $AUTH" >&2; exit 1; }
CHAT="${AGNES_VERIFY_CHAT:-}"
[[ -z "$CHAT" || "$CHAT" == stub ]] || { echo "launch: AGNES_VERIFY_CHAT must be empty or stub, not $CHAT" >&2; exit 1; }
STUB_PORT=$((PORT + 1))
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
[[ -x .venv/bin/uvicorn ]] || { echo "launch: .venv/bin/uvicorn missing; run scripts/dev/worktree-link-shared.sh \"$ROOT\"" >&2; exit 1; }
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "launch: port $PORT is already taken by a process this run did not start; pick AGNES_VERIFY_PORT" >&2
  exit 1
fi
if [[ "$CHAT" == stub ]] && lsof -nP -iTCP:"$STUB_PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "launch: stub port $STUB_PORT is already taken; run cleanup.sh or pick AGNES_VERIFY_PORT" >&2
  exit 1
fi

mkdir -p "$STATE/data" "$STATE/config" "$STATE/artifacts" "$RUN_DIR/evidence"
chmod 700 "$STATE"
if [[ ! -s "$STATE/auth.mode" ]]; then
  if [[ -f "$STATE/pg/PG_VERSION" ]]; then echo dev; else echo "$AUTH"; fi >"$STATE/auth.mode"
fi
[[ "$(cat "$STATE/auth.mode")" == "$AUTH" ]] \
  || { echo "launch: $RUN_DIR was created in $(cat "$STATE/auth.mode") auth mode; run cleanup.sh before launching with AGNES_VERIFY_AUTH=$AUTH" >&2; exit 1; }

if [[ "${AGNES_VERIFY_SKIP_WEB_BUILD:-0}" != 1 ]]; then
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
if [[ ! -f "$STATE/pg/PG_VERSION" ]]; then
  LC_ALL=C ${AS_PG[@]+"${AS_PG[@]}"} initdb -D "$STATE/pg" -U agnes --auth=trust --locale=C -E UTF8 >"$STATE/initdb.log"
fi
if ! LC_ALL=C ${AS_PG[@]+"${AS_PG[@]}"} pg_ctl -D "$STATE/pg" status >/dev/null 2>&1; then
  LC_ALL=C ${AS_PG[@]+"${AS_PG[@]}"} pg_ctl -D "$STATE/pg" -w -l "$STATE/pg.log" \
    -o "-p $PG_PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=''" start >/dev/null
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

if [[ "$CHAT" == stub ]]; then
  export AGNES_CHAT_PROVIDER=kai-agent AGNES_CHAT_KAI_AGENT_URL="http://127.0.0.1:$STUB_PORT"
  export KAI_HOST_JWT_SECRET="${KAI_HOST_JWT_SECRET:-local-dev-secret}"
  KAI_STUB_HOST=127.0.0.1 KAI_STUB_PORT="$STUB_PORT" KAI_STUB_HOST_URL="http://127.0.0.1:$PORT" nohup .venv/bin/python -m services.kai_engine_stub \
    >"$RUN_DIR/stub.log" 2>&1 </dev/null &
  echo $! >"$RUN_DIR/stub.pid"
fi
if [[ "${AGNES_VERIFY_WEB_WATCH:-0}" == 1 ]]; then
  (cd web && exec nohup "${PNPM[@]}" exec vite build --watch >"$RUN_DIR/web-watch.log" 2>&1 </dev/null) &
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
    >"$STATE/bootstrap.log" 2>&1 </dev/null &
  echo $! >"$RUN_DIR/bootstrap.pid"
fi
echo "launch: run dir $RUN_DIR, app http://127.0.0.1:$PORT, Postgres 127.0.0.1:$PG_PORT, auth $AUTH${CHAT:+, chat stub 127.0.0.1:$STUB_PORT}"
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
