#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
STATE="$REPO/.bench-runs/stub/instance"
PG_DATA="$REPO/.bench-runs/stub/pg"
AGNES_PORT=8775
PG_PORT=5445
ENGINE_PORT=3015
ENGINE_MODULE="scripts.eval.stub_engine"
PYTHON="$REPO/.venv/bin/python"

usage() {
  echo "usage: $0 up [--agnes-port N] [--pg-port N] [--engine-port N] [--engine-module MODULE]"
  echo "       $0 down"
  echo "       $0 status"
  exit 2
}

pg_bin() {
  "$PYTHON" -c 'import pathlib, pixeltable_pgserver as p; print(pathlib.Path(p.__file__).parent / "pginstall" / "bin")'
}

port_free() {
  if lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "port $1 is already in use; pass another port or stop whatever holds it" >&2
    return 1
  fi
}

wait_http() {
  local url="$1" tries="${2:-60}"
  for _ in $(seq 1 "$tries"); do
    if curl -s -o /dev/null -w '%{http_code}' "$url" 2>/dev/null | grep -q 200; then return 0; fi
    sleep 2
  done
  echo "timed out waiting for $url" >&2
  return 1
}

secrets() {
  mkdir -p "$STATE/data/state" "$STATE/config"
  chmod 700 "$STATE"
  umask 077
  [ -f "$STATE/jwt.secret" ] || openssl rand -hex 32 > "$STATE/jwt.secret"
  [ -f "$STATE/session.secret" ] || openssl rand -hex 32 > "$STATE/session.secret"
  [ -f "$STATE/kai_host_jwt.secret" ] || openssl rand -hex 32 > "$STATE/kai_host_jwt.secret"
  [ -f "$STATE/data/state/instance.yaml" ] || cp "$REPO/scripts/bench_memory/instance.yaml" "$STATE/data/state/instance.yaml"
  cp "$REPO/scripts/bench_memory/instance.yaml" "$STATE/config/instance.yaml"
  {
    echo "DATA_DIR=$STATE/data"
    echo "SESSION_DATA_DIR=$STATE/data/user_sessions"
    echo "CONFIG_DIR=$STATE/config"
    echo "DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:$PG_PORT/agnes_bench"
    echo "JWT_SECRET_KEY=$(cat "$STATE/jwt.secret")"
    echo "SESSION_SECRET=$(cat "$STATE/session.secret")"
    echo "KAI_HOST_JWT_SECRET=$(cat "$STATE/kai_host_jwt.secret")"
    echo "AGNES_CHAT_ENABLED=true"
    echo "AGNES_CHAT_PROVIDER=kai-agent"
    echo "AGNES_CHAT_KAI_AGENT_URL=http://127.0.0.1:$ENGINE_PORT"
    echo "AGNES_MCP_INTERNAL_URL=http://127.0.0.1:$AGNES_PORT"
    echo "ANTHROPIC_API_KEY=stub-stack-no-model"
    echo "ANTHROPIC_BASE_URL=http://127.0.0.1:9"
  } > "$STATE/agnes.env"
  printf '%s\n' "$AGNES_PORT" > "$STATE/agnes.port"
}

postgres() {
  local bin
  bin="$(pg_bin)"
  if [ ! -f "$PG_DATA/PG_VERSION" ]; then
    mkdir -p "$PG_DATA"
    "$bin/initdb" -D "$PG_DATA" -U postgres -E UTF8 --no-locale >/dev/null
    printf "unix_socket_directories = ''\nlisten_addresses = '127.0.0.1'\nport = %s\n" "$PG_PORT" >> "$PG_DATA/postgresql.conf"
  fi
  if ! "$bin/pg_ctl" -D "$PG_DATA" status >/dev/null 2>&1; then
    port_free "$PG_PORT"
    "$bin/pg_ctl" -D "$PG_DATA" -l "$PG_DATA/postgres.log" -o "-p $PG_PORT" -w start >/dev/null
  fi
  "$bin/psql" -h 127.0.0.1 -p "$PG_PORT" -U postgres -tAc "SELECT 1 FROM pg_database WHERE datname='agnes_bench'" \
    | grep -q 1 || "$bin/createdb" -h 127.0.0.1 -p "$PG_PORT" -U postgres agnes_bench
}

