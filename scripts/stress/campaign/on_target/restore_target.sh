#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
B=$STATE/backup
[ -f "$B/complete" ] && [ -s "$B/files.txt" ] || { echo "no complete backup in $B" >&2; exit 1; }
while read -r f; do
  [ -e "$B/$f" ] || { echo "backup is missing $f" >&2; exit 1; }
done < "$B/files.txt"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["state"] in ("present", "absent") and isinstance(d["text"], str)' "$B/instance-overlay.json"
for f in .env Caddyfile instance-overlay.json; do
  [ -s "$B/$f" ] || { echo "backup is missing $f" >&2; exit 1; }
done
SAVED_FILES=$(sed -n 's/^COMPOSE_FILE=//p' "$B/.env" | tail -1 | tr -d "\"'" | tr ':' ' ')
[ -n "$SAVED_FILES" ] || { echo "the saved .env has no COMPOSE_FILE" >&2; exit 1; }
for f in $SAVED_FILES; do
  [ -f "$B/$f" ] || { echo "the saved COMPOSE_FILE names $f, which is not in the backup" >&2; exit 1; }
done
(cd "$B" && docker compose --profile tls config -q) || { echo "the saved compose configuration does not validate" >&2; exit 1; }
[ "$(cat "$B/app-dir" 2>/dev/null)" = "$(cd "$APP" && pwd -P)" ] || { echo "$B was not taken from $APP" >&2; exit 1; }
cd "$APP"
docker compose --profile tls down --remove-orphans
if [ -f "$STATE/installed-files.txt" ]; then
  while read -r f; do [ -n "$f" ] && rm -f "./$f"; done < "$STATE/installed-files.txt"
fi
rm -f docker-compose.stress-replicas.yml
cp -p "$B"/.env "$B"/Caddyfile "$B"/docker-compose*.yml .
docker compose --profile tls up -d
for _ in $(seq 1 60); do
  APPC=$(docker compose ps --format '{{.Name}}' app 2>/dev/null | head -1)
  [ -n "$APPC" ] && docker exec "$APPC" python -c 'import app.instance_overlay' >/dev/null 2>&1 && break
  sleep 5
done
[ -n "${APPC:-}" ] || { echo "the restored app container did not come up; the saved overlay is in $B/instance-overlay.json" >&2; exit 1; }
docker exec -i "$APPC" python -c '
import json, sys
from app.instance_overlay import overlay_path, overlay_write_lock, replace_overlay_file
saved = json.load(sys.stdin)
with overlay_write_lock:
    if saved["state"] == "present":
        replace_overlay_file(overlay_path(), saved["text"])
    else:
        overlay_path().unlink(missing_ok=True)
' < "$B/instance-overlay.json"
rm -f "$ADMIN_JWT"
mv "$B" "$B.restored-$(date -u +%Y%m%dT%H%M%SZ)"
