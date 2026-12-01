from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx

from scripts.eval.client_set.spec import Check, field_spec, to_decimal

TRUTH = "truth.jsonl"
OK = "ok"
DRIFT = "drift"
TRUTH_ERROR = "error"


def _number(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def stored_values(check: Check) -> dict[str, tuple[Decimal, Any]]:
    if check.kind == "number":
        return {"value": (to_decimal(check.expect["value"], check.id), check.tolerance)}
    if check.kind == "record":
        out = {}
        for name, raw in (check.expect.get("fields") or {}).items():
            spec = field_spec(raw, check, f"{check.id}.{name}")
            if spec["type"] == "number":
                out[name] = (spec["value"], spec["tolerance"])
        return out
    return {}


def resolve(check: Check, client: httpx.Client) -> dict[str, Any] | None:
    sql = check.truth.get("sql")
    if not sql:
        return None
    row: dict[str, Any] = {"check_id": check.id, "sql": sql, "at": datetime.now(UTC).isoformat(timespec="seconds")}
    try:
        resp = client.post("/api/query", json={"sql": sql, "limit": 50})
    except httpx.HTTPError as exc:
        return {**row, "status": TRUTH_ERROR, "detail": f"http: {exc}"[:300]}
    if resp.status_code != 200:
        return {**row, "status": TRUTH_ERROR, "detail": f"{resp.status_code}: {resp.text[:300]}"}
    body = resp.json()
    columns = [str(c.get("name") if isinstance(c, dict) else c) for c in body.get("columns") or []]
    rows = body.get("rows") or []
    if not rows:
        return {**row, "status": TRUTH_ERROR, "detail": "the truth query returned no rows"}
    first = rows[0] if isinstance(rows[0], list) else [rows[0].get(c) for c in columns]
    stored = stored_values(check)
    live: dict[str, Any] = {}
    if check.kind == "number":
        live["value"] = first[0] if first else None
    else:
        missing = [name for name in stored if name not in columns]
        if missing:
            return {**row, "status": TRUTH_ERROR, "detail": "the truth query has no column for " + ", ".join(missing)}
        live = {name: first[columns.index(name)] for name in stored}
    compared = {}
    drift = False
    for name, value in live.items():
        expected, tolerance = stored[name]
        got = _number(value)
        same = got is not None and tolerance.allows(got, expected)
        drift = drift or not same
        compared[name] = {"stored": str(expected), "live": None if got is None else str(got), "same": same}
    if not compared:
        return {**row, "status": TRUTH_ERROR, "detail": "no column of the truth query matches an expected field"}
    return {**row, "status": DRIFT if drift else OK, "fields": compared}


def resolve_all(checks: list[Check], base_url: str, token: str, out_dir: Path) -> list[dict[str, Any]]:
    results = []
    with httpx.Client(
        base_url=base_url.rstrip("/"), headers={"Authorization": f"Bearer {token}"}, timeout=120.0
    ) as client:
        for check in checks:
            result = resolve(check, client)
            if result is not None:
                results.append(result)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / TRUTH).open("w") as sink:
        for result in results:
            sink.write(json.dumps(result, default=str) + "\n")
    return results


def load(out_dir: Path) -> dict[str, dict[str, Any]]:
    path = out_dir / TRUTH
    if not path.exists():
        return {}
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return {r["check_id"]: r for r in rows}
