#!/usr/bin/env bash
set -euo pipefail

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
UI_COMMIT="2724da194d"
SANDBOX_COMMIT="759ee77"
PREFIX="${BENCH_PREFIX:-agnes-bench}"
if [ "$PREFIX" = agnes-bench ]; then RUNS="$REPO/.bench-runs"; else RUNS="$REPO/.bench-runs/$PREFIX"; fi
STATE="$RUNS/instance"
UI_DIR="$RUNS/ui-engine"
AGNES_PORT="${BENCH_AGNES_PORT:-8765}"
PG_PORT="${BENCH_PG_PORT:-5435}"
GATEWAY_PORT="${BENCH_GATEWAY_PORT:-8600}"
ENGINE_PORT="${BENCH_ENGINE_PORT:-3000}"
NET="$PREFIX-kaisbx"
SIDE_MODEL="claude-haiku-5-5"

usage() {
  echo "env: BENCH_PREFIX (agnes-bench), BENCH_AGNES_PORT (8765), BENCH_PG_PORT (5435), BENCH_GATEWAY_PORT (8600), BENCH_ENGINE_PORT (3000); a second stack needs its own prefix and ports; its files then live under .bench-runs/<prefix>/ (pass --instance-dir .bench-runs/<prefix>/instance to the harness)"
  echo "usage: $0 up --key-from <file with ANTHROPIC_API_KEY=...> --ui-repo <path to keboola/ui checkout> --engine-model <model id>"
  echo "       $0 reset"
  echo "       $0 down"
  echo "       $0 status"
  exit 2
}

wait_http() {
  local url="$1" tries="${2:-60}"
  for _ in $(seq 1 "$tries"); do
    if curl -s -o /dev/null -w '%{http_code}' "$url" 2>/dev/null | grep -q 200; then return 0; fi
    sleep 5
  done
  echo "timed out waiting for $url" >&2
  return 1
}

owned_here() {
  local name="$1" target="$2" want="$3" cmd="$4" source owner
  docker ps -a --format '{{.Names}}' | grep -qx "$name" || return 0
  source=$(docker inspect "$name" \
    --format "{{range .Mounts}}{{if eq .Destination \"$target\"}}{{.Source}}{{end}}{{end}}")
  source="${source#/host_mnt}"
  [ "$source" = "$want" ] && return 0
  owner="${source%%/.bench-runs/*}"
  echo "$name belongs to another checkout (${owner:-unknown: it has no $target mount}); run $cmd from there" >&2
  return 1
}

require_own_stack() {
  owned_here "$PREFIX-pg" /run/bench/pg.secret "$STATE/pg.secret" "$1" \
    && owned_here "$PREFIX-gateway" /src "$REPO" "$1" \
    && owned_here "$PREFIX-engine" /ui "$UI_DIR" "$1" \
    || exit 1
}

instance_yaml() {
  sed "s#http://127.0.0.1:3000#http://127.0.0.1:$ENGINE_PORT#" "$REPO/scripts/bench_memory/instance.yaml" > "$1"
}

