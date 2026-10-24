"""The OTLP trace collector's auth headers — a write-only vault secret — and
the admin UI's connection test and status for the trace export.

  - GET    /api/admin/observability/otlp-headers   presence only (never a value)
  - PUT    /api/admin/observability/otlp-headers   set / rotate
  - DELETE /api/admin/observability/otlp-headers   clear
  - POST   /api/admin/observability/otlp-test      send one synthetic span now
  - GET    /api/admin/observability/otlp-status    where export goes + content policy

The value (``k1=v1,k2=v2``, parsed by
``src.observability.otel.parse_otlp_headers``) lives Fernet-encrypted in the
``otlp/headers`` vault row. It is read per export batch, so a PUT or DELETE
reaches the running exporter and the broker relay without a restart. Same
shape as ``app/api/artifacts_usage_telemetry_admin.py``'s headers endpoints.
"""

from __future__ import annotations

import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.rate_limit import limiter as _rate_limiter
from app.auth.super_admin import require_super_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.observability import otel
from src.observability.content_policy import load_content_export_policy
from src.observability.otel import HEADERS_SECRET_NAME, parse_otlp_headers
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/observability", tags=["admin-observability"])


class OtlpHeadersBody(BaseModel):
    value: str


class OtlpHeadersStatus(BaseModel):
    has_value: bool


class OtlpTestResult(BaseModel):
    ok: bool
    status_code: int | None
    error: str | None
    duration_ms: int
    endpoint_host: str | None


class ContentExportSummary(BaseModel):
    mode: str
    requested_mode: str
    placement: str
    approved_by: str
    approved_at: str
    #: Whether a basis is recorded — never the basis text, which stays in
    #: ``instance.yaml`` (the startup audit row records the same boolean).
    basis_recorded: bool
    workloads: list[str]
    warnings: list[str]


class OtlpExportStatus(BaseModel):
    source: str | None
    #: The collector's host, never its full URL.
    endpoint_host: str | None
    #: ``observability.otlp.endpoint`` is set but refused or unreadable, so
    #: export is off.
    endpoint_refused: bool
    endpoint_pinned: bool
    headers_set: bool
    #: The vault row decrypts and is a safe header set (``True`` when absent).
    headers_valid: bool
    content_export: ContentExportSummary


@router.get("/otlp-headers", response_model=OtlpHeadersStatus)
def get_otlp_headers(user: dict = Depends(require_admin)) -> dict:
    """Presence only — never a value."""
    has_value = system_secrets_repo().has(HEADERS_SECRET_NAME)
    log_safe(user_id=user.get("id"), action="observability.otlp_headers.read", resource=HEADERS_SECRET_NAME)
    return {"has_value": has_value}


