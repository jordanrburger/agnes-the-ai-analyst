#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
: "${MODEL:?set MODEL}"
: "${ROLE:?set ROLE}"
SP="${SP:-$(cd "$SCRIPTS_DIR/../../sharepoint-test-tenant/scripts" && pwd)}"
export MODEL ROLE PBI_HOME DOMAIN
GROUP="${GROUP:-}"
GUEST_EMAIL="${GUEST_EMAIL:-}"
GUEST_NAME="${GUEST_NAME:-temp-guest}"
GUEST_FILE="$PBI_HOME/temp-guest-$GUEST_NAME.json"
LOG="$PBI_HOME/TENANT_CHANGES.md"
WHY="${WHY:-temporary role members}"

log() {
  printf '| %s UTC | %s | %s | %s |\n' "$(date -u '+%Y-%m-%d %H:%M')" "$1" "$WHY" "$2" >>"$LOG"
}

members_json() {
  python3 - "$GROUP" "$GUEST_EMAIL" "$GUEST_NAME" <<'PY'
import json, sys
group, email, name = sys.argv[1:]
out = [{"query": group, "label": group}] if group else []
if email:
    out.append({"query": email, "label": name})
print(json.dumps(out))
PY
}

ui() {
  ACTION="$1" MEMBERS="$(members_json)" timeout 300 .venv/bin/python "$SP/cdp.py" <"$SCRIPTS_DIR/role-member.cdp"
}

members() {
  timeout 300 .venv/bin/python "$SCRIPTS_DIR/role_members.py" "$MODEL" "$ROLE"
}

who="${GROUP:+group $GROUP}${GROUP:+${GUEST_EMAIL:+ and }}${GUEST_EMAIL:+guest $GUEST_NAME}"

case "${1:-}" in
  add)
    if [[ -n "$GUEST_EMAIL" ]]; then
      require_tenant
      .venv/bin/python "$SCRIPTS_DIR/guest.py" invite "$GUEST_FILE" "$GUEST_EMAIL" "$GUEST_NAME"
      log "Guest $GUEST_NAME invited without an invitation e-mail, object id in $(basename "$GUEST_FILE")" "temp-members.sh remove"
    fi
    require_tenant
    ui add
    log "Role $ROLE of $MODEL: added $who in the Security UI" "temp-members.sh remove"
    members
    ;;
  remove)
    require_tenant
    ui remove
    log "Role $ROLE of $MODEL: removed $who in the Security UI" "temp-members.sh add"
    members
    if [[ -n "$GUEST_EMAIL" ]]; then
      require_tenant
      .venv/bin/python "$SCRIPTS_DIR/guest.py" purge "$GUEST_FILE"
      log "Guest $GUEST_NAME deleted and purged from the recycle bin" "n/a (gone)"
    fi
    ;;
  status)
    require_tenant
    members
    ;;
  *)
    echo "usage: MODEL=... ROLE=... [GROUP=...] [GUEST_EMAIL=... GUEST_NAME=...] [WHY=...] temp-members.sh add|remove|status" >&2
    exit 2
    ;;
esac