secrets() {
  mkdir -p "$STATE/data/state" "$STATE/config"
  chmod 700 "$STATE"
  umask 077
  [ -f "$STATE/jwt.secret" ] || openssl rand -hex 32 > "$STATE/jwt.secret"
  [ -f "$STATE/session.secret" ] || openssl rand -hex 32 > "$STATE/session.secret"
  [ -f "$STATE/kai_host_jwt.secret" ] || openssl rand -hex 32 > "$STATE/kai_host_jwt.secret"
  [ -f "$STATE/gateway.key" ] || echo "e2b_$(openssl rand -hex 20)" > "$STATE/gateway.key"
  [ -f "$STATE/apps_runner.token" ] || openssl rand -hex 24 > "$STATE/apps_runner.token"
  [ -f "$STATE/pg.secret" ] || openssl rand -hex 24 > "$STATE/pg.secret"
  instance_yaml "$STATE/config/instance.yaml"
  instance_yaml "$STATE/data/state/instance.yaml"
  {
    echo "DATA_DIR=$STATE/data"
    echo "SESSION_DATA_DIR=$STATE/data/user_sessions"
    echo "CONFIG_DIR=$STATE/config"
    echo "DATABASE_URL=postgresql+psycopg://bench:$(cat "$STATE/pg.secret")@127.0.0.1:$PG_PORT/agnes_bench"
    echo "JWT_SECRET_KEY=$(cat "$STATE/jwt.secret")"
    echo "SESSION_SECRET=$(cat "$STATE/session.secret")"
    echo "KAI_HOST_JWT_SECRET=$(cat "$STATE/kai_host_jwt.secret")"
    echo "AGNES_CHAT_ENABLED=true"
    echo "AGNES_CHAT_PROVIDER=kai-agent"
    echo "AGNES_MCP_INTERNAL_URL=http://127.0.0.1:$AGNES_PORT"
    grep '^ANTHROPIC_API_KEY=' "$KEY_FROM"
  } > "$STATE/agnes.env"
}

postgres() {
  if ! docker ps -a --format '{{.Names}}' | grep -qx "$PREFIX-pg"; then
    docker run -d --name $PREFIX-pg -e POSTGRES_USER=bench -e POSTGRES_PASSWORD_FILE=/run/bench/pg.secret \
      -v "$STATE/pg.secret":/run/bench/pg.secret:ro \
      -p "127.0.0.1:$PG_PORT:5432" postgres:16 >/dev/null
  fi
  docker start $PREFIX-pg >/dev/null
  for _ in $(seq 1 60); do
    docker exec $PREFIX-pg pg_isready -h 127.0.0.1 -U bench >/dev/null 2>&1 && break
    sleep 2
  done
  for db in agnes_bench kai_agent_db; do
    for _ in $(seq 1 15); do
      if docker exec $PREFIX-pg psql -U bench -tAc "SELECT 1 FROM pg_database WHERE datname='$db'" 2>/dev/null \
        | grep -q 1; then
        break
      fi
      docker exec $PREFIX-pg psql -U bench -c "CREATE DATABASE $db" >/dev/null 2>&1 || sleep 2
    done
    docker exec $PREFIX-pg psql -U bench -tAc "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1 \
      || { echo "could not create database $db; see: docker logs $PREFIX-pg" >&2; return 1; }
  done
}

sandbox_image() {
  if docker image inspect kai-sandbox:bench >/dev/null 2>&1; then return 0; fi
  local src="$REPO/.bench-runs/kai-sandbox-image"
  [ -d "$src" ] || git clone -q https://github.com/keboola/kai-sandbox-image.git "$src"
  git -C "$src" fetch -q origin
  git -C "$src" checkout -q "$SANDBOX_COMMIT"
  docker build -t kai-sandbox:bench "$src"
}

gateway() {
  docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
  docker rm -f $PREFIX-gateway >/dev/null 2>&1 || true
  umask 077
  {
    echo "APPS_RUNNER_TOKEN=$(cat "$STATE/apps_runner.token")"
    echo "KAI_SANDBOX_GATEWAY_KEY=$(cat "$STATE/gateway.key")"
  } > "$STATE/gateway.env"
  docker run -d --name $PREFIX-gateway --network "$NET" -p 127.0.0.1:$GATEWAY_PORT:8600 \
    -v /var/run/docker.sock:/var/run/docker.sock -v "$REPO":/src:ro -v $PREFIX-kaisbx-state:/data -w /src \
    -e PYTHONPATH=/src --env-file "$STATE/gateway.env" -e KAI_SANDBOX_IMAGE=kai-sandbox:bench \
    -e KAI_SANDBOX_NETWORK="$NET" -e CHAT_SANDBOX_IMAGE_PREFIX=agnes-chat-sandbox -e KAI_SANDBOX_PAUSED_MAX_AGE_S=60 \
    python:3.12-slim sh -c "pip install -q --root-user-action=ignore fastapi==0.136.3 uvicorn==0.54.0 \
      httpx==0.28.1 docker==7.2.0 cryptography==50.0.2 starlette==1.7.0 pydantic==2.13.5 PyYAML==6.0.3 \
      && exec python -m services.apps_runner" >/dev/null
  for _ in $(seq 1 40); do
    curl -s http://127.0.0.1:$GATEWAY_PORT/e2b/readyz -H @<(printf 'X-API-KEY: %s\n' "$(cat "$STATE/gateway.key")") \
      | grep -q '"ready":true' && return 0
    sleep 3
  done
  echo "sandbox gateway did not become ready; see: docker logs $PREFIX-gateway" >&2
  return 1
}

