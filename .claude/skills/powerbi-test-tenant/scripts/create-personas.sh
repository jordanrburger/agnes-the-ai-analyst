#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
require_tenant
GENPASS="$(cd "$(dirname "$0")/../../sharepoint-test-tenant/scripts" && pwd)/genpass.py"
SKU=$(pro_sku)
ENV="$SECRETS_DIR/personas.env"
UNLICENSED=()
while IFS= read -r persona; do
  UNLICENSED+=("$persona")
done < <(python3 "$(dirname "$0")/spec.py" unlicensed POWER_BI_PRO)
touch "$ENV"
for p in "${PERSONAS[@]}"; do
  upn="$p@$DOMAIN"
  var=$(echo "${p//-/_}" | tr a-z A-Z)_PASSWORD
  if m365 entra user get --userName "$upn" --output json >/dev/null 2>&1; then
    echo "exists: $upn"
  else
    grep -q "^$var=" "$ENV" || python3 "$GENPASS" "$ENV" "$var" 24 >/dev/null
    pw=$(grep "^$var=" "$ENV" | cut -d= -f2-)
    m365 entra user add --displayName "$p" --userName "$upn" --password "$pw" \
      --usageLocation CZ --accountEnabled true --output none
    unset pw
    echo "created: $upn"
  fi
  id=$(m365 entra user get --userName "$upn" --output json | python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
  grep -q "^${var%_PASSWORD}_ID=" "$ENV" || echo "${var%_PASSWORD}_ID=$id" >>"$ENV"
  record users "$p" "\"$id\""
  held=$(m365 entra user license list --userName "$upn" --output json)
  if [[ " ${UNLICENSED[*]} " == *" $p "* ]]; then
    if grep -q "$SKU" <<<"$held"; then
      m365 entra user license remove --userName "$upn" --ids "$SKU" --force --output none && echo "  pro: removed (licences.except)"
    else
      echo "  pro: not assigned (licences.except)"
    fi
  elif grep -q "$SKU" <<<"$held"; then
    echo "  pro: already"
  else
    m365 entra user license add --userName "$upn" --ids "$SKU" --output none && echo "  pro: assigned"
  fi
done
