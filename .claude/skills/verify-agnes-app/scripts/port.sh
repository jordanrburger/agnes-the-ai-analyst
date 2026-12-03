#!/usr/bin/env bash
set -euo pipefail

CHECKOUT="$(cd "$(dirname "$0")/../../../.." && pwd -P)"
KEY="$(printf '%s' "$CHECKOUT" | cksum | cut -d' ' -f1)"
DERIVED=$((9110 + KEY % 80 * 10))
TMP_ROOT="${TMPDIR:-/tmp}"
RECORD="${TMP_ROOT%/}/agnes-verify-checkouts/$KEY.port"
RUN_RECORD="${RECORD%.port}.run"

is_port() { [[ "$1" =~ ^[0-9]{4,5}$ ]] && (($1 >= 1024 && $1 <= 19535)); }
own_file() { [[ -f "$1" && ! -L "$1" && -O "$1" ]]; }
RECORDED=""
if own_file "$RECORD"; then RECORDED="$(head -c 16 "$RECORD" | tr -d '[:space:]')"; fi
is_port "$RECORDED" || RECORDED=""

case "${1:-}" in
  --derived) echo "$DERIVED"; exit 0 ;;
  --record-file) echo "$RECORD"; exit 0 ;;
  --run-record-file) echo "$RUN_RECORD"; exit 0 ;;
  --launched)
    [[ -n "$RECORDED" ]] || exit 1
    RUN_DIR=""
    if own_file "$RUN_RECORD"; then RUN_DIR="$(head -n 1 "$RUN_RECORD")"; fi
    echo "$RECORDED"
    echo "${RUN_DIR:-${TMP_ROOT%/}/agnes-verify-$RECORDED}"
    exit 0
    ;;
  "") ;;
  *) echo "usage: port.sh [--derived|--record-file|--run-record-file|--launched]" >&2; exit 2 ;;
esac

REQUESTED="${AGNES_VERIFY_PORT:-}"
if [[ "$REQUESTED" == auto ]]; then
  if [[ -n "$RECORDED" && "$RECORDED" != 9100 ]]; then echo "$RECORDED"; else echo "$DERIVED"; fi
elif [[ -n "$REQUESTED" ]]; then
  is_port "$REQUESTED" || { echo "port.sh: AGNES_VERIFY_PORT must be auto or a port between 1024 and 19535, not '$REQUESTED'" >&2; exit 2; }
  echo "$REQUESTED"
elif [[ -n "$RECORDED" ]]; then
  echo "$RECORDED"
else
  echo 9100
fi
