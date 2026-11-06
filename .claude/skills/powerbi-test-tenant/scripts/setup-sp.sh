#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
require_tenant
mapfile -t APPS < <(python3 -c 'import json,sys;print("\n".join(a["name"] for a in json.load(sys.stdin)))' <<<"$(python3 "$SCRIPTS_DIR/spec.py" apps)")
for APP_NAME in "${APPS[@]}"; do
  OUT="$SECRETS_DIR/$APP_NAME.json"
  if [[ ! -f "$OUT" ]]; then
    m365 entra app add --name "$APP_NAME" --withSecret --output json >"$OUT"
  fi
  APP=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["appId"])' "$OUT")
  SP=$(graph_id servicePrincipals "appId%20eq%20'$APP'")
  if [[ -z "$SP" ]]; then
    m365 request --method post --url "https://graph.microsoft.com/v1.0/servicePrincipals" \
      --content-type application/json --body "{\"appId\":\"$APP\"}" --output none
    SP=$(graph_id servicePrincipals "appId%20eq%20'$APP'")
  fi
  record apps "$APP_NAME" "{\"appId\":\"$APP\",\"spObjectId\":\"$SP\"}"
  echo "app $APP_NAME appId=$APP sp=$SP secret=$OUT"
done
