from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.artifacts.errors import QuotaExceeded
from src.audit_helpers import log_safe
from src.product_events import emit, sink
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/product-events", tags=["product-events"])

TEST_QUOTA_SCOPE = "product_events_test"
MAX_TESTS_PER_HOUR = 20
BACKFILL_KIND = "product-events-backfill"
DEFAULT_EXPORT_DAYS = 30
EXPORT_CHUNK_CHARS = 1 << 16
VAULT_KEY_HINT = "set AGNES_VAULT_KEY on the server before storing secrets"

PATH_SEGMENT_RE = re.compile(r"[A-Za-z0-9._~-]{8,128}")
DOT_SEGMENTS = (".", "..")


class ProductEventsSecretBody(BaseModel):
    value: str


class ProductEventsSecretPresence(BaseModel):
    has_value: bool


class ProductEventsTestResult(BaseModel):
    status_code: int | None
    ok: bool
    error: str | None
    duration_ms: int


class ProductEventsBackfillAccepted(BaseModel):
    job_id: str


class ProductEventsStatus(BaseModel):
    enabled: bool
    endpoint_host: str | None
    auth_header_set: bool
    endpoint_secret_set: bool
    instance: str
    crm_account_id: str | None
    queued: int
    oldest_pending_at: datetime | None
    last_flush_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    paused: bool
    rejected: int
    delivery: Literal["ok", "stalled"]
    reason: str | None
    counts_24h: dict[str, int]


def repo_dependency() -> Any:
    from src.repositories import product_events_repo

    return product_events_repo()


def bump_hourly_counter(scope: str, key: str) -> int:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        return repo.bump_counter(conn, scope, key, datetime.now(UTC).strftime("%Y-%m-%dT%H"))


def _aware(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _delivery(
    cfg: dict[str, Any], state: dict[str, Any], backlog: dict[str, Any], now: datetime
) -> tuple[str, str | None]:
    if cfg["enabled"]:
        return sink.delivery_status(state, backlog, cfg["flush_interval_s"], now)
    if backlog["count"]:
        return "stalled", "disabled"
    return "ok", None


@router.get("/status", response_model=ProductEventsStatus)
def product_events_status(user: dict = Depends(require_admin), repo: Any = Depends(repo_dependency)) -> dict:
    """Delivery health: whether reporting is on, the receiver's host (never the
    full URL: it can carry a secret path segment), whether the two vault
    secrets are set, and the outbox and delivery state."""
    cfg = sink.settings()
    now = datetime.now(UTC)
    state = repo.state()
    backlog = repo.backlog()
    delivery, reason = _delivery(cfg, state, backlog, now)
    vault = system_secrets_repo()
    log_safe(user_id=user.get("id"), action="product_events.status.read", resource="product_events")
    return {
        "enabled": bool(cfg["enabled"]),
        "endpoint_host": urlparse(cfg["endpoint"]).hostname if cfg["endpoint"] else None,
        "auth_header_set": vault.has(sink.AUTH_HEADER_SECRET),
        "endpoint_secret_set": vault.has(sink.ENDPOINT_SECRET),
        "instance": cfg["instance_slug"] or emit.instance_slug(),
        "crm_account_id": cfg["crm_account_id"] or None,
        "queued": backlog["count"],
        "oldest_pending_at": backlog["oldest_pending_at"],
        "last_flush_at": state["last_flush_at"],
        "last_success_at": state["last_success_at"],
        "last_error": state["last_error"],
        "paused": bool(state["paused"]),
        "rejected": int(state.get("rejected_records") or 0),
        "delivery": delivery,
        "reason": reason,
        "counts_24h": repo.counts_since(now - timedelta(hours=24)),
    }


@router.post("/send-test", response_model=ProductEventsTestResult)
def send_product_events_test(user: dict = Depends(require_admin), repo: Any = Depends(repo_dependency)) -> dict:
    """Post one synthetic `product.test` event to the receiver now and report
    how it took it: `200` whatever the receiver said. It never touches the
    outbox, so it works while reporting is off. A passing test clears the
    recorded error and resumes a paused flush. 20 per admin per hour."""
    used = bump_hourly_counter(TEST_QUOTA_SCOPE, f"{TEST_QUOTA_SCOPE}:{user['id']}")
    if used > MAX_TESTS_PER_HOUR:
        raise HTTPException(
            status_code=429,
            detail={
                "error": str(QuotaExceeded(f"hourly product-event test limit ({MAX_TESTS_PER_HOUR}) reached")),
                "hint": "try again within the hour",
            },
        )
    result = sink.send_test()
    if result["ok"]:
        repo.set_state(
            last_success_at=datetime.now(UTC), clear_error=True, paused=False, consecutive_exhausted_batches=0
        )
    else:
        repo.set_state(last_error=result["error"])
    log_safe(
        user_id=user["id"],
        action="product_events.test",
        resource="product_events",
        params={"ok": result["ok"], "status_code": result["status_code"]},
    )
    return result


FORMULA_PREFIXES = ("=", "+", "-", "@")


def _csv_cell(column: str, value: Any) -> Any:
    if column == "attrs":
        return json.dumps(value, separators=(",", ":"))
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str) and value[:1] in FORMULA_PREFIXES:
        return "'" + value
    return value


