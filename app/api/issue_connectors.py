from __future__ import annotations

import logging

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.tokens import MAX_PAT_TTL_DAYS, CreateTokenRequest, mint_pat
from app.auth.access import require_admin
from app.auth.dependencies import require_session_token
from app.auth.pat_resolver import pat_is_expired
from app.auth.issue_connector import connector_error, connectors_off, require_issue_connector
from app.auth.token_scopes import ISSUE_CONNECTOR_SCOPE
from src.audit_helpers import log_safe
from src.db import SYSTEM_ADMIN_GROUP
from src.issue_connectors import (
    DEFAULT_COMMENT_CAP_PER_MIN,
    DEFAULT_FILING_CAP_PER_MIN,
    MAX_CAP_PER_MIN,
    MAX_DOMAINS,
    NAME_MAX_LENGTH,
    InvalidDomain,
    connectors_on,
    new_connector_id,
    normalize_domains,
    service_account_slug,
)
from src.repositories import access_token_repo, issue_connectors_repo, user_groups_repo, users_repo
from src.repositories.issue_connectors_pg import ConnectorNameTaken
from src.service_accounts import SERVICE_ACCOUNT_EMAIL_DOMAIN, default_token_ttl_days

SERVICE_ACCOUNT_PURPOSE = "Issue Connector"
logger = logging.getLogger(__name__)


def _require_connectors_on() -> None:
    if not connectors_on():
        raise connectors_off()


admin_router = APIRouter(
    prefix="/api/admin/issue-connectors",
    tags=["issue-connectors"],
    dependencies=[Depends(require_admin), Depends(_require_connectors_on)],
)
connector_router = APIRouter(
    prefix="/api/issue-connector/v1", tags=["issue-connector"], dependencies=[Depends(require_issue_connector)]
)

_CAP = Field(default=None, ge=1, le=MAX_CAP_PER_MIN)
_TTL = Field(
    default=None,
    ge=1,
    le=MAX_PAT_TTL_DAYS,
    description="Days until the token expires; left out, the service account token default applies.",
)


class IssueConnectorResponse(BaseModel):
    id: str
    name: str
    service_account_id: str
    service_account_email: str | None = None
    service_account_active: bool
    enabled: bool
    opens_threads: bool
    match_email_domains: list[str]
    filing_cap_per_min: int
    comment_cap_per_min: int
    filing_paused_at: datetime | None = None
    filing_paused_reason: str | None = None
    cursor_epoch: int
    last_feed_read_at: datetime | None = None
    last_feed_position: int | None = None
    created_at: datetime
    created_by: str | None = None
    updated_at: datetime


class IssueConnectorList(BaseModel):
    data: list[IssueConnectorResponse]
    has_more: bool = False
    next_cursor: str | None = None


class IssueConnectorToken(BaseModel):
    id: str
    prefix: str
    token: str = Field(description="The connector's token. Shown once; hand it to whoever runs the connector.")
    expires_at: str | None = None


class IssueConnectorWithToken(BaseModel):
    connector: IssueConnectorResponse
    token: IssueConnectorToken
    revoked_tokens: int = 0


class CreateIssueConnectorRequest(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX_LENGTH)
    opens_threads: bool = False
    match_email_domains: list[str] = Field(default_factory=list, max_length=MAX_DOMAINS)
    filing_cap_per_min: int = Field(default=DEFAULT_FILING_CAP_PER_MIN, ge=1, le=MAX_CAP_PER_MIN)
    comment_cap_per_min: int = Field(default=DEFAULT_COMMENT_CAP_PER_MIN, ge=1, le=MAX_CAP_PER_MIN)
    token_expires_in_days: int | None = _TTL


class UpdateIssueConnectorRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX_LENGTH)
    enabled: bool | None = None
    opens_threads: bool | None = None
    match_email_domains: list[str] | None = Field(default=None, max_length=MAX_DOMAINS)
    filing_cap_per_min: int | None = _CAP
    comment_cap_per_min: int | None = _CAP
    resume_filing: bool = Field(default=False, description="Clears a filing pause set by the filing breaker.")


class RotateIssueConnectorTokenRequest(BaseModel):
    expires_in_days: int | None = _TTL


