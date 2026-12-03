#!/usr/bin/env bash
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPTS/../../../.." && pwd -P)"
PORT="$("$SCRIPTS/port.sh")"
RUN_DIR="$("$SCRIPTS/port.sh" --run-dir)"
export AGNES_VERIFY_PORT="$PORT" AGNES_VERIFY_RUN_DIR="$RUN_DIR"
MODE="$(cat "$RUN_DIR/launch-mode" 2>/dev/null || true)"
[[ "$MODE" =~ ^(auto|pinned|free)$ ]] || MODE=pinned

OWNER="$("$SCRIPTS/owner.sh" "$RUN_DIR")"
[[ -z "$OWNER" || "$OWNER" == "$ROOT" ]] || { echo "reset-demo: $RUN_DIR belongs to $OWNER, not to this checkout; nothing reset" >&2; exit 1; }
AUTH="$(sed -n 's/^AGNES_VERIFY_AUTH=//p' "$RUN_DIR/env" 2>/dev/null || true)"
export AGNES_VERIFY_AUTH="${AGNES_VERIFY_AUTH:-${AUTH:-dev}}"

LAUNCH="$(cat "$RUN_DIR/launch.pid" 2>/dev/null || true)"
if [[ -n "$LAUNCH" && "$OWNER" == "$ROOT" ]] && ps -p "$LAUNCH" -o command= 2>/dev/null | grep -Eq 'launch\.sh'; then
  echo "reset-demo: stopping the launch $LAUNCH of this checkout"
  kill "$LAUNCH"
  for _ in $(seq 1 40); do kill -0 "$LAUNCH" 2>/dev/null || break; sleep 0.5; done
  kill -0 "$LAUNCH" 2>/dev/null && { echo "reset-demo: launch $LAUNCH did not stop within 20 s; nothing reset" >&2; exit 1; }
fi
for attempt in $(seq 1 10); do
  "$SCRIPTS/cleanup.sh" && break
  [[ "$attempt" -lt 10 ]] || { echo "reset-demo: cleanup kept refusing; nothing launched" >&2; exit 1; }
  sleep 1
done
echo "reset-demo: state removed; launching a fresh instance with the demo world"
AGNES_VERIFY_SEED=1 AGNES_VERIFY_LAUNCH_MODE="$MODE" exec "$SCRIPTS/launch.sh"
