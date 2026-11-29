#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
HOST=${1:?usage: health_poll.sh <host> <out.jsonl> <interval-seconds>}
OUT=${2:?output file}
INTERVAL=${3:?interval seconds}
check_host "$HOST"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
while true; do
  T=$(date -u +%FT%TZ)
  admin_call "$HOST" GET "/api/admin/telemetry/health?window=1h" > "$WORK/health.json" 2>/dev/null || true
  admin_call "$HOST" GET "/api/admin/telemetry/ingest" > "$WORK/ingest.json" 2>/dev/null || true
  T="$T" python3 -c '
import json, os, sys


def parse(path):
    try:
        with open(path) as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


health, ingest = parse(sys.argv[1]), parse(sys.argv[2])
record = {"t": os.environ["T"]}
if isinstance(health.get("freshness"), dict):
    headroom = health.get("headroom") or {}
    record.update(freshness=health["freshness"], utilisation=headroom.get("utilisation"), wait=headroom.get("wait"), busy_share=headroom.get("busy_share"))
else:
    record["err"] = "no freshness in the health answer"
if isinstance(ingest.get("inbox"), dict):
    inbox = ingest["inbox"]
    record["inbox"] = {"pending_rows": inbox.get("pending_rows"), "oldest_pending_age_seconds": inbox.get("oldest_pending_age_seconds"), "failed": sum((inbox.get("failed") or {}).values())}
else:
    record["inbox_err"] = "no inbox in the ingest answer"
print(json.dumps(record))
' "$WORK/health.json" "$WORK/ingest.json" >> "$OUT" || true
  sleep "$INTERVAL"
done