@router.put("/otlp-headers", status_code=204)
def set_otlp_headers(body: OtlpHeadersBody, user: dict = Depends(require_super_admin)) -> None:
    """Store (or rotate) the vault row. Write-only: ``value`` is never echoed
    back or logged. A value with no ``key=value`` pair, a key that is not an
    HTTP token, or a value that is not printable ASCII without surrounding
    space (a pasted ``%0D%0A`` decodes to a real CRLF) is refused before
    anything is stored."""
    from src.artifacts.usage_telemetry import InvalidHeaders, validate_headers

    if not body.value or not body.value.strip():
        raise HTTPException(status_code=400, detail="headers value required")
    headers = parse_otlp_headers(body.value)
    try:
        if not headers:
            raise InvalidHeaders()
        validate_headers(headers)
    except InvalidHeaders as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    try:
        system_secrets_repo().upsert(HEADERS_SECRET_NAME, body.value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    log_safe(user_id=user["id"], action="observability.otlp_headers.set", resource=HEADERS_SECRET_NAME)


@router.delete("/otlp-headers", status_code=204)
def delete_otlp_headers(user: dict = Depends(require_super_admin)) -> None:
    system_secrets_repo().delete(HEADERS_SECRET_NAME)
    log_safe(user_id=user["id"], action="observability.otlp_headers.clear", resource=HEADERS_SECRET_NAME)


def _host(url: str | None) -> str | None:
    try:
        return urlsplit(url).hostname if url else None
    except ValueError:
        return None


def _test_target() -> tuple[str | None, otel.ExportTarget | None]:
    raw = otel._endpoint_setting()
    if raw is None:
        return "observability.otlp.endpoint cannot be read", None
    if not raw:
        return "no collector configured: set observability.otlp.endpoint", None
    refusal = otel.instance_endpoint_refusal(raw)
    if refusal is not None:
        return f"observability.otlp.endpoint {refusal}", None
    headers = otel.configured_headers()
    if headers is None:
        unreadable = f"the {HEADERS_SECRET_NAME} vault row cannot be read or is not a valid header set"
        return unreadable, otel.ExportTarget(raw)
    return None, otel.ExportTarget(raw, tuple(sorted(headers.items())), otel.endpoint_pinned(raw))


@router.post("/otlp-test", response_model=OtlpTestResult)
@_rate_limiter.limit("20/hour")
def send_otlp_test(request: Request, user: dict = Depends(require_admin)) -> dict:
    """Send ONE synthetic span (``agnes.otlp.connection_test``) to the
    instance's collector with the vault headers, through the same SSRF-safe
    client as the exporter, and report how it was taken. ``200`` whatever the
    collector said — the result is the answer, never an API error. 20 per
    hour per client (``429``)."""
    from src.observability import otel_export

    started = time.monotonic()
    error, target = _test_target()
    status_code: int | None = None
    if error is None and target is not None:
        status_code, error = otel_export.send_test_span(
            f"{target.endpoint}/v1/traces",
            dict(target.headers),
            otel._build_resource(None),
            otel.EXPORT_TIMEOUT_SECONDS,
            **target.guard_options(),
        )
    result = {
        "ok": error is None,
        "status_code": status_code,
        "error": error,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "endpoint_host": _host(target.endpoint if target is not None else None),
    }
    log_safe(
        user_id=user["id"],
        action="observability.otlp_test",
        resource="observability:otlp",
        params={"ok": result["ok"], "status_code": status_code, "endpoint_host": result["endpoint_host"]},
    )
    return result


@router.get("/otlp-status", response_model=OtlpExportStatus)
def get_otlp_status(user: dict = Depends(require_admin)) -> dict:
    """Where trace export goes (by host) and the effective content-export
    policy, read-only: the policy is a recorded consent decision and changes
    only in ``instance.yaml``. ``source`` is ``instance`` while
    ``observability.otlp.endpoint`` names a collector export may send to,
    else ``None``. ``endpoint_pinned`` says the deployment pins that endpoint
    with ``AGNES_CONFIG_ENDPOINT_LOCKS``, which lets it be a private network
    address."""
    setting = otel._endpoint_setting()
    endpoint = setting if setting and otel.instance_endpoint_refusal(setting) is None else None
    policy = load_content_export_policy()
    log_safe(user_id=user.get("id"), action="observability.otlp_status.read", resource="observability:otlp")
    return {
        "source": "instance" if endpoint else None,
        "endpoint_host": _host(endpoint),
        "endpoint_refused": setting != "" and endpoint is None,
        "endpoint_pinned": otel.endpoint_pinned(setting) if setting else False,
        "headers_set": system_secrets_repo().has(HEADERS_SECRET_NAME),
        "headers_valid": otel.configured_headers() is not None,
        "content_export": {
            "mode": policy.mode,
            "requested_mode": policy.requested_mode,
            "placement": policy.placement,
            "approved_by": policy.approved_by,
            "approved_at": policy.approved_at,
            "basis_recorded": bool(policy.basis),
            "workloads": list(policy.workloads),
            "warnings": list(policy.warnings),
        },
    }
