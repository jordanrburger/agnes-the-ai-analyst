"""The OTLP trace collector's auth headers — a write-only vault secret.

  - GET    /api/admin/observability/otlp-headers   presence only (never a value)
  - PUT    /api/admin/observability/otlp-headers   set / rotate
  - DELETE /api/admin/observability/otlp-headers   clear

The value (``k1=v1,k2=v2``, parsed by
``src.observability.otel.parse_otlp_headers``) lives Fernet-encrypted in the
``otlp/headers`` vault row. It is read per export batch, so a PUT or DELETE
reaches the running exporter and the broker relay without a restart. Same
shape as ``app/api/artifacts_usage_telemetry_admin.py``'s headers endpoints.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.auth.access import require_admin
from app.secrets_vault import VaultKeyNotConfiguredError
from src.audit_helpers import log_safe
from src.observability.otel import HEADERS_SECRET_NAME, parse_otlp_headers
from src.repositories import system_secrets_repo

router = APIRouter(prefix="/api/admin/observability", tags=["admin-observability"])


class OtlpHeadersBody(BaseModel):
    value: str


class OtlpHeadersStatus(BaseModel):
    has_value: bool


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
