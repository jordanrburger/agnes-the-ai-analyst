from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from typing import Iterator, Optional, TextIO

DESCRIPTION = """\
Filter a Caddy JSON log (docker logs of the Caddy container) down to the answers
that were not served.

Prints one tab-separated line per access-log entry whose status is not in --ok and
whose URI contains one of --path (default /api/otlp and /api/query): UTC time,
level, logger, message, URI, status, upstream, error id, error text, duration.
Error-log entries of the reverse proxy (dial errors, upstream resets) are printed
for the same paths whatever their status. --since and --until bound the window
(HH:MM:SS, UTC). --summary counts access-log entries only, once each, per UTC minute
(YYYY-MM-DDTHH:MM), matched --path and status, plus a "total" row per minute and path
with every access entry including the served ones (tab-separated): the number to compare against the outcome
ledger. A refusal the application wrote shows in both; a 503 Caddy wrote itself has
no ledger row. OTLP 5xx well above the ledger's refusals and failures around the same
minutes are a reason to read the matching access and error lines; the counts alone do
not prove which process wrote a response.
"""


def entries(stream: TextIO) -> Iterator[dict[str, object]]:
    for line in stream:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and "ts" in record:
            yield record


def moment(ts: object) -> datetime:
    return datetime.fromtimestamp(float(str(ts)), tz=timezone.utc)


def clock(ts: object) -> str:
    return moment(ts).strftime("%H:%M:%S.%f")[:-3]


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--path", action="append", default=None, help="URI substring; repeatable")
    parser.add_argument(
        "--ok", default=None, help="statuses that count as served, comma-separated; default 2xx and 101"
    )
    parser.add_argument("--since", default=None, help="HH:MM:SS UTC, inclusive")
    parser.add_argument("--until", default=None, help="HH:MM:SS UTC, inclusive")
    parser.add_argument("--summary", action="store_true", help="counts per minute and status")
    args = parser.parse_args(argv)
    paths = args.path or ["/api/otlp", "/api/query"]
    ok = {int(s) for s in args.ok.split(",") if s.strip()} if args.ok is not None else set(range(200, 300)) | {101}
    per_minute: Counter[tuple[str, str, str]] = Counter()
    for record in entries(sys.stdin):
        if record.get("msg") == "aborting with incomplete response":
            continue
        request = record.get("request")
        uri = str(request.get("uri", "")) if isinstance(request, dict) else ""
        matched = next((p for p in paths if p in uri), None)
        if matched is None:
            continue
        status = record.get("status")
        when = clock(record["ts"])
        if (args.since and when < args.since) or (args.until and when[:8] > args.until):
            continue
        if args.summary:
            if str(record.get("logger", "")).startswith("http.log.access") and status is not None:
                minute = moment(record["ts"]).strftime("%Y-%m-%dT%H:%M")
                per_minute[(minute, matched, "total")] += 1
                if not (isinstance(status, int) and status in ok):
                    per_minute[(minute, matched, str(status))] += 1
            continue
        if isinstance(status, int) and status in ok:
            continue
        duration = record.get("duration")
        print(
            "\t".join(
                str(v)
                for v in (
                    when,
                    record.get("level"),
                    record.get("logger"),
                    record.get("msg"),
                    uri,
                    status,
                    record.get("upstream", ""),
                    record.get("err_id", ""),
                    str(record.get("error", ""))[:240],
                    round(float(duration), 3) if isinstance(duration, (int, float)) else "",
                )
            )
        )
    if args.summary:
        for (minute, matched, status), count in sorted(per_minute.items()):
            print(f"{minute}\t{matched}\t{status}\t{count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
