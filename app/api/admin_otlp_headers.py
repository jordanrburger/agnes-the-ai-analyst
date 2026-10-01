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

import os
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.rate_limit import limiter as _rate_limiter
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
    #: ``instance`` (``observability.otlp.endpoint``), ``environment`` (the
    #: deprecated ``OTEL_EXPORTER_OTLP_*`` fallback), or ``None`` (off).
    source: str | None
    #: The collector's host, never its full URL.
    endpoint_host: str | None
    #: ``observability.otlp.endpoint`` is set but refused or unreadable, so
    #: export is off.
    endpoint_refused: bool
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
def set_otlp_headers(body: OtlpHeadersBody, user: dict = Depends(require_admin)) -> None:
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
def delete_otlp_headers(user: dict = Depends(require_admin)) -> None:
    system_secrets_repo().delete(HEADERS_SECRET_NAME)
    log_safe(user_id=user["id"], action="observability.otlp_headers.clear", resource=HEADERS_SECRET_NAME)


_ENVIRONMENT_FALLBACK_ERROR = (
    "trace export is configured by the deprecated OTEL_EXPORTER_OTLP_* variables; "
    "set observability.otlp.endpoint to test it here"
)


def _host(url: str | None) -> str | None:
    try:
        return urlsplit(url).hostname if url else None
    except ValueError:
        return None


def _test_refusal() -> tuple[str | None, str | None, dict[str, str] | None]:
    """``(error, endpoint, headers)`` — an error when there is nothing the
    test may send to, else the instance collector and its vault headers."""
    raw = otel._config_endpoint()
    if raw is None:
        return "observability.otlp.endpoint cannot be read", None, None
    raw = raw.strip().rstrip("/")
    if not raw:
        if otel._environment_configured():
            return _ENVIRONMENT_FALLBACK_ERROR, None, None
        return "no collector configured: set observability.otlp.endpoint", None, None
    refusal = otel.endpoint_refusal(raw)
    if refusal is not None:
        return f"observability.otlp.endpoint {refusal}", None, None
    headers = otel.configured_headers()
    if headers is None:
        return f"the {HEADERS_SECRET_NAME} vault row cannot be read or is not a valid header set", raw, None
    return None, raw, headers


@router.post("/otlp-test", response_model=OtlpTestResult)
@_rate_limiter.limit("20/hour")
def send_otlp_test(request: Request, user: dict = Depends(require_admin)) -> dict:
    """Send ONE synthetic span (``agnes.otlp.connection_test``) to the
    instance's collector with the vault headers, through the same SSRF-safe
    client as the exporter, and report how it was taken. ``200`` whatever the
    collector said — the result is the answer, never an API error. Only the
    instance's own configuration is tested; the deprecated environment
    fallback is named, not sent to. 20 per hour per client (``429``)."""
    from src.observability import otel_export

    started = time.monotonic()
    error, endpoint, headers = _test_refusal()
    status_code: int | None = None
    if error is None and endpoint is not None and headers is not None:
        status_code, error = otel_export.send_test_span(
            f"{endpoint}/v1/traces", headers, otel._build_resource(None), otel.EXPORT_TIMEOUT_SECONDS
        )
    result = {
        "ok": error is None,
        "status_code": status_code,
        "error": error,
        "duration_ms": int((time.monotonic() - started) * 1000),
        "endpoint_host": _host(endpoint),
    }
    log_safe(
        user_id=user["id"],
        action="observability.otlp_test",
        resource="observability:otlp",
        params={"ok": result["ok"], "status_code": status_code, "endpoint_host": result["endpoint_host"]},
    )
    return result


def _sendable_header_set(raw: str) -> bool:
    """Whether the SDK exporter the fallback builds would send every header
    of an ``OTEL_EXPORTER_OTLP_*HEADERS`` value. Parsed the way the SDK
    parses it (it trims whitespace around a value and silently DROPS a pair
    it cannot parse, such as a name with a ``/``), then checked the way
    Requests and ``http.client`` check a header before sending. Asking the
    libraries themselves keeps the status from disagreeing with the
    exporter."""
    import http.client

    from opentelemetry.util.re import parse_env_headers
    from requests.exceptions import InvalidHeader  # type: ignore[import-untyped]
    from requests.utils import check_header_validity  # type: ignore[import-untyped]

    pairs = [pair for pair in raw.split(",") if pair.strip()]
    if not pairs or any(not parse_env_headers(pair, liberal=True) for pair in pairs):
        return False
    headers = parse_env_headers(raw, liberal=True)
    try:
        for name, value in headers.items():
            check_header_validity((name, value))
            if not http.client._is_legal_header_name(name.encode("latin-1")):  # type: ignore[attr-defined]
                return False
            if http.client._is_illegal_header_value(value.encode("latin-1")):  # type: ignore[attr-defined]
                return False
    except (InvalidHeader, UnicodeEncodeError):
        return False
    return True


#: The per-signal headers variable the SDK's trace exporter reads before
#: ``OTEL_EXPORTER_OTLP_HEADERS``.
_TRACES_HEADERS_VAR = "OTEL_EXPORTER_OTLP_TRACES_HEADERS"


@router.get("/otlp-status", response_model=OtlpExportStatus)
def get_otlp_status(user: dict = Depends(require_admin)) -> dict:
    """Where trace export goes (by host) and the effective content-export
    policy, read-only: the policy is a recorded consent decision and changes
    only in ``instance.yaml``."""
    is_set, endpoint = otel._instance_endpoint()
    source: str | None = None
    host: str | None = None
    if is_set and endpoint is not None:
        source, host = "instance", _host(endpoint)
    elif not is_set and otel._environment_configured():
        source = "environment"
        # The SDK exporter the fallback builds prefers the per-signal
        # variables, so the status names what it actually sends to.
        host = _host(
            os.environ.get(otel.TRACES_ENDPOINT_VAR, "").strip() or os.environ.get(otel.ENDPOINT_VAR, "").strip()
        )
    if source == "environment":
        raw_headers = os.environ.get(_TRACES_HEADERS_VAR, "").strip() or os.environ.get(otel.HEADERS_VAR, "").strip()
        headers_set = bool(raw_headers)
        headers_valid = not raw_headers or _sendable_header_set(raw_headers)
    else:
        headers_set = system_secrets_repo().has(HEADERS_SECRET_NAME)
        headers_valid = otel.configured_headers() is not None
    policy = load_content_export_policy()
    log_safe(user_id=user.get("id"), action="observability.otlp_status.read", resource="observability:otlp")
    return {
        "source": source,
        "endpoint_host": host,
        "endpoint_refused": is_set and endpoint is None,
        "headers_set": headers_set,
        "headers_valid": headers_valid,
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