engine() {
  port_free "$ENGINE_PORT"
  (
    cd "$REPO"
    PYTHONPATH="$REPO" KAI_HOST_JWT_SECRET="$(cat "$STATE/kai_host_jwt.secret")" KAI_STUB_HOST=127.0.0.1 \
      KAI_STUB_PORT="$ENGINE_PORT" KAI_STUB_STEP_DELAY=0.01 STUB_AGNES_URL="http://127.0.0.1:$AGNES_PORT" \
      nohup "$PYTHON" -m "$ENGINE_MODULE" >"$STATE/engine.log" 2>&1 &
    echo $! >"$STATE/engine.pid"
  )
  wait_http "http://127.0.0.1:$ENGINE_PORT/health" 30
}

agnes() {
  port_free "$AGNES_PORT"
  (
    cd "$REPO"
    set -a
    . "$STATE/agnes.env"
    set +a
    "$PYTHON" -m alembic upgrade heads >"$STATE/alembic.log" 2>&1
    nohup "$PYTHON" -m uvicorn app.main:app --env-file "$STATE/agnes.env" --host 127.0.0.1 --port "$AGNES_PORT" \
      >"$STATE/agnes.log" 2>&1 &
    echo $! >"$STATE/agnes.pid"
  )
  wait_http "http://127.0.0.1:$AGNES_PORT/api/version" 90
}

api() {
  local method="$1" path="$2" token="$3" body="${4:-}"
  if [ -n "$body" ]; then
    curl -s -X "$method" "http://127.0.0.1:$AGNES_PORT$path" -H @<(printf 'Authorization: Bearer %s\n' "$token") \
      -H 'Content-Type: application/json' -d "$body"
  else
    curl -s -X "$method" "http://127.0.0.1:$AGNES_PORT$path" -H @<(printf 'Authorization: Bearer %s\n' "$token")
  fi
}

bootstrap() {
  umask 077
  if [ ! -f "$STATE/pat" ]; then
    [ -f "$STATE/admin.pw" ] || openssl rand -hex 16 > "$STATE/admin.pw"
    local body jwt
    body=$(jq -n --arg p "$(cat "$STATE/admin.pw")" '{email:"bench-owner@bench.invalid",name:"Bench Owner",password:$p}')
    jwt=$(curl -s -X POST "http://127.0.0.1:$AGNES_PORT/auth/bootstrap" -H 'Content-Type: application/json' -d "$body" | jq -r .access_token)
    [ -n "$jwt" ] && [ "$jwt" != null ] || { echo "admin bootstrap failed" >&2; return 1; }
    api POST /auth/tokens "$jwt" '{"name":"memory-bench"}' | jq -r .token > "$STATE/pat"
  fi
  local pat everyone
  pat=$(cat "$STATE/pat")
  everyone=$(api GET /api/admin/groups "$pat" | jq -r '(if type == "array" then . else .groups end)[] | select(.name == "Everyone") | .id')
  api POST /api/admin/grants "$pat" "{\"group_id\":\"$everyone\",\"resource_type\":\"chat\",\"resource_id\":\"chat\"}" >/dev/null
}

stop_pid() {
  local file="$1"
  if [ -f "$file" ]; then kill "$(cat "$file")" 2>/dev/null || true; rm -f "$file"; fi
}

down() {
  stop_pid "$STATE/agnes.pid"
  stop_pid "$STATE/engine.pid"
  if [ -f "$PG_DATA/PG_VERSION" ]; then "$(pg_bin)/pg_ctl" -D "$PG_DATA" -m fast stop >/dev/null 2>&1 || true; fi
  rm -rf "$REPO/.bench-runs/stub"
  echo "stopped; removed .bench-runs/stub"
}

status() {
  curl -s -o /dev/null -w "agnes  %{http_code}\n" "http://127.0.0.1:$AGNES_PORT/api/version" || true
  curl -s -o /dev/null -w "engine %{http_code}\n" "http://127.0.0.1:$ENGINE_PORT/health" || true
}

cmd="${1:-}"
shift || true
while [ $# -gt 0 ]; do
  case "$1" in
    --agnes-port) AGNES_PORT="$2"; shift 2 ;;
    --pg-port) PG_PORT="$2"; shift 2 ;;
    --engine-port) ENGINE_PORT="$2"; shift 2 ;;
    --engine-module) ENGINE_MODULE="$2"; shift 2 ;;
    *) usage ;;
  esac
done

case "$cmd" in
  up)
    secrets
    postgres
    agnes
    engine
    bootstrap
    status
    echo "instance dir: $STATE"
    echo "base url: http://127.0.0.1:$AGNES_PORT"
    ;;
  down) down ;;
  status) status ;;
  *) usage ;;
esac
