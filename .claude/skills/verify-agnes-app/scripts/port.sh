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
refuse() { echo "port.sh: $*" >&2; exit 1; }

RECORDED=""
if own_file "$RECORD"; then RECORDED="$(head -c 16 "$RECORD" | tr -d '[:space:]')"; fi
is_port "$RECORDED" || RECORDED=""
RECORDED_DIR=""
if [[ -n "$RECORDED" ]] && own_file "$RUN_RECORD"; then RECORDED_DIR="$(head -n 1 "$RUN_RECORD")"; fi
[[ -z "$RECORDED" ]] || RECORDED_DIR="${RECORDED_DIR:-${TMP_ROOT%/}/agnes-verify-$RECORDED}"
AUTO_PORT=""
AUTO_DIR=""
if own_file "$AUTO_RECORD"; then
  AUTO_PORT="$(sed -n 1p "$AUTO_RECORD" | tr -d '[:space:]')"
  AUTO_DIR="$(sed -n 2p "$AUTO_RECORD")"
fi
is_port "$AUTO_PORT" && [[ -n "$AUTO_DIR" ]] || { AUTO_PORT=""; AUTO_DIR=""; }
AUTO_MODE=""
[[ -z "$AUTO_DIR" ]] || AUTO_MODE="$(cat "$AUTO_DIR/launch-mode" 2>/dev/null || true)"

auto_target() {
  [[ -n "$AUTO_PORT" ]] || refuse "no AGNES_VERIFY_PORT=auto launch is recorded for $CHECKOUT; start one with AGNES_VERIFY_PORT=auto start.sh, or name the instance with AGNES_VERIFY_PORT=<port>"
  [[ "$AUTO_MODE" == auto ]] || refuse "the auto launch recorded on port $AUTO_PORT is gone: $AUTO_DIR holds ${AUTO_MODE:-no} launch, not an auto one; start one with AGNES_VERIFY_PORT=auto start.sh, or name the instance with AGNES_VERIFY_PORT=<port>"
  printf '%s\n%s\n' "$AUTO_PORT" "$AUTO_DIR"
}
launched_target() {
  [[ -n "$RECORDED" ]] || refuse "no launch is recorded for $CHECKOUT; start one with start.sh, or name the instance with AGNES_VERIFY_PORT=<port>"
  printf '%s\n%s\n' "$RECORDED" "$RECORDED_DIR"
}
target() {
  local requested="${AGNES_VERIFY_PORT:-}" found explicit="${AGNES_VERIFY_RUN_DIR:-}"
  if [[ "$requested" == auto ]]; then
    found="$(auto_target)" || exit 1
  elif [[ -n "$requested" ]]; then
    is_port "$requested" || { echo "port.sh: AGNES_VERIFY_PORT must be auto or a port between 1024 and 19535, not '$requested'" >&2; exit 2; }
    found="$(printf '%s\n%s\n' "$requested" "${explicit:-${TMP_ROOT%/}/agnes-verify-$requested}")"
  else
    found="$(launched_target)" || exit 1
  fi
  if [[ -n "$explicit" && "${explicit%/}" != "$(sed -n 2p <<<"$found" | sed 's#/*$##')" ]]; then
    refuse "AGNES_VERIFY_RUN_DIR=$explicit is not the run dir of the instance AGNES_VERIFY_PORT=${requested:-<unset>} names ($(sed -n 2p <<<"$found")); set both or neither"
  fi
  echo "$found"
}

case "${1:-}" in
  --derived) echo "$DERIVED" ;;
  --record-file) echo "$RECORD" ;;
  --run-record-file) echo "$RUN_RECORD" ;;
  --auto-record-file) echo "$AUTO_RECORD" ;;
  --launched) launched_target ;;
  --auto) auto_target ;;
  --run-dir) TARGET="$(target)" || exit $?; sed -n 2p <<<"$TARGET" | sed 's#/*$##' ;;
  "") TARGET="$(target)" || exit $?; sed -n 1p <<<"$TARGET" ;;
  *) echo "usage: port.sh [--run-dir|--derived|--record-file|--run-record-file|--auto-record-file|--launched|--auto]" >&2; exit 2 ;;
esac
