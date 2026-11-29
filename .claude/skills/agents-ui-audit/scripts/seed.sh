#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../../../.." && pwd)"
VERIFY="$ROOT/.claude/skills/verify-agnes-app/scripts"
PORT="$("$VERIFY/port.sh")"
PG_PORT="${AGNES_VERIFY_PG_PORT:-$((PORT + 46000))}"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
STATE="${RUN_DIR%/}/state"

if [[ "$(cat "$STATE/auth.mode" 2>/dev/null || echo dev)" != dev ]]; then
  echo "seed: the instance on $PORT is not in dev auth mode; seed a LOCAL_DEV_MODE launch" >&2
  exit 1
fi
curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null || {
  echo "seed: nothing answers on $PORT; launch verify-agnes-app first" >&2
  exit 1
}

export AGNES_VERIFY_PORT="$PORT"
export DATA_DIR="$STATE/data" SESSION_DATA_DIR="$STATE/data/user_sessions" STATE_DIR="$STATE/data/state" CONFIG_DIR="$STATE/config"
export DATABASE_URL="postgresql+psycopg://agnes@127.0.0.1:$PG_PORT/agnes" TESTING=1 DEBUG=0 AGNES_CHAT_ENABLED=true LOCAL_DEV_MODE=1
cd "$ROOT"
PYTHONPATH="$ROOT" exec "$ROOT/.venv/bin/python" "$HERE/seed_agents.py" "$@"
