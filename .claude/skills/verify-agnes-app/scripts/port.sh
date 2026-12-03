#!/usr/bin/env bash
set -euo pipefail

CHECKOUT="$(cd "$(dirname "$0")/../../../.." && pwd -P)"
KEY="$(printf '%s' "$CHECKOUT" | cksum | cut -d' ' -f1)"
DERIVED=$((9110 + KEY % 80 * 10))
TMP_ROOT="${TMPDIR:-/tmp}"
RECORD="${TMP_ROOT%/}/agnes-verify-checkouts/$KEY.port"
RUN_RECORD="${RECORD%.port}.run"
AUTO_RECORD="${RECORD%.port}.auto"

is_port() { [[ "$1" =~ ^[0-9]{4,5}$ ]] && (($1 >= 1024 && $1 <= 19535)); }
own_file() { [[ -f "$1" && ! -L "$1" && -O "$1" ]]; }
RECORDED=""
if own_file "$RECORD"; then RECORDED="$(head -c 16 "$RECORD" | tr -d '[:space:]')"; fi
is_port "$RECORDED" || RECORDED=""
AUTO_PORT=""
AUTO_DIR=""
if own_file "$AUTO_RECORD"; then
  AUTO_PORT="$(sed -n 1p "$AUTO_RECORD" | tr -d '[:space:]')"
  AUTO_DIR="$(sed -n 2p "$AUTO_RECORD")"
fi
is_port "$AUTO_PORT" && [[ -n "$AUTO_DIR" ]] || { AUTO_PORT=""; AUTO_DIR=""; }
AUTO_MODE=""
[[ -z "$AUTO_DIR" ]] || AUTO_MODE="$(cat "$AUTO_DIR/launch-mode" 2>/dev/null || true)"

case "${1:-}" in
  --derived) echo "$DERIVED"; exit 0 ;;
  --record-file) echo "$RECORD"; exit 0 ;;
  --run-record-file) echo "$RUN_RECORD"; exit 0 ;;
  --auto-record-file) echo "$AUTO_RECORD"; exit 0 ;;
  --auto)
    [[ -n "$AUTO_PORT" ]] || { echo "port.sh: no AGNES_VERIFY_PORT=auto launch is recorded for $CHECKOUT" >&2; exit 1; }
    [[ "$AUTO_MODE" == auto ]] || { echo "port.sh: the auto launch recorded on port $AUTO_PORT is gone: $AUTO_DIR holds ${AUTO_MODE:-no} launch, not an auto one" >&2; exit 1; }
    echo "$AUTO_PORT"
    echo "$AUTO_DIR"
    exit 0
    ;;
  --launched)
    [[ -n "$RECORDED" ]] || exit 1
    RUN_DIR=""
    if own_file "$RUN_RECORD"; then RUN_DIR="$(head -n 1 "$RUN_RECORD")"; fi
    echo "$RECORDED"
    echo "${RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$RECORDED}"
    exit 0
    ;;
  "") ;;
  *) echo "usage: port.sh [--derived|--record-file|--run-record-file|--auto-record-file|--launched|--auto]" >&2; exit 2 ;;
esac

REQUESTED="${AGNES_VERIFY_PORT:-}"
if [[ "$REQUESTED" == auto ]]; then
  if [[ -n "$AUTO_PORT" && ( -z "$AUTO_MODE" || "$AUTO_MODE" == auto ) ]]; then echo "$AUTO_PORT"; else echo "$DERIVED"; fi
elif [[ -n "$REQUESTED" ]]; then
  is_port "$REQUESTED" || { echo "port.sh: AGNES_VERIFY_PORT must be auto or a port between 1024 and 19535, not '$REQUESTED'" >&2; exit 2; }
  echo "$REQUESTED"
elif [[ -n "$RECORDED" ]]; then
  echo "$RECORDED"
else
  echo 9100
fi