def _csv_stream(wires: Iterable[dict[str, Any]]) -> Iterator[str]:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(sink.WIRE_COLUMNS)
    yield buffer.getvalue()
    for wire in wires:
        buffer.seek(0)
        buffer.truncate(0)
        writer.writerow([_csv_cell(column, wire[column]) for column in sink.WIRE_COLUMNS])
        yield buffer.getvalue()


def _ndjson_stream(wires: Iterable[dict[str, Any]]) -> Iterator[str]:
    for wire in wires:
        yield json.dumps(wire, separators=(",", ":")) + "\n"


def _in_chunks(pieces: Iterable[str]) -> Iterator[str]:
    pending: list[str] = []
    size = 0
    for piece in pieces:
        pending.append(piece)
        size += len(piece)
        if size >= EXPORT_CHUNK_CHARS:
            yield "".join(pending)
            pending, size = [], 0
    if pending:
        yield "".join(pending)


@router.get(
    "/export",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "One row per event in the wire format, newline-delimited JSON or CSV.",
            "content": {"application/x-ndjson": {}, "text/csv": {}},
        }
    },
)
def export_product_events(
    since: datetime | None = None,
    until: datetime | None = None,
    format: Literal["ndjson", "csv"] = "ndjson",
    user: dict = Depends(require_admin),
    repo: Any = Depends(repo_dependency),
) -> StreamingResponse:
    """Stream the recorded events whose `occurred_at` falls in `[since, until)`
    (default: the last 30 days) in the columns the receiver gets, with the same
    `include_person` rule applied."""
    now = datetime.now(UTC)
    window_end = _aware(until) if until is not None else now
    window_start = _aware(since) if since is not None else now - timedelta(days=DEFAULT_EXPORT_DAYS)
    include_person = bool(sink.settings()["include_person"])
    wires = (
        sink.wire_row(row, include_person=include_person)
        for row in repo.export_rows(since=window_start, until=window_end)
    )
    log_safe(
        user_id=user.get("id"),
        action="product_events.export",
        resource="product_events",
        params={"since": window_start.isoformat(), "until": window_end.isoformat(), "format": format},
    )
    if format == "csv":
        return StreamingResponse(
            _in_chunks(_csv_stream(wires)),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=product_events.csv"},
        )
    return StreamingResponse(
        _in_chunks(_ndjson_stream(wires)),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": "attachment; filename=product_events.ndjson"},
    )


@router.post("/backfill", status_code=202, response_model=ProductEventsBackfillAccepted)
def backfill_product_events(
    since: datetime,
    until: datetime | None = None,
    user: dict = Depends(require_admin),
    repo: Any = Depends(repo_dependency),
) -> dict:
    """Queue the backfill of events from existing history for `[since, until)`.
    `until` defaults to the moment reporting first went live and may only lower
    that bound. `409` while a backfill is queued or running."""
    from src.repositories import jobs_repo

    live_since = repo.state().get("live_since")
    if live_since is None:
        raise HTTPException(status_code=422, detail={"error": "not_live_yet"})
    live_since = _aware(live_since)
    window_end = _aware(until) if until is not None else live_since
    if window_end > live_since:
        raise HTTPException(
            status_code=422, detail={"error": "until_after_live_since", "live_since": live_since.isoformat()}
        )
    jobs = jobs_repo()
    counts = jobs.counts_by_kind([BACKFILL_KIND])[BACKFILL_KIND]
    conflict = HTTPException(status_code=409, detail={"error": "backfill_running"})
    if counts["queued"] or counts["running"]:
        raise conflict
    payload = {"since": _aware(since).isoformat(), "until": window_end.isoformat()}
    job = jobs.enqueue(BACKFILL_KIND, payload, idempotency_key=BACKFILL_KIND)
    if job is None or job.get("deduped"):
        raise conflict
    job_id = str(job["id"])
    log_safe(
        user_id=user["id"],
        action="product_events.backfill",
        resource="product_events",
        params={**payload, "job_id": job_id},
    )
    return {"job_id": job_id}


