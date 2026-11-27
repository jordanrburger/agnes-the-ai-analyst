#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
B=$STATE/backup
[ -d "$B" ] || { echo "no backup in $B" >&2; exit 1; }
cd "$APP"
if [ -f "$B/instance-overlay.state" ]; then
  docker exec -i -e STATE="$(cat "$B/instance-overlay.state")" "$(service_container api1)" python -c '
import os, sys
from app.instance_overlay import overlay_path, overlay_write_lock, replace_overlay_file
text = sys.stdin.read()
with overlay_write_lock:
    if os.environ["STATE"] == "present":
        replace_overlay_file(overlay_path(), text)
    else:
        overlay_path().unlink(missing_ok=True)
' < "$B/instance-overlay.yaml"
fi
docker compose --profile tls down --remove-orphans
rm -f docker-compose*.yml
cp -p "$B"/.env "$B"/Caddyfile "$B"/docker-compose*.yml .
docker compose --profile tls up -d
rm -f "$ADMIN_JWT"
mv "$B" "$B.restored-$(date -u +%Y%m%dT%H%M%SZ)"
