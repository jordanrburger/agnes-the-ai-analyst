from __future__ import annotations

from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth.agent_surface_parity import require_session_or_own_person_credential
from app.auth.access import require_admin, require_resource_access
from app.auth.dependencies import _get_db, get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES
from app.resource_types import ResourceType
from app.secrets_vault import VaultKeyInvalidError, VaultKeyNotConfiguredError
from app.services import package_access_requests as service
from app.services.package_access_requests import RequestRefused
from src.audit_helpers import log_safe
from src.repositories import data_packages_repo, system_secrets_repo

router = APIRouter(tags=["data-packages"])

require_decision_reporter = require_resource_access(
    ResourceType.DATA_PACKAGE_ACCESS_DECISION, ResourceType.DATA_PACKAGE_ACCESS_DECISION.value
)


def _refuse(exc: RequestRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message})


class PackageAccessRequestCreate(BaseModel):
    tables: list[str] = Field(default_factory=list, max_length=100)
    reason: str | None = None


class PackageAccessRequestState(BaseModel):
    id: str
    status: str
    destination: str
    tables: list[str]
    requested_at: str | None = None
    decided_at: str | None = None
    receiver_request_id: str | None = None
    status_url: str | None = None
    decision_note: str | None = None
    form_url: str | None = None


class PackageAccessRequestCreated(BaseModel):
    request: PackageAccessRequestState
    requests: list[PackageAccessRequestState]
    created: bool
    url: str | None = None


