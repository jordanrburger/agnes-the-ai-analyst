#!/usr/bin/env bash
source "$(dirname "$0")/common.sh"
require_tenant
python3 "$SCRIPTS_DIR/spec.py" groups | python3 -c '
import json, sys
for g in json.load(sys.stdin):
    m = g.get("members", {})
    print(g["name"], g["description"], ",".join(m.get("users", [])), ",".join(m.get("apps", [])), sep="|")
' | while IFS='|' read -r NAME DESC USERS APPS; do
  GROUP=$(graph_id groups "displayName%20eq%20'$NAME'")
  if [[ -z "$GROUP" ]]; then
    GROUP=$(m365 entra group add --displayName "$NAME" --type security --description "$DESC" --output json |
      python3 -c 'import json,sys;print(json.load(sys.stdin)["id"])')
  fi
  IDS=()
  for u in ${USERS//,/ }; do
    IDS+=("$(graph_id users "userPrincipalName%20eq%20'$u@$DOMAIN'")")
  done
  for a in ${APPS//,/ }; do
    IDS+=("$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["apps"][sys.argv[2]]["spObjectId"])' "$DIRECTORY" "$a")")
  done
  for id in "${IDS[@]}"; do
    [[ -z "$id" ]] && { echo "group $NAME: a member was not found; run create-personas.sh and setup_apps.py first" >&2; exit 1; }
    MEMBER=$(m365 request --url "https://graph.microsoft.com/v1.0/directoryObjects/$id/memberOf?\$select=id" --output json |
      python3 -c 'import json,sys;print(any(g["id"]==sys.argv[1] for g in json.load(sys.stdin)["value"]))' "$GROUP")
    if [[ "$MEMBER" != "True" ]]; then
      m365 request --method post --url "https://graph.microsoft.com/v1.0/groups/$GROUP/members/\$ref" \
        --content-type application/json --body "{\"@odata.id\":\"https://graph.microsoft.com/v1.0/directoryObjects/$id\"}" --output none
      echo "group $NAME: added $id"
    fi
  done
  record groups "$NAME" "\"$GROUP\""
  echo "group $NAME=$GROUP members ok"
done
