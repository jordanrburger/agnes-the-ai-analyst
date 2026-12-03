#!/usr/bin/env bash
set -euo pipefail

CHECKOUT="$(cd "$(dirname "$0")/../../../.." && pwd -P)"
KEY="$(printf '%s' "$CHECKOUT" | cksum | cut -d' ' -f1)"
DERIVED=$((9110 + KEY % 80 * 10))
TMP_ROOT="${TMPDIR:-/tmp}"
RECORD="${TMP_ROOT%/}/agnes-verify-checkouts/$KEY.port"

case "${1:-}" in
  --derived) echo "$DERIVED"; exit 0 ;;
  --record-file) echo "$RECORD"; exit 0 ;;
  "") ;;
  *) echo "usage: port.sh [--derived|--record-file]" >&2; exit 2 ;;
esac

is_port() { [[ "$1" =~ ^[0-9]{4,5}$ ]] && (($1 >= 1024 && $1 <= 19535)); }
REQUESTED="${AGNES_VERIFY_PORT:-}"
RECORDED=""
if [[ -f "$RECORD" && ! -L "$RECORD" && -O "$RECORD" ]]; then RECORDED="$(head -c 16 "$RECORD" | tr -d '[:space:]')"; fi
if [[ "$REQUESTED" == auto ]]; then
  echo "$DERIVED"
elif [[ -n "$REQUESTED" ]]; then
  is_port "$REQUESTED" || { echo "port.sh: AGNES_VERIFY_PORT must be auto or a port between 1024 and 19535, not '$REQUESTED'" >&2; exit 2; }
  echo "$REQUESTED"
elif is_port "$RECORDED"; then
  echo "$RECORDED"
else
  echo 9100
fi
