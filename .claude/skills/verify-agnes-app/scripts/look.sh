#!/usr/bin/env bash
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPTS/../../../.." && pwd -P)"
PORT="$("$SCRIPTS/port.sh")"
TMP_ROOT="${TMPDIR:-/tmp}"
RUN_DIR="${AGNES_VERIFY_RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$PORT}"
RUN_DIR="${RUN_DIR%/}"
PYTHON="$ROOT/.venv/bin/python"

[[ -x "$PYTHON" ]] || { echo "look: FAILED $PYTHON is missing; start the instance with launch.sh first, it creates the Python environment" >&2; exit 1; }
if [[ "${1:-}" == --selftest ]]; then exec "$PYTHON" -I "$SCRIPTS/look.py" "$@"; fi
DOCTOR="$("$SCRIPTS/doctor.sh" 2>&1)" || { echo "look: FAILED the instance on port $PORT is not ready: $(head -1 <<<"$DOCTOR")" >&2; exit 1; }
AUTH="$(sed -n 's/^AGNES_VERIFY_AUTH=//p' "$RUN_DIR/env" 2>/dev/null)"

exec "$PYTHON" -I "$SCRIPTS/look.py" --base-url "http://127.0.0.1:$PORT" --run-dir "$RUN_DIR" --auth "${AUTH:-dev}" "$@"