engine() {
  local ui="$UI_DIR"
  if [ ! -d "$ui" ]; then
    git -C "$UI_REPO" fetch -q origin
    git -C "$UI_REPO" worktree add -q --detach "$ui" "$UI_COMMIT"
  fi
  umask 077
  {
    echo "HOST_MODULE=jwt"
    echo "PORT=3000"
    echo "POSTGRES_URL=postgresql://bench:$(cat "$STATE/pg.secret")@host.docker.internal:$PG_PORT/kai_agent_db"
    echo "HOST_JWT_ISSUER=agnes"
    echo "HOST_JWT_AUDIENCE=kai-agent"
    echo "HOST_AGENT_IDENTITY=Agnes memory bench"
    echo "HOST_BROKER_TICKET_URL=http://host.docker.internal:$AGNES_PORT/api/kai/tickets"
    echo "HOST_WORKSPACE_URL=http://host.docker.internal:$AGNES_PORT/api/kai/workspace"
    echo "HOST_BROKER_LLM_URL=http://host.docker.internal:$AGNES_PORT/api/broker/anthropic"
    echo "HOST_BROKER_MCP_URL=http://host.docker.internal:$AGNES_PORT/api/kai/mcp"
    echo "CLOUD_LLM_PROVIDER=anthropic"
    echo "ANTHROPIC_UPSTREAM_URL=https://api.anthropic.com"
    echo "SANDBOX_BACKEND_DEFAULT=keboola"
    echo "SANDBOX_KEBOOLA_API_URL=http://$PREFIX-gateway:8600/e2b"
    echo "SANDBOX_KEBOOLA_SANDBOX_URL=http://$PREFIX-gateway:8600/e2b"
    echo "SANDBOX_KEBOOLA_TEMPLATE=kai"
    echo "LLM_MODEL_NAME=$ENGINE_MODEL"
    echo "TITLE_MODEL_NAME=$SIDE_MODEL"
    echo "SUGGESTIONS_MODEL_NAME=$SIDE_MODEL"
    echo "RATE_LIMIT_ENABLED=false"
    echo "SANDBOX_KEBOOLA_API_KEY=$(cat "$STATE/gateway.key")"
    echo "HOST_JWT_SECRET=$(cat "$STATE/kai_host_jwt.secret")"
    sed -n 's/^ANTHROPIC_API_KEY=/ANTHROPIC_UPSTREAM_API_KEY=/p' "$KEY_FROM"
  } > "$ui/apps/kai-agent/.env.agnes"
  printf '%s\n' "$ENGINE_MODEL" > "$STATE/engine.model"
  docker rm -f $PREFIX-engine >/dev/null 2>&1 || true
  docker run -d --name $PREFIX-engine --network "$NET" -p 127.0.0.1:$ENGINE_PORT:3000 \
    -v "$ui":/ui -v "$PREFIX-pnpm-store":/pnpm-store -w /ui \
    -e COREPACK_ENABLE_DOWNLOAD_PROMPT=0 -e CI=true node:24-trixie sh -c "corepack enable \
      && pnpm config set store-dir /pnpm-store \
      && pnpm install --frozen-lockfile --filter '@keboola/kai-agent...' \
      && pnpm exec turbo run build --filter='@keboola/kai-agent^...' \
      && cd apps/kai-agent && node --import tsx --env-file=.env.agnes src/db/migrate.ts \
      && exec pnpm exec tsx --env-file=.env.agnes src/index.ts" >/dev/null
  wait_http http://127.0.0.1:$ENGINE_PORT/health 120
}

