from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from src.artifacts.errors import ArtifactError

MAX_INPUT_BYTES = 16 * 1024
MAX_PAYLOAD_BYTES = 64 * 1024


@dataclass
class ResolvedInput:
    alias: str
    query: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    shown_rows: int
    source_truncated: bool
    truncated: bool
    computed_at: str | None
    expires_at: str | None
    result_id: str | None
    context_piece: str
    verification: dict[str, Any] | None = None
    serialized: str = field(default="")
    bindings: dict[str, Any] | None = None
    certified: dict[str, Any] | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "query": self.query,
            "columns": self.columns,
            "row_count": self.row_count,
            "shown_rows": self.shown_rows,
            "truncated": self.truncated,
            "computed_at": self.computed_at,
            "expires_at": self.expires_at,
            "source_truncated": self.source_truncated,
            "verification": self.verification,
        }


def _compact_verification(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or not raw.get("status"):
        return None
    return {
        "status": str(raw["status"]),
        "reason": raw.get("reason"),
        "metric_name": raw.get("metric_name"),
        "missing_columns": raw.get("missing_columns"),
    }


def _unavailable(alias: str, reason: str) -> ArtifactError:
    return ArtifactError(
        "action_input_unavailable",
        409,
        f"input {alias!r} is not available: {reason}",
        hint="open the report, refresh the numbers, and prepare the action again",
    )


def _column_names(columns: Any) -> list[str]:
    return [str(c.get("name") if isinstance(c, dict) else c) for c in columns or []]


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _plain(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        spec = ".2f" if abs(value) >= 1000 else ".6g"
        text = format(Decimal(format(value, spec)), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in ("-0", "") else text
    return str(value)


def _table_line(row: list[Any]) -> str:
    return " | ".join(_plain(v) for v in row)


def render_text(columns: list[str], rows: list[list[Any]], row_count: int, truncated: bool) -> str:
    if not rows:
        if truncated and row_count > 0:
            return f"(0 of {row_count} rows shown: data too large)"
        return "no rows"
    if len(rows) == 1 and len(columns) == 1:
        body = _plain(rows[0][0])
    elif len(rows) == 1:
        body = ", ".join(f"{c}: {_plain(v)}" for c, v in zip(columns, rows[0], strict=False))
    else:
        body = "\n".join([" | ".join(columns), *(_table_line(row) for row in rows)])
    if truncated:
        if row_count > len(rows):
            body += f" (first {len(rows)} of {row_count} rows)"
        else:
            body += f" (first {len(rows)} rows; more exist)"
    return body


def _freeze(alias: str, query: str, found: dict[str, Any], piece: str) -> ResolvedInput:
    columns = _column_names(found.get("columns"))
    rows = [list(row) for row in found.get("rows") or []]
    source_truncated = bool(found.get("truncated"))
    reported = found.get("row_count")
    row_count = len(rows) if reported is None else int(reported)
    head = {"query": query, "columns": columns, "row_count": row_count, "computed_at": found.get("computed_at")}
    budget = MAX_INPUT_BYTES - max(len(_dump(head)), len(" | ".join(columns))) - 128
    kept: list[list[Any]] = []
    used = 0
    for row in rows:
        size = max(len(_dump(row)), len(_table_line(row))) + 1
        if used + size > budget:
            break
        kept.append(row)
        used += size
    truncated = source_truncated or len(kept) < len(rows) or row_count > len(kept)
    resolved = ResolvedInput(
        alias=alias,
        query=query,
        columns=columns,
        rows=kept,
        row_count=row_count,
        shown_rows=len(kept),
        source_truncated=source_truncated,
        truncated=truncated,
        computed_at=found.get("computed_at"),
        expires_at=found.get("expires_at"),
        result_id=found.get("result_id"),
        context_piece=piece,
        verification=_compact_verification(found.get("verification")),
    )
    resolved.serialized = render_text(columns, kept, row_count, truncated)
    return resolved


def resolve_input(
    artifact: dict,
    alias: str,
    query_name: str,
    result_id: str | None,
    reader: dict,
    http_request: Any = None,
    agent_id: str | None = None,
) -> ResolvedInput:
    from src.artifacts.audience import with_agent_owner
    from src.artifacts.filtered_runs import filtered_runs
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service
    from src.source_access.refusals import SourceAccessRefusal

    disclosed_to = with_agent_owner(reader, agent_id)
    live = attribute(live_data_service(), "action_inputs")
    mode = artifact.get("data_mode") or "none"
    if mode not in ("viewer", "shared"):
        raise _unavailable(alias, "this report has no live data")
    if query_name not in live.manifest(artifact).names:
        raise _unavailable(alias, "the query is no longer part of the report")
    try:
        if mode == "viewer":
            held = live.viewer_inspection_gate(artifact, reader, http_request)
            if held is not None:
                raise _unavailable(alias, held)
        else:
            live._require_audience(artifact, reader=disclosed_to)
        if result_id:
            found = _from_result_id(
                artifact, result_id, reader, http_request, live, filtered_runs("action_inputs"), disclosed_to
            )
        else:
            found = _from_snapshot(artifact, query_name, reader, live)
    except SourceAccessRefusal as exc:
        raise _unavailable(alias, "your access to this data is not available") from exc
    except ArtifactError as exc:
        if exc.code == "action_input_unavailable":
            raise
        raise _unavailable(alias, exc.message) from exc
    if found is None:
        raise _unavailable(alias, "no result is available")
    if found.get("query") != query_name:
        raise _unavailable(alias, "that result belongs to a different query")
    state = found.get("state", "ready")
    if state != "ready":
        raise _unavailable(alias, str(found.get("reason") or state))
    piece = found.get("result_id") or f"g{found.get('generation') or 0}:{found.get('computed_at') or ''}"
    resolved = _freeze(alias, query_name, found, str(piece))
    try:
        resolved.certified = live.certified_binding(artifact, query_name, found, reader)
    except Exception as exc:
        raise _unavailable(alias, "the certification behind this data could not be verified") from exc
    if mode == "viewer":
        try:
            resolved.bindings = live.entitlement_bindings(
                artifact, query_name, found, reader, runs=filtered_runs("action_inputs")
            )
        except Exception as exc:
            raise _unavailable(alias, "your access to this data could not be verified") from exc
    return resolved


def _from_result_id(
    artifact: dict, result_id: str, reader: dict, http_request: Any, live: Any, runs: Any, disclosed_to: Any
) -> dict[str, Any] | None:
    if (artifact.get("data_mode") or "none") == "viewer":
        try:
            found = live.get_viewer_result(artifact, result_id, reader, http_request=http_request)
        except ArtifactError:
            found = None
        if found is not None:
            return _with_verification(artifact, found, live)
    return runs.action_result(artifact, result_id, reader, disclosed_to=disclosed_to)


def _with_verification(artifact: dict, found: dict[str, Any], live: Any) -> dict[str, Any]:
    from src.artifacts import verified_metrics

    if found.get("verification") is not None or found.get("state", "ready") != "ready":
        return found
    try:
        verification = verified_metrics.evaluate(
            live.manifest(artifact).get(str(found.get("query"))),
            mode="viewer",
            row={
                "evidence": found.get("evidence"),
                "result_id": found.get("result_id"),
                "truncated": found.get("truncated"),
            },
            has_object=True,
            now=datetime.now(UTC),
        )
    except (ArtifactError, KeyError, TypeError, ValueError):
        return found
    return {**found, "verification": verification}


def _from_snapshot(artifact: dict, query_name: str, reader: dict, live: Any) -> dict[str, Any] | None:
    from src.artifacts import verified_metrics

    mode = artifact.get("data_mode") or "none"
    snapshot = live.snapshot(artifact, query_name, viewer=reader if mode == "viewer" else None)
    if snapshot is None:
        return None
    verification = snapshot.get("verification") or {}
    if verified_metrics.withholds_rows(verification):
        return {"query": query_name, "state": "withheld", "reason": verification.get("reason") or "withheld"}
    if snapshot.get("last_error"):
        return {"query": query_name, "state": "withheld", "reason": str(snapshot["last_error"])}
    return {
        "query": query_name,
        "state": "ready",
        "columns": snapshot.get("columns") or [],
        "rows": snapshot.get("rows") or [],
        "row_count": snapshot.get("row_count"),
        "truncated": snapshot.get("truncated"),
        "computed_at": snapshot.get("refreshed_at"),
        "expires_at": None,
        "result_id": snapshot.get("result_id") or verification.get("result_id"),
        "generation": snapshot.get("generation"),
        "verification": verification,
    }


def shared_context_key(inputs: list[ResolvedInput]) -> str:
    material = [[i.alias, i.query, i.context_piece] for i in sorted(inputs, key=lambda i: i.alias)]
    return hashlib.sha256(_dump(material).encode("utf-8")).hexdigest()[:32]
