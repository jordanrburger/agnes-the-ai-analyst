#!/usr/bin/env bash
set -euo pipefail

RUN_DIR="${1:?usage: owner.sh <run dir>}"
RUN_DIR="${RUN_DIR%/}"
RECORDED="$(cat "$RUN_DIR/owner" 2>/dev/null || true)"
[[ -n "$RECORDED" ]] || exit 0
PHYSICAL="$(cd "$RECORDED" 2>/dev/null && pwd -P || true)"
if [[ -z "$PHYSICAL" || "$PHYSICAL" == "$RECORDED" ]]; then
  echo "$RECORDED"
  exit 0
fi
TMP_ROOT="${TMPDIR:-/tmp}"
KEY="$(printf '%s' "$PHYSICAL" | cksum | cut -d' ' -f1)"
RECORD="${TMP_ROOT%/}/agnes-verify-checkouts/$KEY.port"
PORT="${RUN_DIR##*-}"
if [[ -f "$RECORD" && ! -L "$RECORD" && "$(head -c 16 "$RECORD" | tr -d '[:space:]')" == "$PORT" ]]; then
  echo "$PHYSICAL"
else
  echo "$RECORDED"
fi
