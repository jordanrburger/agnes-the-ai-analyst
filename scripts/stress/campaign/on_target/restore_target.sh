#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
B=$STATE/backup
[ -f "$B/complete" ] || { echo "no complete backup in $B" >&2; exit 1; }
for f in .env Caddyfile docker-compose.yml instance-overlay.json; do
  [ -s "$B/$f" ] || { echo "backup is missing $f" >&2; exit 1; }
done
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["state"] in ("present", "absent")' "$B/instance-overlay.json"
cd "$APP"
docker exec -i "$(service_container api1)" python -c '
import json, sys
from app.instance_overlay import overlay_path, overlay_write_lock, replace_overlay_file
saved = json.load(sys.stdin)
with overlay_write_lock:
    if saved["state"] == "present":
        replace_overlay_file(overlay_path(), saved["text"])
    else:
        overlay_path().unlink(missing_ok=True)
' < "$B/instance-overlay.json"
docker compose --profile tls down --remove-orphans
rm -f docker-compose*.yml
cp -p "$B"/.env "$B"/Caddyfile "$B"/docker-compose*.yml .
docker compose --profile tls up -d
rm -f "$ADMIN_JWT"
mv "$B" "$B.restored-$(date -u +%Y%m%dT%H%M%SZ)"
