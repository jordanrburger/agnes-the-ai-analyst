#!/usr/bin/env bash
set -euo pipefail

REQUESTED="${AGNES_VERIFY_PORT:-9100}"
if [[ "$REQUESTED" == auto ]]; then
  CHECKOUT="$(cd "$(dirname "$0")/../../../.." && pwd -P)"
  echo $((9110 + $(printf '%s' "$CHECKOUT" | cksum | cut -d' ' -f1) % 80 * 10))
else
  echo "$REQUESTED"
fi
