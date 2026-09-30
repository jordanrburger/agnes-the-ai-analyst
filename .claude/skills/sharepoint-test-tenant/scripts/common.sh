# shellcheck shell=bash
# Sourced by the other scripts. Fails closed on the wrong tenant.
set -euo pipefail
: "${TENANT_ID:?set TENANT_ID to the test tenant id (a GUID), never 'common'}"
SECRETS_DIR="${SECRETS_DIR:-$HOME/.local/share/agnes-sharepoint/$TENANT_ID}"
mkdir -p "$SECRETS_DIR" && chmod 700 "$SECRETS_DIR"

require_tenant() {
  local current
  current=$(m365 tenant id get --output text 2>/dev/null || true)
  if [[ "$current" != "$TENANT_ID" ]]; then
    echo "m365 CLI is logged into '${current:-nothing}', not $TENANT_ID. Log in to the test tenant first." >&2
    exit 1
  fi
}
