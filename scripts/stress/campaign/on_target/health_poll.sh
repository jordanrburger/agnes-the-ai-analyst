#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
HOST=${1:?usage: health_poll.sh <host> <out.jsonl> <interval-seconds>}
OUT=${2:?output file}
INTERVAL=${3:?interval seconds}
while true; do
  T=$(date -u +%FT%TZ)
  admin_call "$HOST" GET "/api/admin/telemetry/health?window=1h" 2>/dev/null | T="$T" python3 -c '
import json, os, sys
t = os.environ["T"]
try:
    d = json.load(sys.stdin)
    if not isinstance(d, dict) or not isinstance(d.get("freshness"), dict):
        raise ValueError("no freshness in the answer")
    h = d.get("headroom") or {}
    print(json.dumps({"t": t, "freshness": d.get("freshness"), "utilisation": h.get("utilisation"), "wait": h.get("wait"), "busy_share": h.get("busy_share")}))
except ValueError as e:
    print(json.dumps({"t": t, "err": type(e).__name__}))
' >> "$OUT"
  sleep "$INTERVAL"
done
