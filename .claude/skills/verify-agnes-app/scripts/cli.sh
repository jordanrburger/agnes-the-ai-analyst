#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../../../.." && pwd -P)"
PORT="$("$(dirname "$0")/port.sh")"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"
BASE="http://127.0.0.1:$PORT"
CLI_HOME="$RUN_DIR/state/cli-home"
TOKEN_FILE="$RUN_DIR/state/cli.token"

"$(dirname "$0")/doctor.sh" >/dev/null || { "$(dirname "$0")/doctor.sh" >&2; exit 1; }
mkdir -p "$CLI_HOME"
if [[ ! -s "$TOKEN_FILE" ]] && ! grep -qx 'AGNES_VERIFY_AUTH=real' "$RUN_DIR/env"; then
  ( umask 077
    curl -sf -X POST "$BASE/auth/tokens" -H 'Content-Type: application/json' -d '{"name":"verify-agnes-app"}' \
      | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])' >"$TOKEN_FILE" )
fi

cd "$CLI_HOME"
HOME="$CLI_HOME" AGNES_CONFIG_DIR="$CLI_HOME/.config/agnes" AGNES_SERVER="$BASE" \
  AGNES_TOKEN="$(cat "$TOKEN_FILE")" PYTHONPATH="$ROOT" \
  exec "$ROOT/.venv/bin/python" -m cli.main "$@"