def _required(value: str) -> str:
    text = value.strip()
    if not text:
        raise HTTPException(status_code=400, detail={"error": "value_required"})
    return text


def _header_line(value: str) -> str:
    line = _required(value)
    try:
        sink.parse_header_line(line)
    except sink.InvalidHeaders:
        raise HTTPException(status_code=422, detail={"error": "invalid_header_line"}) from None
    return line


def _path_segment(value: str) -> str:
    segment = _required(value)
    if segment in DOT_SEGMENTS or not PATH_SEGMENT_RE.fullmatch(segment):
        raise HTTPException(status_code=422, detail={"error": "invalid_path_segment"})
    return segment


def _store_secret(name: str, value: str, action: str, user: dict) -> None:
    try:
        system_secrets_repo().upsert(name, value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409, detail={"error": "vault_key_not_configured", "hint": VAULT_KEY_HINT}
        ) from exc
    sink.resume()
    log_safe(user_id=user["id"], action=action, resource=name, params={})


def _clear_secret(name: str, action: str, user: dict) -> None:
    system_secrets_repo().delete(name)
    log_safe(user_id=user["id"], action=action, resource=name, params={})


def _secret_presence(name: str, action: str, user: dict) -> dict:
    present = system_secrets_repo().has(name)
    log_safe(user_id=user.get("id"), action=action, resource=name, params={})
    return {"has_value": present}


@router.get("/auth-header", response_model=ProductEventsSecretPresence)
def get_auth_header(user: dict = Depends(require_admin), _repo: Any = Depends(repo_dependency)) -> dict:
    """Presence only, never a value."""
    return _secret_presence(sink.AUTH_HEADER_SECRET, "product_events.auth_header.read", user)


@router.put("/auth-header", status_code=204)
def set_auth_header(
    body: ProductEventsSecretBody, user: dict = Depends(require_super_admin), _repo: Any = Depends(repo_dependency)
) -> None:
    """Store or rotate the receiver's auth header, one `Name: value` line, in
    the vault. Write-only: the value is never returned or audited."""
    _store_secret(sink.AUTH_HEADER_SECRET, _header_line(body.value), "product_events.auth_header.set", user)


@router.delete("/auth-header", status_code=204)
def clear_auth_header(user: dict = Depends(require_super_admin), _repo: Any = Depends(repo_dependency)) -> None:
    _clear_secret(sink.AUTH_HEADER_SECRET, "product_events.auth_header.clear", user)


@router.get("/endpoint-secret", response_model=ProductEventsSecretPresence)
def get_endpoint_secret(user: dict = Depends(require_admin), _repo: Any = Depends(repo_dependency)) -> dict:
    """Presence only, never a value."""
    return _secret_presence(sink.ENDPOINT_SECRET, "product_events.endpoint_secret.read", user)


@router.put("/endpoint-secret", status_code=204)
def set_endpoint_secret(
    body: ProductEventsSecretBody, user: dict = Depends(require_super_admin), _repo: Any = Depends(repo_dependency)
) -> None:
    """Store or rotate the secret appended to the endpoint as its last path
    segment, for receivers whose URL carries the credential. One URL path
    segment; write-only: the value is never returned or audited."""
    _store_secret(sink.ENDPOINT_SECRET, _path_segment(body.value), "product_events.endpoint_secret.set", user)


@router.delete("/endpoint-secret", status_code=204)
def clear_endpoint_secret(user: dict = Depends(require_super_admin), _repo: Any = Depends(repo_dependency)) -> None:
    _clear_secret(sink.ENDPOINT_SECRET, "product_events.endpoint_secret.clear", user)