class IssueConnectorMe(BaseModel):
    id: str
    name: str
    opens_threads: bool
    match_email_domains: list[str]
    filing_cap_per_min: int
    comment_cap_per_min: int
    filing_paused_at: datetime | None = None


def _not_found(connector_id: str) -> HTTPException:
    return connector_error(404, "connector_not_found", f"No Issue Connector has the id {connector_id!r}.")


def _connector_or_404(connector_id: str) -> dict[str, Any]:
    connector = issue_connectors_repo().get(connector_id)
    if connector is None:
        raise _not_found(connector_id)
    return connector


def _name_taken(name: str) -> HTTPException:
    return connector_error(409, "name_taken", f"An Issue Connector named {name!r} already exists.")


def _clean_name(name: str) -> str:
    cleaned = name.strip()
    if not cleaned:
        raise connector_error(400, "invalid_payload", "name is required.")
    return cleaned


def _clean_domains(domains: list[str]) -> list[str]:
    try:
        return normalize_domains(domains)
    except InvalidDomain as exc:
        raise connector_error(
            422, "invalid_domain", f"{exc.domain!r} is not an email domain; name one such as example.com."
        ) from None


def _mint(connector: dict[str, Any], expires_in_days: int | None) -> IssueConnectorToken:
    request = CreateTokenRequest(
        name=f"Issue Connector {connector['name']}",
        expires_in_days=expires_in_days or default_token_ttl_days(),
    )
    minted = mint_pat(
        connector["service_account_id"],
        connector["service_account_email"],
        request,
        scopes=[ISSUE_CONNECTOR_SCOPE],
    )
    return IssueConnectorToken(id=minted.id, prefix=minted.prefix, token=minted.token, expires_at=minted.expires_at)


@admin_router.post("", response_model=IssueConnectorWithToken, status_code=201)
def create_issue_connector(
    payload: CreateIssueConnectorRequest,
    admin: dict = Depends(require_admin),
    _session_only: dict = Depends(require_session_token),
) -> IssueConnectorWithToken:
    """Register an Issue Connector: its own service account, the connector row and a token scoped to the
    connector API (`write:issue-connector`), returned once. Needs an interactive session, like every route
    that mints a durable token."""
    name = _clean_name(payload.name)
    if issue_connectors_repo().name_taken(name):
        raise _name_taken(name)
    domains = _clean_domains(payload.match_email_domains)
    connector_id = new_connector_id()
    account_id = str(uuid.uuid4())
    admin_group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    owner_group_id = admin_group["id"] if admin_group else None
    users = users_repo()
    users.create_service_account(
        id=account_id,
        email=f"{service_account_slug(connector_id)}@{SERVICE_ACCOUNT_EMAIL_DOMAIN}",
        name=name,
        owner_group_id=owner_group_id,
        purpose=SERVICE_ACCOUNT_PURPOSE,
    )
    try:
        connector = issue_connectors_repo().create(
            id=connector_id,
            name=name,
            service_account_id=account_id,
            created_by=admin.get("email"),
            opens_threads=payload.opens_threads,
            match_email_domains=domains,
            filing_cap_per_min=payload.filing_cap_per_min,
            comment_cap_per_min=payload.comment_cap_per_min,
        )
        token = _mint(connector, payload.token_expires_in_days)
    except Exception as exc:
        try:
            users.delete(account_id)
        except Exception:
            logger.exception(
                "could not remove the service account %s of a connector that failed to register", account_id
            )
        if isinstance(exc, ConnectorNameTaken):
            raise _name_taken(name) from None
        raise
    log_safe(
        user_id=admin["id"],
        action="user.service_account_create",
        resource=f"user:{account_id}",
        params={"slug": service_account_slug(connector_id), "name": name, "owner_group_id": owner_group_id},
    )
    log_safe(
        user_id=admin["id"],
        action="issue_connector.create",
        resource=f"issue_connector:{connector_id}",
        params={"connector_id": connector_id, "service_account_id": account_id, "token_id": token.id},
    )
    return IssueConnectorWithToken(connector=IssueConnectorResponse(**connector), token=token)


@admin_router.get("", response_model=IssueConnectorList)
def list_issue_connectors(admin: dict = Depends(require_admin)) -> IssueConnectorList:
    """Every Issue Connector, with its settings and health: enabled, filing paused, last feed read. One page holds
    them all, so `has_more` is false and `next_cursor` null."""
    return IssueConnectorList(data=[IssueConnectorResponse(**row) for row in issue_connectors_repo().list_all()])