@router.post("/api/data-packages/{slug}/access-requests", response_model=PackageAccessRequestCreated)
def create_access_request(
    slug: str,
    body: PackageAccessRequestCreate,
    user: Any = Depends(require_session_or_own_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict[str, Any]:
    """Ask the operator's own approval process for access to restricted tables of a data package.

    `tables` are table ids of the package that are restricted for the caller; an empty list asks for the
    package itself and is accepted only for a package that is not shared with the caller. The reason is plain
    text of at most 500 characters. A destination of `url` answers the address to open (`409
    access_request_destination_invalid` when the URL template is not a valid https address); a destination of
    `webhook` delivers the request signed, and answers `502 access_request_delivery_failed` when the receiver
    cannot be reached after three attempts. The request only reaches the operator; it never grants access.
    Only a browser session can file it. A person's CLI login token or personal token is accepted only while the
    `agent_surface_parity` switch is on (it is off by default), and a chat sandbox's credential is refused.
    One open request per reader, package and table: tables that already have a pending or opened request are
    not filed again, and `requests` lists every request that covers the submission (the new one first) with
    `created` true when a new one was filed. A declined request does not block a new one. Answers `404
    access_requests_off` while the switch is off or no destination is set up.
    """
    from app.api.stack_views import require_readable_package

    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not user.get("id"):
        raise HTTPException(status_code=403, detail={"code": "person_required"})
    if service.destination() == service.OFF:
        raise HTTPException(
            status_code=404,
            detail={"code": "access_requests_off", "message": "Requesting access is not set up on this instance."},
        )
    package = data_packages_repo().get_by_slug(slug)
    if not package:
        raise HTTPException(status_code=404, detail="data_package_not_found")
    try:
        reason = service.clean_text(body.reason, service.REASON_MAX_CHARS, "reason")
        tables = list(dict.fromkeys(t.strip() for t in body.tables if t and t.strip()))
        try:
            require_readable_package(user, package, conn)
            readable = True
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            readable = False
        if readable:
            _require_restricted(package, user, tables)
        elif tables:
            raise RequestRefused(
                422, "tables_not_visible", "Tables of a package that is not shared with you cannot be named."
            )
        rows, created, link = service.create_request(user=user, package=package, tables=tables, reason=reason)
    except RequestRefused as exc:
        raise _refuse(exc) from None
    states = [
        service.public_request(
            r, link if created and i == 0 else service.form_url(r, package, str(user.get("email") or ""))
        )
        for i, r in enumerate(rows)
    ]
    return {"request": states[0], "requests": states, "created": created, "url": link}


def _require_restricted(package: dict, user: dict, tables: list[str]) -> None:
    from app.services.package_overview import named_package_tables
    from app.services.restricted_tables import passthrough_table_ids
    from src.repositories import table_registry_repo

    if not tables:
        raise RequestRefused(422, "tables_required", "Pick at least one table to ask access for.")
    rows = named_package_tables(package["id"])
    in_package = {r["id"] for r in rows}
    unknown = [t for t in tables if t not in in_package]
    if unknown:
        raise RequestRefused(422, "tables_not_in_package", f"{unknown[0]} is not a table of this package.")
    registry = table_registry_repo()
    passthrough = passthrough_table_ids(registry.get(t) or {"id": t} for t in in_package)
    restricted = service.restricted_table_ids(tables, user, passthrough)
    free = [t for t in tables if t not in restricted]
    if free:
        raise RequestRefused(422, "tables_not_restricted", f"{free[0]} is not restricted for you.")


class PackageAccessCardTable(BaseModel):
    id: str
    name: str
    state: Literal["no_access", "partial", "passthrough"]
    request: PackageAccessRequestState | None = None


class PackageAccessCardPackage(BaseModel):
    slug: str
    name: str
    url: str


class PackageAccessCard(BaseModel):
    kind: Literal["request_access", "requested", "link_only", "nothing_restricted"]
    destination: Literal["off", "url", "webhook"]
    package: PackageAccessCardPackage
    tables: list[PackageAccessCardTable]


@router.get("/api/v1/package-access/card", response_model=PackageAccessCard)
def package_access_card(
    package: str = Query("", max_length=200),
    tables: str = Query("", max_length=2000),
    user: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict[str, Any]:
    """The card a chat shows for tables of a data package that are restricted for the person.

    Pass the package `slug`, comma-separated table ids in `tables`, or both. `kind`: `request_access` (the card
    offers the request), `requested` (every listed table already has a request), `link_only` (no destination is
    set up: the card only links to the package page) or `nothing_restricted`. Called by the
    `package_access_offer` tool and by the card itself. `404 access_requests_off`, `404 data_package_not_found`,
    `422 package_or_tables_required`.
    """
    ids = [t.strip() for t in tables.split(",") if t.strip()]
    if not package.strip() and not ids:
        raise HTTPException(status_code=422, detail={"code": "package_or_tables_required"})
    try:
        return service.package_card(user, conn, package_slug=package, table_ids=ids)
    except RequestRefused as exc:
        raise _refuse(exc) from None


class PackageAccessDecision(BaseModel):
    request_id: str = Field(min_length=1, max_length=service.RECEIVER_ID_MAX_CHARS)
    decision: Literal["approved", "declined"]
    note: str | None = None


class PackageAccessDecisionResult(BaseModel):
    request_id: str
    status: str


@router.post("/api/admin/data-packages/access-requests/decision", response_model=PackageAccessDecisionResult)
def decide_access_request(
    body: PackageAccessDecision,
    user: dict = Depends(require_decision_reporter),
) -> dict[str, Any]:
    """Report the decision of the operator's approval process on an access request.

    `request_id` is the id the receiver answered when the request was delivered. `approved` closes the request
    and `declined` shows it to the reader as declined with the optional plain-text `note` (at most 500
    characters). Neither grants access: the operator adds the person to a group themselves, and the request
    clears once the reader can read the table. Needs an admin token or a token holding the Data package access
    decisions right. `404 access_request_not_found`, `409 access_request_closed`.
    """
    try:
        note = service.clean_text(body.note, service.NOTE_MAX_CHARS, "note")
        row = service.decide(receiver_request_id=body.request_id.strip(), decision=body.decision, note=note)
    except RequestRefused as exc:
        raise _refuse(exc) from None
    log_safe(
        user_id=user.get("id"),
        action="package_access_request.decide",
        resource=row["id"],
        params={"decision": body.decision, "package_id": row["package_id"], "has_note": bool(note)},
    )
    return {"request_id": row["receiver_request_id"] or row["id"], "status": row["status"]}


class PackageAccessWebhookSecretBody(BaseModel):
    value: str = Field(min_length=16, max_length=256)


class PackageAccessWebhookSecretStatus(BaseModel):
    set: bool


@router.get("/api/admin/access-requests/webhook-secret", response_model=PackageAccessWebhookSecretStatus)
def webhook_secret_status(admin: dict = Depends(require_admin)) -> PackageAccessWebhookSecretStatus:
    """Whether the access request webhook has a signing secret. Never the secret itself."""
    return PackageAccessWebhookSecretStatus(set=system_secrets_repo().has(service.SECRET_NAME))


@router.put("/api/admin/access-requests/webhook-secret", status_code=204)
def set_webhook_secret(body: PackageAccessWebhookSecretBody, admin: dict = Depends(require_admin)) -> None:
    """Store the secret that signs access request webhook deliveries (`x-agnes-signature`). Write-only;
    the next delivery uses it."""
    try:
        system_secrets_repo().upsert(service.SECRET_NAME, body.value.strip())
    except (VaultKeyInvalidError, VaultKeyNotConfiguredError) as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "vault_key_invalid" if isinstance(exc, VaultKeyInvalidError) else "vault_key_not_configured",
                "hint": "The server's secrets key is missing or misconfigured, so the secret can't be stored. "
                "Ask whoever runs the server to set AGNES_VAULT_KEY.",
            },
        ) from exc
    log_safe(
        user_id=admin.get("id"),
        action="access_requests.webhook_secret.update",
        resource="access_requests",
        params={"changed": ["webhook_secret"]},
    )


@router.delete("/api/admin/access-requests/webhook-secret", status_code=204)
def remove_webhook_secret(admin: dict = Depends(require_admin)) -> None:
    """Remove the access request webhook's signing secret. Deliveries stop until a new one is stored."""
    system_secrets_repo().delete(service.SECRET_NAME)
    log_safe(
        user_id=admin.get("id"),
        action="access_requests.webhook_secret.update",
        resource="access_requests",
        params={"removed": ["webhook_secret"]},
    )
