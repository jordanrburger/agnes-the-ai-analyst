#!/bin/bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
MODE=${1:?usage: provision.sh create | deactivate | purge}
BASE="https://$STRESS_TARGET_HOST"
TMP_TOKEN=""
REMOTE_TOKEN=""
cleanup() {
  local status=$?
  [ -n "$TMP_TOKEN" ] && rm -f "$TMP_TOKEN"
  if [ -n "$REMOTE_TOKEN" ] && ! lg "rm -f $REMOTE_TOKEN"; then
    echo "could not delete the admin token copy $REMOTE_TOKEN on the generator; delete it by hand" >&2
    status=1
  fi
  exit "$status"
}
trap cleanup EXIT
copy_admin_token() {
  target_sudo check_host.sh "$STRESS_TARGET_HOST"
  TMP_TOKEN=$(mktemp)
  chmod 600 "$TMP_TOKEN"
  tg "sudo cat $STATE_DIR/admin.jwt" > "$TMP_TOKEN"
  [ "$(wc -c < "$TMP_TOKEN")" -gt 100 ] || { echo "no admin token on the target; run prepare.sh" >&2; exit 1; }
  REMOTE_TOKEN=$(lg "umask 077; mkdir -p $REMOTE && mktemp $REMOTE/admin.XXXXXXXX")
  [[ "$REMOTE_TOKEN" =~ ^/[A-Za-z0-9._/-]+$ ]] || { echo "unexpected temporary path on the generator" >&2; REMOTE_TOKEN=""; exit 1; }
  lg "cat > $REMOTE_TOKEN" < "$TMP_TOKEN"
  rm -f "$TMP_TOKEN"
  TMP_TOKEN=""
}
provision() { lg "cd $REMOTE && .venv/bin/python provision.py $* --base-url $BASE --admin-token-file $REMOTE_TOKEN"; }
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