@admin_router.get("/{connector_id}", response_model=IssueConnectorResponse)
def get_issue_connector(connector_id: str, admin: dict = Depends(require_admin)) -> IssueConnectorResponse:
    """One Issue Connector: its settings, its service account and its health."""
    return IssueConnectorResponse(**_connector_or_404(connector_id))


@admin_router.patch("/{connector_id}", response_model=IssueConnectorResponse)
def update_issue_connector(
    connector_id: str,
    payload: UpdateIssueConnectorRequest,
    admin: dict = Depends(require_admin),
) -> IssueConnectorResponse:
    """Change a connector's name, enabled, opens_threads, email domains or caps; `resume_filing: true` clears a
    filing pause. A field left out stays as it is."""
    connector = _connector_or_404(connector_id)
    changes = payload.model_dump(exclude_unset=True, exclude_none=True, exclude={"resume_filing"})
    if "name" in changes:
        changes["name"] = _clean_name(changes["name"])
    if "match_email_domains" in changes:
        changes["match_email_domains"] = _clean_domains(changes["match_email_domains"])
    if not changes and not payload.resume_filing:
        return IssueConnectorResponse(**connector)
    try:
        updated = issue_connectors_repo().update(connector_id, changes, resume_filing=payload.resume_filing)
    except ConnectorNameTaken:
        raise _name_taken(changes["name"]) from None
    if updated is None:
        raise _not_found(connector_id)
    log_safe(
        user_id=admin["id"],
        action="issue_connector.update",
        resource=f"issue_connector:{connector_id}",
        params={"connector_id": connector_id, "fields": sorted(changes), "resume_filing": payload.resume_filing},
    )
    return IssueConnectorResponse(**updated)


@admin_router.post("/{connector_id}/token", response_model=IssueConnectorWithToken)
def rotate_issue_connector_token(
    connector_id: str,
    payload: RotateIssueConnectorTokenRequest,
    admin: dict = Depends(require_admin),
    _session_only: dict = Depends(require_session_token),
) -> IssueConnectorWithToken:
    """Revoke every token the connector holds, then mint a new one, returned once."""
    tokens = access_token_repo()
    with issue_connectors_repo().rotation_lock(connector_id) as found:
        if not found:
            raise _not_found(connector_id)
        connector = _connector_or_404(connector_id)
        if not connector["service_account_active"]:
            raise connector_error(
                409,
                "service_account_inactive",
                "This connector's service account is deactivated, so a new token would not work: activate it first.",
            )
        previous = [
            row["id"]
            for row in tokens.list_for_user(connector["service_account_id"], include_revoked=False)
            if not pat_is_expired(row)
        ]
        for token_id in previous:
            tokens.revoke(token_id)
        token = _mint(connector, payload.expires_in_days)
    log_safe(
        user_id=admin["id"],
        action="issue_connector.token_rotate",
        resource=f"issue_connector:{connector_id}",
        params={"connector_id": connector_id, "token_id": token.id, "revoked_tokens": len(previous)},
    )
    return IssueConnectorWithToken(
        connector=IssueConnectorResponse(**connector), token=token, revoked_tokens=len(previous)
    )


@admin_router.post("/{connector_id}/resync", response_model=IssueConnectorResponse)
def resync_issue_connector(connector_id: str, admin: dict = Depends(require_admin)) -> IssueConnectorResponse:
    """Expire every feed cursor the connector holds, so its next feed read answers `410 cursor_expired` and the
    connector catches up from its links."""
    updated = issue_connectors_repo().bump_cursor_epoch(connector_id)
    if updated is None:
        raise _not_found(connector_id)
    log_safe(
        user_id=admin["id"],
        action="issue_connector.resync",
        resource=f"issue_connector:{connector_id}",
        params={"connector_id": connector_id, "cursor_epoch": updated["cursor_epoch"]},
    )
    return IssueConnectorResponse(**updated)


@connector_router.get("/me", response_model=IssueConnectorMe)
def issue_connector_me(connector: dict = Depends(require_issue_connector)) -> IssueConnectorMe:
    """The calling connector's own settings and caps."""
    return IssueConnectorMe(**connector)
