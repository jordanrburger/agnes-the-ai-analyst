#!/bin/bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
MODE=${1:?usage: provision.sh create | deactivate | purge}
BASE="https://$STRESS_TARGET_HOST"
TMP_TOKEN=""
cleanup() {
  [ -n "$TMP_TOKEN" ] && rm -f "$TMP_TOKEN"
  lg "rm -f $REMOTE/admin.jwt" >/dev/null 2>&1 || true
}
trap cleanup EXIT
copy_admin_token() {
  TMP_TOKEN=$(mktemp)
  chmod 600 "$TMP_TOKEN"
  tg "sudo cat $STATE_DIR/admin.jwt" > "$TMP_TOKEN"
  [ "$(wc -c < "$TMP_TOKEN")" -gt 100 ] || { echo "no admin token on the target; run prepare.sh" >&2; exit 1; }
  lg "umask 077; mkdir -p $REMOTE && rm -f $REMOTE/admin.jwt && cat > $REMOTE/admin.jwt" < "$TMP_TOKEN"
  rm -f "$TMP_TOKEN"
  TMP_TOKEN=""
}
provision() { lg "cd $REMOTE && .venv/bin/python provision.py $* --base-url $BASE --admin-token-file admin.jwt"; }
teardown_both() {
  local failed=0
  provision teardown --state telemetry.json --prefix stresstele "$@" || failed=1
  provision teardown --state pats.json --prefix stresspat "$@" || failed=1
  return "$failed"
}
case "$MODE" in
  create)
    : "${STRESS_TELEMETRY_IDENTITIES:?STRESS_TELEMETRY_IDENTITIES is not set}"
    : "${STRESS_PAT_IDENTITIES:?STRESS_PAT_IDENTITIES is not set}"
    copy_admin_token
    provision create --identity-kind user --token-kind telemetry --count "$STRESS_TELEMETRY_IDENTITIES" --prefix stresstele --group stresstele --state telemetry.json
    provision create --count "$STRESS_PAT_IDENTITIES" --prefix stresspat --group stresspat --state pats.json
    ;;
  deactivate)
    copy_admin_token
    teardown_both
    ;;
  purge)
    copy_admin_token
    teardown_both --purge-identities --purge-group --delete-state
    ;;
  *)
    echo "unknown mode $MODE" >&2
    exit 1
    ;;
esac
