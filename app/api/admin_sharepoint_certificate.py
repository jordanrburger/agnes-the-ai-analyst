from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.api.admin_sharepoint import _require_sharepoint_enabled, _sharepoint_connection_or_404
from app.auth.access import require_admin
from connectors.sharepoint.graph_client import certificate_metadata, generate_certificate
from connectors.sharepoint.settings import (
    SharePointSettingsError,
    certificate_filename,
    resolve_sharepoint_settings,
    server_certificate_in_use,
    stored_certificate_pem,
)
from src.audit_helpers import log_safe
from src.repositories import connection_secrets_repo

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/admin/sharepoint",
    tags=["admin"],
    dependencies=[Depends(_require_sharepoint_enabled)],
)

UNRESOLVED_REASON = "sharepoint_cert_unresolved: the tenant ID, client ID or credential is not set up yet"

_generation_locks: dict[str, asyncio.Lock] = {}


def _uses_client_secret(row: dict[str, Any]) -> bool:
    return str((row.get("config") or {}).get("auth_method") or "certificate").strip() == "client_secret"


@router.get("/connections/{connection_id}/certificate")
def certificate(connection_id: str, _user: dict = Depends(require_admin)) -> dict[str, Any]:
    """Certificate metadata for the connection's stored PEM: thumbprints, subject,
    issuer, validity and the public certificate. Never the private key; a missing
    or unreadable certificate is ``certificate: null`` with a ``reason``."""
    row = _sharepoint_connection_or_404(connection_id)
    if _uses_client_secret(row):
        return {"certificate": None, "reason": "client_secret_auth"}
    try:
        settings = resolve_sharepoint_settings(row)
    except SharePointSettingsError:
        logger.info("sharepoint certificate for connection %s does not resolve", connection_id, exc_info=True)
        stored = stored_certificate_pem(row)
        if stored:
            return {**certificate_metadata(stored), "filename": certificate_filename(row)}
        return {"certificate": None, "reason": UNRESOLVED_REASON}
    return {**certificate_metadata(settings.private_key), "filename": certificate_filename(row)}


class GenerateCertificateBody(BaseModel):
    replace: bool = False


class GeneratedCertificate(BaseModel):
    certificate_pem: str
    filename: str
    thumbprint_sha1_hex: str | None
    thumbprint_x5t: str | None
    subject: str | None
    not_after: str | None
    replaced: bool


def _credential_exists() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "error": "credential_exists",
            "message": (
                "This connection already has a credential. Replace it to generate a new one "
                "(--replace on the CLI); the client's IT must then upload the new certificate before "
                "the connection works again."
            ),
        },
    )


def _has_credential(connection_id: str, row: dict[str, Any]) -> bool:
    return bool(connection_secrets_repo().has(connection_id)) or server_certificate_in_use(row)


def _store(connection_id: str, combined_pem: str, replace: bool) -> None:
    from app.api.admin_source_connections import refresh_chat_tools_copy
    from app.secrets_vault import VaultKeyNotConfiguredError, can_store_secrets

    vault_missing = HTTPException(
        status_code=409,
        detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
    )
    if not can_store_secrets():
        raise vault_missing
    repo = connection_secrets_repo()
    try:
        if replace:
            repo.upsert(connection_id, combined_pem)
        elif not repo.insert_if_absent(connection_id, combined_pem):
            raise _credential_exists()
    except VaultKeyNotConfiguredError as exc:
        raise vault_missing from exc
    refresh_chat_tools_copy(connection_id, combined_pem)


@router.post("/connections/{connection_id}/certificate", response_model=GeneratedCertificate, status_code=201)
async def generate_connection_certificate(
    connection_id: str,
    body: GenerateCertificateBody | None = None,
    user: dict = Depends(require_admin),
) -> GeneratedCertificate:
    """Generate the connection's certificate and private key on the server.

    The key is stored write-only in the connection's vault slot; the response
    carries only the public certificate to upload to the Entra app
    registration. Works before the tenant and client IDs are known.
    """
    replace = bool(body and body.replace)
    row = await run_in_threadpool(_sharepoint_connection_or_404, connection_id)
    if _uses_client_secret(row):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "client_secret_auth",
                "message": "This connection signs in with a client secret, so it has no certificate to generate.",
            },
        )
    lock = _generation_locks.setdefault(connection_id, asyncio.Lock())
    async with lock:
        replaced = await run_in_threadpool(_has_credential, connection_id, row)
        if replaced and not replace:
            raise _credential_exists()
        combined_pem, certificate_pem = await run_in_threadpool(
            generate_certificate, f"agnes-sharepoint-{connection_id}"[:64]
        )
        await run_in_threadpool(_store, connection_id, combined_pem, replace)
    metadata = (await run_in_threadpool(certificate_metadata, certificate_pem))["certificate"] or {}
    await run_in_threadpool(
        log_safe,
        user_id=user.get("id"),
        action="sharepoint_connection.certificate_generate",
        resource=f"source_connection:{connection_id}",
        params={"replaced": replaced, "thumbprint_sha1_hex": metadata.get("thumbprint_sha1_hex")},
        result="success",
    )
    return GeneratedCertificate(
        certificate_pem=certificate_pem,
        filename=certificate_filename(row),
        thumbprint_sha1_hex=metadata.get("thumbprint_sha1_hex"),
        thumbprint_x5t=metadata.get("thumbprint_x5t"),
        subject=metadata.get("subject"),
        not_after=metadata.get("not_after"),
        replaced=replaced,
    )
