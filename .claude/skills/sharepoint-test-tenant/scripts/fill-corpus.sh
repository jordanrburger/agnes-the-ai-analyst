#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
require_tenant
: "${TARGET:?short name for this tenant, e.g. acme-test}"
: "${SP_HOST:?e.g. contoso.sharepoint.com}"
: "${OWNER_UPN:?the admin the m365 CLI is logged in as}"
CORPUS_DIR="${CORPUS_DIR:-$HOME/dev/keboola/agnes-sharepoint-corpus}"

if [[ -d "$CORPUS_DIR/.git" ]]; then
  git -C "$CORPUS_DIR" pull --ff-only
else
  gh repo clone keboola/agnes-sharepoint-corpus "$CORPUS_DIR"
fi

set -a
# shellcheck source=/dev/null
source "$SECRETS_DIR/apps.env"
set +a
crt_thumb=$(openssl x509 -in "$SECRETS_DIR/sp-loader.crt" -noout -fingerprint -sha1 | sed 's/.*=//; s/://g')
if [[ "$crt_thumb" != "$LOADER_THUMBPRINT" ]]; then
  echo "sp-loader.crt does not match LOADER_THUMBPRINT in apps.env; re-run setup-apps.sh" >&2
  exit 1
fi
if [[ "$(openssl x509 -in "$SECRETS_DIR/sp-loader.crt" -noout -pubkey)" != "$(openssl pkey -in "$SECRETS_DIR/sp-loader.key" -pubout)" ]]; then
  echo "sp-loader.key does not belong to sp-loader.crt; re-run setup-apps.sh" >&2
  exit 1
fi
cfg="$CORPUS_DIR/config/targets/$TARGET.yaml"
wanted=$(cat <<YAML
# written by the Agnes sharepoint-test-tenant skill; no secrets, only paths to them
tenant_id: $TENANT_ID
sharepoint_host: $SP_HOST
owner_upn: $OWNER_UPN
site_prefix: "hpc-"
display_prefix: Halvorsen
loader:
  client_id: $LOADER_CLIENT_ID
  thumbprint: $LOADER_THUMBPRINT
  key_file: $SECRETS_DIR/sp-loader.key
  cert_file: $SECRETS_DIR/sp-loader.crt
YAML
)
if [[ ! -f "$cfg" ]]; then
  printf '%s\n' "$wanted" > "$cfg"
  echo "wrote $cfg"
elif [[ "$(cat "$cfg")" != "$wanted" ]]; then
  echo "$cfg was written for another tenant or key; pick a new TARGET or delete it" >&2
  exit 1
fi

cd "$CORPUS_DIR" || exit 1
uv sync -q
make build
make sites TARGET="$TARGET"
make upload TARGET="$TARGET"
make verify TARGET="$TARGET"
