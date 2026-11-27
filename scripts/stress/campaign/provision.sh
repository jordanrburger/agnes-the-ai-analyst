#!/bin/bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
MODE=${1:?usage: provision.sh create | deactivate | purge}
BASE="https://$STRESS_TARGET_HOST"
copy_admin_token() {
  local tmp
  tmp=$(mktemp)
  chmod 600 "$tmp"
  tg "sudo cat $(printf '%q' "$STRESS_TARGET_STATE_DIR")/admin.jwt" > "$tmp"
  if [ "$(wc -c < "$tmp")" -le 100 ]; then rm -f "$tmp"; echo "no admin token on the target; run prepare.sh" >&2; exit 1; fi
  lg "umask 077; mkdir -p $REMOTE; cat > $REMOTE/admin.jwt" < "$tmp"
  rm -f "$tmp"
}
case "$MODE" in
  create)
    : "${STRESS_TELEMETRY_IDENTITIES:?STRESS_TELEMETRY_IDENTITIES is not set}"
    : "${STRESS_PAT_IDENTITIES:?STRESS_PAT_IDENTITIES is not set}"
    copy_admin_token
    lg "cd $REMOTE && .venv/bin/python provision.py create --base-url $BASE --admin-token-file admin.jwt --identity-kind user --token-kind telemetry --count $STRESS_TELEMETRY_IDENTITIES --prefix stresstele --group stresstele --state telemetry.json 2>&1 | tail -2"
    lg "cd $REMOTE && .venv/bin/python provision.py create --base-url $BASE --admin-token-file admin.jwt --count $STRESS_PAT_IDENTITIES --prefix stresspat --group stresspat --state pats.json 2>&1 | tail -2"
    ;;
  deactivate)
    copy_admin_token
    lg "cd $REMOTE && for s in telemetry.json pats.json; do [ -f \$s ] && .venv/bin/python provision.py teardown --base-url $BASE --admin-token-file admin.jwt --state \$s 2>&1 | tail -2; done; true"
    ;;
  purge)
    copy_admin_token
    lg "cd $REMOTE && for s in telemetry.json pats.json; do [ -f \$s ] && .venv/bin/python provision.py teardown --base-url $BASE --admin-token-file admin.jwt --state \$s --purge-identities --purge-group --delete-state 2>&1 | tail -2; done; rm -f admin.jwt"
    ;;
  *)
    echo "unknown mode $MODE" >&2
    exit 1
    ;;
esac
