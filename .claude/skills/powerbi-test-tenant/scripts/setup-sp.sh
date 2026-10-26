#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
require_tenant
APP_NAME="${APP_NAME:-pbi-admin-reader}"
GROUP_NAME="${GROUP_NAME:-pbi-sp-admin-api}"
OUT="$SECRETS_DIR/$APP_NAME.json"
if [[ ! -f "$OUT" ]]; then
  m365 entra app add --name "$APP_NAME" --withSecret --output json >"$OUT"
fi
APP=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["appId"])' "$OUT")
sp_id() {
  m365 request --url "https://graph.microsoft.com/v1.0/servicePrincipals?\$filter=appId%20eq%20'$APP'&\$select=id" --output json |
    python3 -c 'import json,sys;v=json.load(sys.stdin)["value"];print(v[0]["id"] if v else "")'
}
SP=$(sp_id)
if [[ -z "$SP" ]]; then
  m365 request --method post --url "https://graph.microsoft.com/v1.0/servicePrincipals" \
    --content-type application/json --body "{\"appId\":\"$APP\"}" --output none
  SP=$(sp_id)
fi
GROUP=$(m365 request --url "https://graph.microsoft.com/v1.0/groups?\$filter=displayName%20eq%20'$GROUP_NAME'&\$select=id" --output json |
  python3 -c 'import json,sys;v=json.load(sys.stdin)["value"];print(v[0]["id"] if v else "")')
if [[ -z "$GROUP" ]]; then
  GROUP=$(m365 entra group add --displayName "$GROUP_NAME" --type security \
    --description "Service principals allowed to use Power BI admin and Fabric APIs" --output json |
    python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
fi
MEMBER=$(m365 request --url "https://graph.microsoft.com/v1.0/servicePrincipals/$SP/memberOf?\$select=id" --output json |
  python3 -c 'import json,sys;print(any(g["id"]==sys.argv[1] for g in json.load(sys.stdin)["value"]))' "$GROUP")
if [[ "$MEMBER" != "True" ]]; then
  m365 request --method post --url "https://graph.microsoft.com/v1.0/groups/$GROUP/members/\$ref" \
    --content-type application/json --body "{\"@odata.id\":\"https://graph.microsoft.com/v1.0/directoryObjects/$SP\"}" --output none
fi
echo "app $APP_NAME appId=$APP sp=$SP group $GROUP_NAME=$GROUP secret=$OUT"
