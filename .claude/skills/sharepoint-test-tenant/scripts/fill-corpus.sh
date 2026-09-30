#!/usr/bin/env bash
# Step 7: fill the tenant with the fictional enterprise corpus from
# github.com/keboola/agnes-sharepoint-corpus (10 department sites, ~1,700 files).
#
# Usage: TENANT_ID=<guid> TARGET=<short-name> SP_HOST=<t>.sharepoint.com \
#        OWNER_UPN=<admin upn> [CORPUS_DIR=...] ./fill-corpus.sh
# Needs: the m365 CLI logged into the tenant (it creates the sites) and
# setup-apps.sh done (the upload uses the sp-loader app).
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
cfg="$CORPUS_DIR/config/targets/$TARGET.yaml"
if [[ ! -f "$cfg" ]]; then
  cat > "$cfg" <<YAML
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
  echo "wrote $cfg"
fi

cd "$CORPUS_DIR" || exit 1
uv sync -q
make build
make sites TARGET="$TARGET"
make upload TARGET="$TARGET"
make verify TARGET="$TARGET"
