#!/usr/bin/env python3
"""Size the scan-OCR bill before switching it on (read-only).

``extraction.scan_ocr.enabled`` is off by default because transcription is
paid per page. Two numbers decide whether the spend is worth approving, and
this report produces both from what the instance has already recorded:

1. **The backlog** — every document that converted with no text and is
   waiting in the connection's ``convert_empty`` backlog. ``retry-empty``
   replays all of it the moment OCR is on, so this is a one-off bill.
2. **The run-rate** — how many such documents arrive per day, from when each
   backlog entry was first seen over the last 30 (and 7) days. This is the
   ongoing bill.

Page counts are not recorded anywhere before OCR has run, so pages are
estimated from file size (``--bytes-per-page``) when the entry carries one,
and from ``--pages-per-doc`` otherwise. Prices come from the same table
``/admin/usage`` bills with (``src/llm_pricing.py``), for a Haiku-class and
a Sonnet-class model and for any ``--model`` you name, with triage on (the
floor: every document stops after ``--preview-pages``) and off (the
ceiling: every document transcribed up to ``--max-pages``).

Two ways to read the instance, both read-only:

* ``--base-url https://<host> --token env:AGNES_ADMIN_TOKEN`` uses the admin
  API (``GET .../extraction/runs?all=1`` and ``.../extraction/breakdown``):
  counts per connection and per extension, no file sizes.
* ``--dsn postgresql://...`` (or ``$DATABASE_URL``) opens the database with
  ``default_transaction_read_only`` as a libpq startup option, so no
  transaction on it can write: counts, a per-day histogram and size buckets.

Usage::

    scripts/scan_ocr_backlog_report.py --base-url https://<host> --token env:AGNES_ADMIN_TOKEN
    scripts/scan_ocr_backlog_report.py --dsn postgresql://... --json report.json
    scripts/scan_ocr_backlog_report.py --dsn postgresql://... --model claude-sonnet-5 --no-redact

Connection names are replaced by a short hash unless ``--no-redact`` is
passed; document paths are never printed, only their extension.

Exit codes: ``0`` the report ran, ``2`` it could not (no source, unreachable
instance or database).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.llm_pricing import ModelPrice, resolve_price, resolve_price_key

TIERS = {"haiku-class": "claude-haiku-4-5", "sonnet-class": "claude-sonnet-5"}

SIZE_BUCKETS = (
    ("<1 MB", 1_000_000),
    ("1-5 MB", 5_000_000),
    ("5-20 MB", 20_000_000),
    (">20 MB", None),
)


@dataclass(frozen=True)
class Assumptions:
    pages_per_doc: int = 10
    bytes_per_page: int = 100_000
    max_pages: int = 50
    preview_pages: int = 5
    input_tokens_per_page: int = 2_600
    output_tokens_per_page: int = 1_000
    classify_input_tokens: int = 6_000
    classify_output_tokens: int = 100


@dataclass(frozen=True)
class Entry:
    connection_id: str
    connection_name: str
    stable_id: str
    first_seen_at: datetime | None
    size_bytes: int | None
    extension: str


def _die(msg: str) -> NoReturn:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(2)


def _resolve_secret(value: str | None) -> str | None:
    if not value:
        return None
    if value.startswith("env:"):
        return os.environ.get(value[4:]) or None
    return value


def _parse_when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _extension(path: Any, item: Any) -> str:
    name = ""
    if isinstance(item, dict) and isinstance(item.get("name"), str):
        name = item["name"]
    elif isinstance(path, str):
        name = path
    suffix = Path(name).suffix.lower().lstrip(".")
    return suffix or "(none)"


def _size_of(item: Any) -> int | None:
    if not isinstance(item, dict):
        return None
    size = item.get("size")
    try:
        return int(size) if size is not None else None
    except (TypeError, ValueError):
        return None


def entry_from_backlog(connection_id: str, connection_name: str, stable_id: str, raw: Any) -> Entry | None:
    if not isinstance(raw, dict):
        return None
    item = raw.get("item")
    return Entry(
        connection_id=connection_id,
        connection_name=connection_name,
        stable_id=stable_id,
        first_seen_at=_parse_when(raw.get("first_seen_at")),
        size_bytes=_size_of(item),
        extension=_extension(raw.get("path"), item),
    )


def pages_for(entry_size: int | None, assumptions: Assumptions) -> int:
    if entry_size is None or entry_size <= 0:
        return max(1, assumptions.pages_per_doc)
    return max(1, -(-entry_size // max(1, assumptions.bytes_per_page)))


def _bucket(size: int | None) -> str:
    if size is None:
        return "unknown"
    for label, ceiling in SIZE_BUCKETS:
        if ceiling is None or size < ceiling:
            return label
    return SIZE_BUCKETS[-1][0]


def summarize(entries: list[Entry], *, now: datetime, since_days: int = 30, recent_days: int = 7) -> dict:
    since = now - timedelta(days=since_days)
    recent = now - timedelta(days=recent_days)
    per_connection: dict[str, dict[str, Any]] = {}
    by_day: Counter = Counter()
    for e in entries:
        row = per_connection.setdefault(
            e.connection_id,
            {
                "connection_id": e.connection_id,
                "connection_name": e.connection_name,
                "backlog_documents": 0,
                "by_extension": Counter(),
                "size_buckets": Counter(),
                "bytes_known": 0,
                "documents_with_size": 0,
                "new_last_30d": 0,
                "new_last_7d": 0,
                "first_seen_unknown": 0,
            },
        )
        row["backlog_documents"] += 1
        row["by_extension"][e.extension] += 1
        row["size_buckets"][_bucket(e.size_bytes)] += 1
        if e.size_bytes is not None:
            row["bytes_known"] += e.size_bytes
            row["documents_with_size"] += 1
        if e.first_seen_at is None:
            row["first_seen_unknown"] += 1
            continue
        if e.first_seen_at >= since:
            row["new_last_30d"] += 1
            by_day[e.first_seen_at.date().isoformat()] += 1
        if e.first_seen_at >= recent:
            row["new_last_7d"] += 1
    rows = sorted(per_connection.values(), key=lambda r: -r["backlog_documents"])
    for row in rows:
        row["by_extension"] = dict(row["by_extension"].most_common())
        row["size_buckets"] = dict(row["size_buckets"])
    total = sum(r["backlog_documents"] for r in rows)
    new_30 = sum(r["new_last_30d"] for r in rows)
    new_7 = sum(r["new_last_7d"] for r in rows)
    return {
        "as_of": now.isoformat(),
        "window_days": since_days,
        "recent_days": recent_days,
        "connections": rows,
        "totals": {
            "backlog_documents": total,
            "new_last_30d": new_30,
            "new_last_7d": new_7,
            "per_day_30d": round(new_30 / since_days, 2),
            "per_day_7d": round(new_7 / recent_days, 2),
            "first_seen_unknown": sum(r["first_seen_unknown"] for r in rows),
        },
        "new_per_day": dict(sorted(by_day.items())),
    }


def _page_cost(price: ModelPrice, a: Assumptions) -> float:
    return (a.input_tokens_per_page * price.input_per_mtok + a.output_tokens_per_page * price.output_per_mtok) / 1e6


def _classify_cost(price: ModelPrice, a: Assumptions) -> float:
    return (a.classify_input_tokens * price.input_per_mtok + a.classify_output_tokens * price.output_per_mtok) / 1e6


def page_totals(entries: list[Entry], assumptions: Assumptions, *, now: datetime, since_days: int = 30) -> dict:
    since = now - timedelta(days=since_days)
    totals: dict[str, dict[str, float]] = {
        "backlog": {"documents": 0, "pages_full": 0, "pages_preview": 0},
        "daily": {"documents": 0.0, "pages_full": 0.0, "pages_preview": 0.0},
    }
    for e in entries:
        pages = pages_for(e.size_bytes, assumptions)
        full = min(pages, assumptions.max_pages)
        preview = min(pages, assumptions.preview_pages)
        totals["backlog"]["documents"] += 1
        totals["backlog"]["pages_full"] += full
        totals["backlog"]["pages_preview"] += preview
        if e.first_seen_at is not None and e.first_seen_at >= since:
            totals["daily"]["documents"] += 1 / since_days
            totals["daily"]["pages_full"] += full / since_days
            totals["daily"]["pages_preview"] += preview / since_days
    for key in ("documents", "pages_full", "pages_preview"):
        totals["daily"][key] = round(totals["daily"][key], 2)
    return totals


def estimate(entries: list[Entry], assumptions: Assumptions, models: dict[str, str], *, now: datetime) -> dict:
    pages = page_totals(entries, assumptions, now=now)
    rows = []
    for label, model in models.items():
        price = resolve_price(model)
        per_page = _page_cost(price, assumptions)
        per_classify = _classify_cost(price, assumptions)
        row: dict[str, Any] = {
            "label": label,
            "model": model,
            "priced_as": resolve_price_key(model),
            "usd_per_page": round(per_page, 5),
            "usd_per_classify_call": round(per_classify, 5),
        }
        for scope in ("backlog", "daily"):
            p = pages[scope]
            row[scope] = {
                "triage_floor_usd": round(p["pages_preview"] * per_page + p["documents"] * per_classify, 2),
                "full_ceiling_usd": round(p["pages_full"] * per_page, 2),
            }
        rows.append(row)
    return {"assumptions": assumptions.__dict__, "pages": pages, "models": rows}


class Client:
    def __init__(self, base_url: str, token: str, *, insecure: bool = False, timeout: int = 60):
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self._ctx = None
        if insecure:
            self._ctx = ssl.create_default_context()
            self._ctx.check_hostname = False
            self._ctx.verify_mode = ssl.CERT_NONE

    def get(self, path: str) -> tuple[int, Any]:
        req = urllib.request.Request(self.base + path, method="GET")
        req.add_header("Accept", "application/json")
        req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8", "replace") or "null")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            return 0, str(e)


def _rows_of(body: Any) -> list:
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for value in body.values():
            if isinstance(value, list):
                return value
    return []


def collect_from_api(client: Client, *, now: datetime, since_days: int, recent_days: int) -> dict:
    status, body = client.get("/api/admin/sharepoint/extraction/runs?all=1")
    if status != 200:
        _die(f"GET /api/admin/sharepoint/extraction/runs?all=1 answered {status}: {str(body)[:200]}")
    connections: list[dict[str, Any]] = []
    by_day: Counter = Counter()
    for row in _rows_of(body):
        if not isinstance(row, dict) or not row.get("connection_id"):
            continue
        cid = str(row["connection_id"])
        out: dict[str, Any] = {
            "connection_id": cid,
            "connection_name": str(row.get("connection_name") or cid),
            "backlog_documents": int(row.get("empty_items_count") or 0),
            "by_extension": {},
            "size_buckets": {},
            "bytes_known": 0,
            "documents_with_size": 0,
            "new_last_30d": 0,
            "new_last_7d": 0,
            "first_seen_unknown": 0,
        }
        for key, days in (("new_last_30d", since_days), ("new_last_7d", recent_days)):
            since = (now - timedelta(days=days)).date().isoformat()
            q = urllib.parse.urlencode({"since": since})
            status, breakdown = client.get(f"/api/admin/sharepoint/connections/{cid}/extraction/breakdown?{q}")
            if status != 200 or not isinstance(breakdown, dict):
                continue
            empty = (breakdown.get("failures") or {}).get("empty_text") or {}
            out[key] = int(empty.get("count") or 0)
            if key == "new_last_30d":
                out["by_extension"] = dict(empty.get("by_extension") or {})
        connections.append(out)
    connections.sort(key=lambda r: -r["backlog_documents"])
    total = sum(r["backlog_documents"] for r in connections)
    new_30 = sum(r["new_last_30d"] for r in connections)
    new_7 = sum(r["new_last_7d"] for r in connections)
    return {
        "as_of": now.isoformat(),
        "window_days": since_days,
        "recent_days": recent_days,
        "connections": connections,
        "totals": {
            "backlog_documents": total,
            "new_last_30d": new_30,
            "new_last_7d": new_7,
            "per_day_30d": round(new_30 / since_days, 2),
            "per_day_7d": round(new_7 / recent_days, 2),
            "first_seen_unknown": 0,
        },
        "new_per_day": dict(by_day),
    }


def entries_from_api_summary(summary: dict, *, now: datetime, since_days: int) -> list[Entry]:
    entries: list[Entry] = []
    recent_cutoff = now - timedelta(days=since_days - 1)
    for row in summary["connections"]:
        recent = int(row["new_last_30d"])
        for i in range(int(row["backlog_documents"])):
            seen = recent_cutoff if i < recent else None
            entries.append(
                Entry(row["connection_id"], row["connection_name"], f"{row['connection_id']}:{i}", seen, None, "")
            )
    return entries


def read_only_engine(dsn: str):
    import sqlalchemy as sa

    return sa.create_engine(
        dsn,
        isolation_level="REPEATABLE READ",
        connect_args={"options": "-c default_transaction_read_only=on"},
    )


def collect_from_db(engine) -> list[Entry]:
    import sqlalchemy as sa

    entries: list[Entry] = []
    with engine.connect() as conn:
        names = {
            str(r[0]): str(r[1] or r[0])
            for r in conn.execute(sa.text("SELECT id, name FROM source_connections WHERE source_type = 'sharepoint'"))
        }
        seen_kinds: set[tuple[str, str]] = set()
        rows = conn.execute(
            sa.text(
                "SELECT connection_id, kind, stable_id, empty_entry FROM sharepoint_crawl_items "
                "WHERE empty_entry IS NOT NULL"
            )
        )
        for cid, kind, stable_id, raw in rows:
            cid = str(cid)
            seen_kinds.add((cid, str(kind)))
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except ValueError:
                    raw = None
            entry = entry_from_backlog(cid, names.get(cid, cid), str(stable_id), raw)
            if entry is not None:
                entries.append(entry)
        legacy = conn.execute(
            sa.text(
                "SELECT connection_id, kind, payload -> 'empty_items' FROM sharepoint_connection_state "
                "WHERE kind LIKE 'crawl%' AND payload ? 'empty_items'"
            )
        )
        for cid, kind, items in legacy:
            cid = str(cid)
            if (cid, str(kind)) in seen_kinds or not isinstance(items, dict):
                continue
            for stable_id, raw in items.items():
                entry = entry_from_backlog(cid, names.get(cid, cid), str(stable_id), raw)
                if entry is not None:
                    entries.append(entry)
    return entries


def _hide(text: str, salt: bytes) -> str:
    return "conn-" + hashlib.sha256(salt + text.encode("utf-8")).hexdigest()[:8]


def redact_report(report: dict, *, salt: bytes) -> dict:
    out = json.loads(json.dumps(report))
    for row in out["summary"]["connections"]:
        row["connection_name"] = _hide(row["connection_id"], salt)
        row["connection_id"] = _hide(row["connection_id"], salt)
    return out


def _fmt_usd(value: float) -> str:
    return f"${value:,.2f}"


def render(report: dict) -> str:
    s = report["summary"]
    t = s["totals"]
    e = report["estimate"]
    a = e["assumptions"]
    out: list[str] = []
    out.append(f"scan OCR backlog report — as of {s['as_of']} (source: {report['source']})")
    out.append("")
    out.append(
        f"BACKLOG (replayed once by retry-empty): {t['backlog_documents']} document(s) across "
        f"{len(s['connections'])} connection(s)"
    )
    out.append(
        f"RUN-RATE: {t['new_last_30d']} new in the last {s['window_days']} days "
        f"({t['per_day_30d']}/day); {t['new_last_7d']} in the last {s['recent_days']} days ({t['per_day_7d']}/day)"
    )
    if t["first_seen_unknown"]:
        out.append(f"  {t['first_seen_unknown']} backlog entries carry no first-seen date and are outside the run-rate")
    out.append("")
    out.append(f"{'connection':<22} {'backlog':>8} {'new/30d':>8} {'new/7d':>7}  extensions / size buckets")
    for row in s["connections"]:
        ext = ", ".join(f"{k}:{v}" for k, v in list(row["by_extension"].items())[:5]) or "-"
        buckets = ", ".join(f"{k}:{v}" for k, v in row["size_buckets"].items()) or "-"
        out.append(
            f"{row['connection_name'][:22]:<22} {row['backlog_documents']:>8} {row['new_last_30d']:>8} "
            f"{row['new_last_7d']:>7}  {ext} | {buckets}"
        )
    if s["new_per_day"]:
        out.append("")
        out.append("new empty-text documents per day (first seen):")
        for day, n in s["new_per_day"].items():
            out.append(f"  {day}  {n}")
    out.append("")
    out.append(
        f"ESTIMATE — pages/doc from size at {a['bytes_per_page']:,} bytes/page (else {a['pages_per_doc']}), "
        f"max_pages {a['max_pages']}, preview_pages {a['preview_pages']}, "
        f"{a['input_tokens_per_page']:,} in + {a['output_tokens_per_page']:,} out tokens per page"
    )
    p = e["pages"]
    out.append(
        f"  backlog pages: {p['backlog']['pages_full']:,} full / {p['backlog']['pages_preview']:,} preview-only; "
        f"daily pages: {p['daily']['pages_full']} full / {p['daily']['pages_preview']} preview-only"
    )
    out.append(
        f"  {'model':<34} {'$/page':>9} {'backlog floor':>14} {'backlog ceiling':>16} {'daily floor':>12} {'daily ceiling':>14}"
    )
    for m in e["models"]:
        label = f"{m['label']} ({m['model']})"
        out.append(
            f"  {label[:34]:<34} {m['usd_per_page']:>9.4f} {_fmt_usd(m['backlog']['triage_floor_usd']):>14} "
            f"{_fmt_usd(m['backlog']['full_ceiling_usd']):>16} {_fmt_usd(m['daily']['triage_floor_usd']):>12} "
            f"{_fmt_usd(m['daily']['full_ceiling_usd']):>14}"
        )
    out.append("  floor = triage on and every document stops after the preview; ceiling = every document")
    out.append("  transcribed up to max_pages. The first day's scan_ocr block (continued vs stopped) says where")
    out.append("  between the two the real bill lands.")
    return "\n".join(out)


def build_report(
    *,
    source: str,
    summary: dict,
    entries: list[Entry],
    assumptions: Assumptions,
    models: dict[str, str],
    now: datetime,
) -> dict:
    return {
        "source": source,
        "summary": summary,
        "estimate": estimate(entries, assumptions, models, now=now),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--base-url", help="instance URL; reads through the admin API")
    ap.add_argument("--token", help="admin bearer token as env:NAME (default: env:AGNES_ADMIN_TOKEN)")
    ap.add_argument("--insecure", action="store_true", help="skip TLS verification (self-signed staging)")
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"), help="Postgres DSN (default: $DATABASE_URL)")
    ap.add_argument("--model", help="also price this model id (the one extraction.scan_ocr.model resolves to)")
    ap.add_argument("--since-days", type=int, default=30, help="run-rate window (default: %(default)s)")
    ap.add_argument("--recent-days", type=int, default=7, help="short run-rate window (default: %(default)s)")
    ap.add_argument("--pages-per-doc", type=int, default=Assumptions.pages_per_doc)
    ap.add_argument("--bytes-per-page", type=int, default=Assumptions.bytes_per_page)
    ap.add_argument("--max-pages", type=int, default=Assumptions.max_pages)
    ap.add_argument("--preview-pages", type=int, default=Assumptions.preview_pages)
    ap.add_argument("--input-tokens-per-page", type=int, default=Assumptions.input_tokens_per_page)
    ap.add_argument("--output-tokens-per-page", type=int, default=Assumptions.output_tokens_per_page)
    ap.add_argument("--json", dest="json_out", help="also write the report as JSON to this path")
    ap.add_argument("--no-redact", action="store_true", help="print real connection names")
    args = ap.parse_args(argv)

    assumptions = Assumptions(
        pages_per_doc=args.pages_per_doc,
        bytes_per_page=args.bytes_per_page,
        max_pages=args.max_pages,
        preview_pages=args.preview_pages,
        input_tokens_per_page=args.input_tokens_per_page,
        output_tokens_per_page=args.output_tokens_per_page,
    )
    models = dict(TIERS)
    if args.model:
        models["configured"] = args.model
    now = datetime.now(UTC)

    if args.base_url:
        token = _resolve_secret(args.token or "env:AGNES_ADMIN_TOKEN")
        if not token:
            _die("no admin token: pass --token env:NAME or set AGNES_ADMIN_TOKEN")
        client = Client(args.base_url, token, insecure=args.insecure)
        summary = collect_from_api(client, now=now, since_days=args.since_days, recent_days=args.recent_days)
        entries = entries_from_api_summary(summary, now=now, since_days=args.since_days)
        source = "admin API"
    elif args.dsn:
        try:
            engine = read_only_engine(args.dsn)
            entries = collect_from_db(engine)
        except Exception as exc:  # noqa: BLE001
            _die(f"could not read the database: {type(exc).__name__}: {exc}")
        summary = summarize(entries, now=now, since_days=args.since_days, recent_days=args.recent_days)
        source = "database (read-only)"
    else:
        _die("nothing to read: pass --base-url with --token, or --dsn / DATABASE_URL")

    report = build_report(
        source=source, summary=summary, entries=entries, assumptions=assumptions, models=models, now=now
    )
    if not args.no_redact:
        report = redact_report(report, salt=os.urandom(16))
    print(render(report))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, default=str))
        print(f"wrote {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
