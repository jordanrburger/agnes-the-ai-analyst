"""Workspace usage telemetry — admin vault headers, "Send test" and status
(design 2026-09-26 §2, Task 4).

  - GET/PUT/DELETE /api/admin/artifacts/usage-telemetry/headers — the OTLP
    auth headers, a write-only vault secret (``artifacts/usage_telemetry_headers``,
    ``k1=v1,k2=v2`` form). Same shape as ``app/api/admin_slack_secrets.py``:
    a value is never returned and never audited in clear.
  - POST /api/admin/artifacts/usage-telemetry/test — sends one synthetic
    OTLP record now and reports how the receiver took it. Rate limited per
    admin per hour.
  - GET /api/admin/artifacts/usage-telemetry/status — delivery health:
    backlog, oldest pending, last success/error, paused. Postgres-only
    (``artifacts_repo()`` resolves first, same fail-clean contract as
    ``app/api/artifacts_admin.py``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/artifacts/usage-telemetry", tags=["artifacts"])

#: The vault row the OTLP auth headers live in (``k1=v1,k2=v2``, parsed by
#: ``src.observability.otel.parse_otlp_headers``, same as
#: ``OTEL_EXPORTER_OTLP_HEADERS``).
_HEADERS_SECRET_NAME = "artifacts/usage_telemetry_headers"

#: Per-admin hourly cap on "Send test" — an arbitrary-ish outbound request
#: (the endpoint is admin-configured, not attacker-supplied, but still an
#: outbound request an admin could otherwise fire in a loop). Same cap and
#: reasoning as ``artifacts.limits.max_webhook_tests_per_hour``.
_MAX_TESTS_PER_HOUR = 20


def _repo() -> Any:
    from src.repositories import artifacts_repo

    return artifacts_repo()


class TelemetryHeadersBody(BaseModel):
    value: str


class TelemetryHeadersStatus(BaseModel):
    has_value: bool


class TelemetryTestResult(BaseModel):
    status_code: int | None
    ok: bool
    error: str | None
    duration_ms: int


class TelemetryStatus(BaseModel):
    enabled: bool
    endpoint_host: str | None
    headers_set: bool
    backlog: int
    oldest_pending_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    paused: bool
    #: Cumulative records the collector rejected via OTLP ``partialSuccess``
    #: (delivered, never retried: the OTLP spec forbids it).
    rejected_records: int = 0


@router.get("/headers", response_model=TelemetryHeadersStatus)
def get_telemetry_headers(user: dict = Depends(require_admin)) -> dict:
    """Presence only — never a value."""
    has_value = system_secrets_repo().has(_HEADERS_SECRET_NAME)
    log_safe(user_id=user.get("id"), action="artifact.usage_telemetry.headers.read", resource=_HEADERS_SECRET_NAME)
    return {"has_value": has_value}


@router.put("/headers", status_code=204)
def set_telemetry_headers(body: TelemetryHeadersBody, user: dict = Depends(require_super_admin)) -> None:
    """Store (or rotate) the vault row. Write-only — ``value`` is never
    echoed back or logged.

    Parsed and validated BEFORE storing (``src.artifacts.usage_telemetry.
    validate_headers``): a non-token key, or a key/value containing a
    control character (CR, LF, NUL, ...) — e.g. a pasted ``%0D%0A`` that
    ``parse_otlp_headers`` decodes back to a real CRLF — is refused with a
    generic 422 rather than ever being stored. See
    ``src/artifacts/usage_telemetry.py``'s module docstring for why: an
    unsafe value stored here would otherwise resurface, quoted verbatim by
    the underlying HTTP client's own error, in ``/test``'s response,
    ``/status``'s ``last_error`` and the admin page.
    """
    from src.artifacts.usage_telemetry import InvalidHeaders, validate_headers
    from src.observability.otel import parse_otlp_headers

    if not body.value or not body.value.strip():
        raise HTTPException(status_code=400, detail="headers value required")
    try:
        validate_headers(parse_otlp_headers(body.value))
    except InvalidHeaders as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        system_secrets_repo().upsert(_HEADERS_SECRET_NAME, body.value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="artifact.usage_telemetry.headers.set", resource=_HEADERS_SECRET_NAME)


@router.delete("/headers", status_code=204)
def delete_telemetry_headers(user: dict = Depends(require_super_admin)) -> None:
    system_secrets_repo().delete(_HEADERS_SECRET_NAME)
    log_safe(user_id=user["id"], action="artifact.usage_telemetry.headers.clear", resource=_HEADERS_SECRET_NAME)


def _resource() -> dict:
    """The resource attributes every usage-telemetry payload carries — one
    definition, shared with the flush (``src.artifacts.usage_telemetry``)."""
    from src.artifacts.usage_telemetry import resource_attributes

    return resource_attributes()


def _synthetic_payload() -> dict:
    from src.artifacts.usage_telemetry import build_otlp_payload

    now = datetime.now(UTC)
    return build_otlp_payload(
        [
            {
                "timestamp": now,
                "body": "usage-telemetry connectivity test",
                "attributes": {"event.name": "agnes.artifacts.usage_telemetry.test"},
            }
        ],
        _resource(),
    )


@router.post("/test", response_model=TelemetryTestResult)
def send_telemetry_test(user: dict = Depends(require_admin), repo: Any = Depends(_repo)) -> dict:
    """Send ONE synthetic OTLP record now and report how the receiver took
    it — ``200`` whether or not the receiver accepted it, mirroring
    ``ArtifactsService.send_test_webhook``'s contract (the result IS the
    answer, never an API error). A passing test clears any recorded
    delivery error and un-pauses the flush worker (Task 5)."""
    from src.artifacts.errors import QuotaExceeded
    from src.artifacts.usage_telemetry import send_batch

    actor_key = f"usage_telemetry_test:{user['id']}"
    with repo.engine.begin() as conn:
        used = repo.bump_counter(conn, "usage_telemetry_test", actor_key, _utc_hour())
    if used > _MAX_TESTS_PER_HOUR:
        raise HTTPException(
            status_code=429,
            detail={
                "error": str(QuotaExceeded(f"hourly telemetry test limit ({_MAX_TESTS_PER_HOUR}) reached")),
                "hint": "try again within the hour",
            },
        )

    result = send_batch(_synthetic_payload())
    rejected = int(result.pop("rejected_records", 0) or 0)
    rejection_error = result.pop("rejection_error", None)
    if result["ok"] and rejected:
        # The test's ONLY record was refused by the collector (OTLP
        # partialSuccess): the test did not pass. Reported as ok=false with
        # the collector's reason, counted, and it does NOT resume a paused
        # flush or stamp a success — only a test the collector accepted does.
        repo.record_usage_telemetry_rejected(count=rejected, error=rejection_error)
        result["ok"] = False
        result["error"] = rejection_error
    elif result["ok"]:
        repo.set_usage_telemetry_state(
            last_success_at=datetime.now(UTC), clear_error=True, paused=False, consecutive_exhausted_batches=0
        )
    else:
        repo.set_usage_telemetry_state(last_error=result["error"])
    log_safe(
        user_id=user["id"],
        action="artifact.usage_telemetry.test",
        resource="usage_telemetry",
        params={"ok": result["ok"], "status_code": result["status_code"]},
    )
    return result


def _utc_hour() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


@router.get("/status", response_model=TelemetryStatus, response_model_exclude_unset=True)
def telemetry_status(user: dict = Depends(require_admin), repo: Any = Depends(_repo)) -> dict:
    """Delivery health: whether the feature is on, the endpoint's host
    (never the full URL — a query string on a collector URL could carry a
    token), whether auth headers are set, and the outbox/state numbers."""
    from urllib.parse import urlparse

    from app.instance_config import artifacts_config

    cfg = artifacts_config().get("usage_telemetry") or {}
    endpoint = str(cfg.get("endpoint") or "")
    backlog = repo.usage_events_backlog()
    state = repo.usage_telemetry_state()
    log_safe(user_id=user.get("id"), action="artifact.usage_telemetry.status.read", resource="usage_telemetry")
    return {
        "enabled": bool(cfg.get("enabled")),
        "endpoint_host": (urlparse(endpoint).hostname if endpoint else None),
        "headers_set": system_secrets_repo().has(_HEADERS_SECRET_NAME),
        "backlog": backlog["count"],
        "oldest_pending_at": backlog["oldest_pending_at"],
        "last_success_at": state["last_success_at"],
        "last_error": state["last_error"],
        "paused": state["paused"],
        "rejected_records": int(state.get("rejected_records") or 0),
    }
