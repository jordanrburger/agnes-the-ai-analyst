#!/usr/bin/env bash
# Step 5: certificate-based app registrations for Graph app-only access.
#   sp-loader  Sites.ReadWrite.All  (uploads the corpus)
#   sp-crawler Sites.Read.All       (what Agnes connects with; read-only)
# Idempotent: an existing app with the same name is reused, an existing key pair is kept.
#
# Usage: TENANT_ID=<guid> [SECRETS_DIR=...] [CRAWLER_PERMS=Sites.Read.All] ./setup-apps.sh
# CRAWLER_PERMS is a comma-separated list of Graph application permissions; add
# Sites.FullControl.All,GroupMember.Read.All only if you need Agnes's ACL snapshot/mirroring.
source "$(dirname "$0")/common.sh"
require_tenant
CRAWLER_PERMS="${CRAWLER_PERMS:-Sites.Read.All}"

create_app() {
  local name=$1 perms=$2 var=$3
  if [[ ! -f "$SECRETS_DIR/$name.key" ]]; then
    openssl req -x509 -newkey rsa:2048 -sha256 -days 365 -nodes \
      -keyout "$SECRETS_DIR/$name.key" -out "$SECRETS_DIR/$name.crt" -subj "/CN=$name" 2>/dev/null
    chmod 600 "$SECRETS_DIR/$name.key"
  fi
  # Agnes's SharePoint connector wants certificate + private key concatenated in one PEM.
  cat "$SECRETS_DIR/$name.crt" "$SECRETS_DIR/$name.key" > "$SECRETS_DIR/$name.pem"
  chmod 600 "$SECRETS_DIR/$name.pem"

  local app_id
  app_id=$(m365 request --url "https://graph.microsoft.com/v1.0/applications?\$filter=displayName eq '$name'&\$select=appId" --output json | jq -r '.value[0].appId // empty')
  if [[ -z "$app_id" ]]; then
    local apis
    apis=$(echo "$perms" | tr ',' '\n' | sed 's#^#https://graph.microsoft.com/#' | paste -sd,)
    app_id=$(m365 entra app add --name "$name" --apisApplication "$apis" --grantAdminConsent \
      --certificateFile "$SECRETS_DIR/$name.crt" --output json | jq -r .appId)
    echo "$name: created $app_id ($perms)"
  else
    echo "$name: exists $app_id (permissions not changed)"
  fi
  local thumb expiry
  thumb=$(openssl x509 -in "$SECRETS_DIR/$name.crt" -noout -fingerprint -sha1 | sed 's/.*=//; s/://g')
  expiry=$(openssl x509 -in "$SECRETS_DIR/$name.crt" -noout -enddate | sed 's/notAfter=//')
  { echo "${var}_CLIENT_ID=$app_id"; echo "${var}_THUMBPRINT=$thumb"; echo "${var}_CERT_EXPIRY=\"$expiry\""; } >> "$SECRETS_DIR/apps.env"
}

echo "TENANT_ID=$TENANT_ID" > "$SECRETS_DIR/apps.env"
create_app sp-loader Sites.ReadWrite.All LOADER
create_app sp-crawler "$CRAWLER_PERMS" CRAWLER
chmod 600 "$SECRETS_DIR/apps.env"
echo "IDs in $SECRETS_DIR/apps.env; keys/PEMs next to it. Move them to 1Password."
