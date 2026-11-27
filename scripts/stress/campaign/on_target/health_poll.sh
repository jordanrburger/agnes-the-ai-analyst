#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
HOST=${1:?usage: health_poll.sh <host> <out.jsonl> <interval-seconds>}
OUT=${2:?output file}
INTERVAL=${3:?interval seconds}
check_host "$HOST"
while true; do
  T=$(date -u +%FT%TZ)
  HEALTH=$(admin_call "$HOST" GET "/api/admin/telemetry/health?window=1h" 2>/dev/null || true)
  INGEST=$(admin_call "$HOST" GET "/api/admin/telemetry/ingest" 2>/dev/null || true)
  T="$T" HEALTH="$HEALTH" INGEST="$INGEST" python3 -c '
import json, os


def parse(name):
    try:
        value = json.loads(os.environ[name])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


health, ingest = parse("HEALTH"), parse("INGEST")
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
' >> "$OUT"
  sleep "$INTERVAL"
done