stop_agnes() {
  if [ -f "$STATE/agnes.pid" ]; then kill "$(cat "$STATE/agnes.pid")" 2>/dev/null || true; rm -f "$STATE/agnes.pid"; fi
  pkill -f "uvicorn app.main:app --env-file $STATE/agnes.env" 2>/dev/null || true
  sleep 2
}

agnes() {
  stop_agnes
  if lsof -nP -iTCP:"$AGNES_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "port $AGNES_PORT is already in use; stop whatever holds it first" >&2
    return 1
  fi
  (cd "$REPO" && set -a && . "$STATE/agnes.env" && set +a && .venv/bin/alembic upgrade heads >"$STATE/alembic.log" 2>&1)
  pushd "$REPO" >/dev/null
  nohup .venv/bin/uvicorn app.main:app --env-file "$STATE/agnes.env" --host 127.0.0.1 \
    --port "$AGNES_PORT" >"$STATE/agnes.log" 2>&1 &
  echo $! >"$STATE/agnes.pid"
  popd >/dev/null
  wait_http "http://127.0.0.1:$AGNES_PORT/api/version" 40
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
  echo "admin ready; bench users are provisioned by the first ingest"
}

status() {
  docker ps --filter "name=^$PREFIX-" --format '{{.Names}}\t{{.Status}}'
  curl -s -o /dev/null -w "agnes  %{http_code}\n" "http://127.0.0.1:$AGNES_PORT/api/version" || true
  curl -s -o /dev/null -w "engine %{http_code}\n" http://127.0.0.1:$ENGINE_PORT/health || true
}

reset() {
  stop_agnes
  docker exec $PREFIX-pg psql -U bench -c "DROP DATABASE IF EXISTS agnes_bench WITH (FORCE)" >/dev/null
  docker exec $PREFIX-pg psql -U bench -c "CREATE DATABASE agnes_bench" >/dev/null
  rm -rf "$STATE/data" "$STATE/pat" "$STATE/users.json" "$STATE/cbb_people.json"
  mkdir -p "$STATE/data/state"
  instance_yaml "$STATE/data/state/instance.yaml"
  agnes
  bootstrap
  status
}

down() {
  stop_agnes
  for id in $(docker ps -aq --filter "network=$NET"); do docker rm -f "$id" >/dev/null; done
  docker rm -f $PREFIX-engine $PREFIX-gateway $PREFIX-pg >/dev/null 2>&1 || true
  docker network rm "$NET" >/dev/null 2>&1 || true
  docker volume rm $PREFIX-kaisbx-state >/dev/null 2>&1 || true
  rm -rf "$STATE"
  echo "stopped; the kai-sandbox:bench image, the $PREFIX-pnpm-store volume and $UI_DIR are kept"
}

cmd="${1:-}"
shift || true
KEY_FROM=""
ENGINE_MODEL=""
UI_REPO=""
while [ $# -gt 0 ]; do
  case "$1" in
    --key-from) KEY_FROM="$2"; shift 2 ;;
    --ui-repo) UI_REPO="$2"; shift 2 ;;
    --engine-model) ENGINE_MODEL="$2"; shift 2 ;;
    *) usage ;;
  esac
done

case "$cmd" in
  up)
    [ -n "$KEY_FROM" ] && [ -f "$KEY_FROM" ] && grep -q '^ANTHROPIC_API_KEY=' "$KEY_FROM" || usage
    [ -n "$UI_REPO" ] && [ -d "$UI_REPO/.git" ] || [ -f "$UI_REPO/.git" ] || usage
    [ -n "$ENGINE_MODEL" ] || usage
    require_own_stack up
    secrets
    postgres
    sandbox_image
    gateway
    agnes
    engine
    bootstrap
    status
    ;;
  reset) require_own_stack reset; reset ;;
  down) require_own_stack down; down ;;
  status) status ;;
  *) usage ;;
esac
