#!/usr/bin/env bash
# Step 4: create the "CLI for M365" app registration in the test tenant, the way
# `m365 setup` would, but pinned to the tenant and signed in with a device code.
# `m365 setup` itself is NOT used: it forces browser auth against tenant 'common',
# which opens your default browser (usually signed into the production tenant).
#
# Usage: TENANT_ID=<guid> ./create-cli-app.sh
# Prints a device code: open https://login.microsoft.com/device in the ISOLATED
# browser profile of the test tenant and sign in as its Global Admin.
source "$(dirname "$0")/common.sh"

AZURE_CLI_APP=04b07795-8ddb-461a-bbee-02f9e1bf7b46   # Microsoft's public client, bootstrap only
m365 cli config set --key autoOpenLinksInBrowser --value false
m365 cli config set --key copyDeviceCodeToClipboard --value false
m365 cli config set --key output --value json

existing=$(m365 status --output json 2>/dev/null | jq -r '.appTenant // empty' || true)
[[ -n "$existing" && "$existing" != "$TENANT_ID" ]] && m365 logout
m365 login --authType deviceCode --appId "$AZURE_CLI_APP" --tenant "$TENANT_ID"
require_tenant

app_id=$(m365 request --url "https://graph.microsoft.com/v1.0/applications?\$filter=displayName eq 'CLI for M365'&\$select=appId" | jq -r '.value[0].appId // empty')
if [[ -z "$app_id" ]]; then
  root=$(npm root -g)/@pnp/cli-microsoft365
  # the full scope set `m365 setup` uses, minus Azure management and Dynamics
  # (their service principals do not exist in a fresh M365 tenant)
  scopes=$(node -e "import('$root/dist/config.js').then(m=>console.log(m.default.allScopes.filter(s=>!/management\.azure|dynamics/.test(s)).join(',')))")
  app_id=$(m365 entra app add --name "CLI for M365" --platform publicClient --allowPublicClientFlows \
    --redirectUris 'http://localhost,https://localhost,https://login.microsoftonline.com/common/oauth2/nativeclient' \
    --apisDelegated "$scopes" --grantAdminConsent | jq -r .appId)
  echo "created CLI for M365: $app_id"
else
  echo "CLI for M365 already exists: $app_id"
fi
echo "CLI_APP_ID=$app_id" > "$SECRETS_DIR/cli.env"
m365 logout
echo
echo "Now log in through it (device code again, isolated browser):"
echo "  m365 login --authType deviceCode --appId $app_id --tenant $TENANT_ID"
