set -euo pipefail
umask 077
: "${TENANT_ID:?set TENANT_ID to the test tenant id (a GUID), never 'common'}"
: "${DOMAIN:?set DOMAIN to the <name>.onmicrosoft.com domain of the test tenant}"
PBI_HOME="${PBI_HOME:-$HOME/.local/share/agnes-powerbi/$TENANT_ID}"
SECRETS_DIR="$PBI_HOME/secrets"
mkdir -p "$SECRETS_DIR" && chmod 700 "$PBI_HOME" "$SECRETS_DIR"
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PERSONAS=()
while IFS= read -r persona; do
  PERSONAS+=("$persona")
done < <(python3 "$SCRIPTS_DIR/spec.py" personas)
DIRECTORY="$PBI_HOME/directory.json"

record() {
  python3 - "$DIRECTORY" "$1" "$2" "$3" <<'PY'
import json, sys
from pathlib import Path
path, kind, name, value = sys.argv[1:]
p = Path(path)
d = json.loads(p.read_text()) if p.exists() else {}
d.setdefault(kind, {})[name] = json.loads(value)
p.write_text(json.dumps(d, indent=2) + "\n")
PY
}

graph_id() {
  m365 request --url "https://graph.microsoft.com/v1.0/$1?\$filter=$2&\$select=id" --output json |
    python3 -c 'import json,sys;v=json.load(sys.stdin)["value"];print(v[0]["id"] if v else "")'
}

require_tenant() {
  local current
  current=$(m365 tenant id get --output text 2>/dev/null || true)
  if [[ "$current" != "$TENANT_ID" ]]; then
    echo "m365 CLI is logged into '${current:-nothing}', not $TENANT_ID. Log in to the test tenant first." >&2
    exit 1
  fi
}

pro_sku() {
  m365 request --url "https://graph.microsoft.com/v1.0/subscribedSkus?\$select=skuId,skuPartNumber" --output json |
    python3 -c 'import json,sys;print(next(s["skuId"] for s in json.load(sys.stdin)["value"] if s["skuPartNumber"]=="POWER_BI_PRO"))'
}
