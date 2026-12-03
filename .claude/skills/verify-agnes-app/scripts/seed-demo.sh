#!/usr/bin/env bash
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPTS/../../../.." && pwd -P)"
PORT="$("$SCRIPTS/port.sh")"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="$("$SCRIPTS/port.sh" --run-dir)"
export AGNES_VERIFY_PORT="$PORT" AGNES_VERIFY_RUN_DIR="$RUN_DIR"
STATE="$RUN_DIR/state"

case "${1:-}" in
  -h|--help)
    cat <<'USAGE'
usage: seed-demo.sh                        fill this checkout's instance with the demo world (idempotent)
       seed-demo.sh --many artifacts|agents|inbox  add the many-items state for one journey
       seed-demo.sh --remove-many artifacts|agents|inbox remove what --many added
       seed-demo.sh --fingerprint                  row counts of every app-state table, as JSON
USAGE
    exit 0 ;;
esac

[[ -f "$RUN_DIR/env" ]] || { echo "seed-demo: no instance for this checkout ($RUN_DIR/env missing); run launch.sh first" >&2; exit 1; }
[[ "$("$SCRIPTS/owner.sh" "$RUN_DIR")" == "$ROOT" ]] || { echo "seed-demo: $RUN_DIR was not launched from $ROOT; nothing seeded" >&2; exit 1; }
"$SCRIPTS/doctor.sh" >/dev/null || { "$SCRIPTS/doctor.sh" >&2; exit 1; }
AUTH="$(sed -n 's/^AGNES_VERIFY_AUTH=//p' "$RUN_DIR/env")"
PG_PORT="$(sed -n 's/^AGNES_VERIFY_PG_PORT=//p' "$RUN_DIR/env")"
DEAD_PROXY="http://127.0.0.1:9"
LOCAL_HOSTS="localhost,127.0.0.1,::1,.localhost"
DEV=()
[[ "$AUTH" == real ]] || DEV=("LOCAL_DEV_MODE=1")

exec env -i \
  PATH="$PATH" HOME="${HOME:-/tmp}" TMPDIR="$TMP_ROOT" LANG="${LANG:-C.UTF-8}" \
  AGNES_SERVER="http://127.0.0.1:$PORT" AGNES_VERIFY_STATE="$STATE" AGNES_VERIFY_AUTH="${AUTH:-dev}" \
  DATA_DIR="$STATE/data" SESSION_DATA_DIR="$STATE/data/user_sessions" STATE_DIR="$STATE/data/state" \
  CONFIG_DIR="$STATE/config" DATABASE_URL="postgresql+psycopg://agnes@127.0.0.1:$PG_PORT/agnes" \
  AGNES_MCP_INTERNAL_URL="http://127.0.0.1:$PORT" TESTING=1 DEBUG=0 ${DEV[@]+"${DEV[@]}"} \
  PYTHONPATH="$SCRIPTS/offline:$SCRIPTS/demo:$ROOT" \
  AGNES_VERIFY_OFFLINE_LOG="$RUN_DIR/offline.log" \
  HTTP_PROXY="$DEAD_PROXY" HTTPS_PROXY="$DEAD_PROXY" ALL_PROXY="$DEAD_PROXY" \
  http_proxy="$DEAD_PROXY" https_proxy="$DEAD_PROXY" all_proxy="$DEAD_PROXY" \
  NO_PROXY="$LOCAL_HOSTS" no_proxy="$LOCAL_HOSTS" \
  "$ROOT/.venv/bin/python" "$SCRIPTS/demo/seed_demo.py" "$@"
