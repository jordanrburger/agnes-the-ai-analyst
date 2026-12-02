from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.api.tokens import MAX_PAT_TTL_DAYS, CreateTokenRequest, mint_pat, server_token_name
from app.auth.access import require_admin
from app.auth.admin_gate import open_capped_for_request, reset_capped_for_request
from app.auth.dependencies import require_session_token
from app.auth.pat_resolver import pat_is_expired
from app.auth.issue_connector import connector_error, require_issue_connector
from app.auth.token_scopes import ISSUE_CONNECTOR_SCOPE
from app.services.admin_queue_notify import refreshes_admin_queue
from src.audit_helpers import log_safe
from src.issue_answer_hold import MAX_TIMEOUT_MINUTES, MIN_TIMEOUT_MINUTES, VERDICT_SOLVED
from src.db import SYSTEM_ADMIN_GROUP
from src.issue_connector_feed import (
    CursorExpired,
    Responders,
    answer_requests,
    comment_view,
    duplicate_originals,
    feed_bounds,
    head_position,
    links_page,
    read_page,
    record_feed_read,
    report_url,
    thread_requests,
    thread_state,
)
from src.issue_connectors import (
    ACKS_MAX,
    BODY_MAX_LENGTH,
    BREAKER_WINDOW_SECONDS,
    CAP_WINDOW_SECONDS,
    DEFAULT_COMMENT_CAP_PER_MIN,
    DEFAULT_FILING_CAP_PER_MIN,
    FEED_LIMIT_DEFAULT,
    FEED_LIMIT_MAX,
    FEED_WAIT_MAX_SECONDS,
    LINKS_LIMIT_MAX,
    MAX_CAP_PER_MIN,
    MAX_DOMAINS,
    NAME_MAX_LENGTH,
    PENDING_COMMENTS_MAX,
    MAX_REQUEST_BYTES,
    MESSAGE_ID_MAX_LENGTH,
    POSTER_ID_MAX_LENGTH,
    POSTER_NAME_MAX_LENGTH,
    REPORT_TITLE_MAX_LENGTH,
    SOURCE_SURFACE,
    THREAD_REF_MAX_LENGTH,
    THREAD_URL_MAX_LENGTH,
    CapReached,
    InvalidCursor,
    InvalidDomain,
    decode_cursor,
    default_title,
    encode_cursor,
    match_poster,
    new_connector_id,
    new_link_id,
    normalize_domains,
    service_account_slug,
    thread_url,
    violates,
    withheld_from_connectors,
)
from src.models.issue_reports import MAX_UPLOADS_PER_COMMENT
from src.repositories import access_token_repo, issue_connectors_repo, user_groups_repo, users_repo
from src.repositories.issue_connectors_pg import AckRefused, AnswersFirstTaken, ConnectorNameTaken
from src.repositories.issue_reports_pg import (
    AnswerRefused,
    FollowupIdTaken,
    IssueMarkedDuplicate,
    IssueRepliesClosed,
    VerdictNotExpected,
)
from src.service_accounts import SERVICE_ACCOUNT_EMAIL_DOMAIN, default_token_ttl_days

SERVICE_ACCOUNT_PURPOSE = "Issue Connector"
logger = logging.getLogger(__name__)


admin_router = APIRouter(
    prefix="/api/admin/issue-connectors",
    tags=["issue-connectors"],
    dependencies=[Depends(require_admin)],
)


def _refusal(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": {"error": code, "message": message}})


def _content_type(request: Request) -> str:
    return request.headers.get("content-type", "").split(";")[0].strip().lower()


async def _read_json_body(request: Request) -> JSONResponse | None:
    if _content_type(request) != "application/json":
        return _refusal(415, "unsupported_media_type", "Send the request body as application/json.")
    too_large = _refusal(413, "payload_too_large", "The request body is over 1 MiB.")
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > MAX_REQUEST_BYTES):
        return too_large
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_REQUEST_BYTES:
            return too_large
        chunks.append(chunk)
    request._body = b"".join(chunks)
    return None


class _ConnectorRoute(APIRoute):
    def get_route_handler(self) -> Any:
        handler = super().get_route_handler()
        reads_json = self.body_field is not None
        invalid_message = "The request body is not valid." if reads_json else "The request is not valid."

        async def answer(request: Request) -> Response:
            if reads_json and request.method in ("POST", "PUT", "PATCH"):
                refused = await _read_json_body(request)
                if refused is not None:
                    return refused
            capped = open_capped_for_request()
            try:
                return await handler(request)
            except RequestValidationError as exc:
                keep = ("loc", "msg", "type")
                errors = [{k: error[k] for k in keep if k in error} for error in exc.errors()]
                detail = {"error": "invalid_payload", "message": invalid_message, "errors": errors}
                return JSONResponse(status_code=400, content=jsonable_encoder({"detail": detail}))
            finally:
                reset_capped_for_request(capped)

        return answer


connector_router = APIRouter(
    prefix="/api/issue-connector/v1",
    tags=["issue-connector"],
    dependencies=[Depends(require_issue_connector)],
    route_class=_ConnectorRoute,
)

_RAW_BODY = {
    "requestBody": {
        "required": True,
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


_CAP = Field(default=None, ge=1, le=MAX_CAP_PER_MIN)
_TTL = Field(
    default=None,
    ge=1,
    le=MAX_PAT_TTL_DAYS,
    description="Days until the token expires; left out, the service account token default applies.",
)

_SHARES_PEOPLE = (
    "Add `people` (name and email) and `people_more` to every group responder served to this connector, and the "
    "reporter's `email` to its thread and answer requests."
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
    answers_first: bool = Field(description="Whether this connector answers each report before it is routed.")
    answer_timeout_minutes: int = Field(description="How long a held report waits for its answer.")
    shares_people: bool = Field(
        description="Whether this connector is told the people of each group responder and the reporter's email."
    )
    filing_paused_at: datetime | None = None
    filing_paused_reason: str | None = None
    cursor_epoch: int
    last_feed_read_at: datetime | None = None
    last_feed_position: int | None = None
    unacked_events: int | None = Field(
        default=None, description="Events in the connector's feed it has not acked yet; on list and show only."
    )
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
    shares_people: bool = Field(default=False, description=_SHARES_PEOPLE)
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
    answers_first: bool | None = Field(
        default=None,
        description="Answer each report before it is routed; one connector per instance.",
    )
    answer_timeout_minutes: int | None = Field(
        default=None,
        ge=MIN_TIMEOUT_MINUTES,
        le=MAX_TIMEOUT_MINUTES,
        description="Minutes a held report waits for the answer before it is routed.",
    )
    shares_people: bool | None = Field(default=None, description=_SHARES_PEOPLE)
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
    answers_first: bool
    answer_timeout_minutes: int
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
        name=server_token_name(f"Issue Connector {connector['name']}"),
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
            shares_people=payload.shares_people,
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
        params={
            "connector_id": connector_id,
            "service_account_id": account_id,
            "token_id": token.id,
            "shares_people": payload.shares_people,
        },
    )
    return IssueConnectorWithToken(connector=IssueConnectorResponse(**connector), token=token)


@admin_router.get("", response_model=IssueConnectorList)
def list_issue_connectors(admin: dict = Depends(require_admin)) -> IssueConnectorList:
    """Every Issue Connector, with its settings and health: enabled, filing paused, last feed read, unacked events.
    One page holds them all, so `has_more` is false and `next_cursor` null."""
    rows = issue_connectors_repo().list_all()
    unacked = issue_connectors_repo().unacked_events([row["id"] for row in rows])
    return IssueConnectorList(
        data=[IssueConnectorResponse(**row, unacked_events=unacked.get(row["id"], 0)) for row in rows]
    )


@admin_router.get("/{connector_id}", response_model=IssueConnectorResponse)
def get_issue_connector(connector_id: str, admin: dict = Depends(require_admin)) -> IssueConnectorResponse:
    """One Issue Connector: its settings, its service account and its health."""
    connector = _connector_or_404(connector_id)
    unacked = issue_connectors_repo().unacked_events([connector_id])
    return IssueConnectorResponse(**connector, unacked_events=unacked.get(connector_id, 0))


@admin_router.patch("/{connector_id}", response_model=IssueConnectorResponse)
def update_issue_connector(
    connector_id: str,
    payload: UpdateIssueConnectorRequest,
    admin: dict = Depends(require_admin),
) -> IssueConnectorResponse:
    """Change a connector's name, enabled, opens_threads, shares_people, email domains, caps, answers_first or
    answer_timeout_minutes; `resume_filing: true` clears a filing pause. A field left out stays as it is.
    `409 answers_first_taken` when another connector already answers first."""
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
    except AnswersFirstTaken:
        raise connector_error(
            409, "answers_first_taken", "Another Issue Connector already answers first; turn it off there first."
        ) from None
    if updated is None:
        raise _not_found(connector_id)
    if payload.resume_filing:
        from app.notifications import resolve_notifications

        resolve_notifications(_paused_event_key(connector_id), "Filing resumed", by_user_id=admin["id"])
    log_safe(
        user_id=admin["id"],
        action="issue_connector.update",
        resource=f"issue_connector:{connector_id}",
        params={
            "connector_id": connector_id,
            "fields": sorted(changes),
            "resume_filing": payload.resume_filing,
            **({"shares_people": changes["shares_people"]} if "shares_people" in changes else {}),
        },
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


class ConnectorPoster(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    user_id: str = Field(min_length=1, max_length=POSTER_ID_MAX_LENGTH, description="The connector's own user id.")
    name: str = Field(min_length=1, max_length=POSTER_NAME_MAX_LENGTH)
    email: str | None = Field(
        default=None,
        max_length=320,
        description="Matched to a user of this instance only when its domain is on the connector's list.",
    )


ThreadUrl = Annotated[str | None, AfterValidator(thread_url)]
_THREAD_URL = Field(
    default=None, max_length=THREAD_URL_MAX_LENGTH, description="The thread's web address: an absolute https URL."
)


class ConnectorReportCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_ref: str = Field(min_length=1, max_length=THREAD_REF_MAX_LENGTH, description="The filing's idempotency key.")
    message_id: str = Field(min_length=1, max_length=MESSAGE_ID_MAX_LENGTH)
    poster: ConnectorPoster
    title: str | None = Field(default=None, max_length=REPORT_TITLE_MAX_LENGTH)
    body: str = Field(min_length=1, max_length=BODY_MAX_LENGTH)
    context: dict[str, Any] | None = None
    thread_url: ThreadUrl = _THREAD_URL
    expect_screenshot: bool = Field(
        default=False,
        description="A screenshot follows on `PUT /reports/{report_id}/screenshot`; the report waits for it before "
        "it goes on to the support tracker.",
    )


class ConnectorReportRef(BaseModel):
    id: str
    number: int | None = None
    url: str
    status: str


class ConnectorReportFiled(BaseModel):
    report: ConnectorReportRef
    link_id: str
    replayed: bool = False


class ConnectorCommentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_ref: str | None = Field(default=None, min_length=1, max_length=THREAD_REF_MAX_LENGTH)
    report_id: str | None = Field(
        default=None, min_length=1, max_length=64, description="The report's id, in place of `thread_ref`."
    )
    message_id: str = Field(
        min_length=1, max_length=MESSAGE_ID_MAX_LENGTH, description="The comment's idempotency key."
    )
    poster: ConnectorPoster
    body: str = Field(
        default="", max_length=BODY_MAX_LENGTH, description="May be empty when `attachment_count` announces files."
    )
    attachment_count: int = Field(
        default=0,
        ge=0,
        le=MAX_UPLOADS_PER_COMMENT,
        description="Files that follow on `POST /comments/{comment_id}/uploads`; the comment waits for them before "
        "it goes on to the support tracker.",
    )
    verdict: Literal["resolved", "escalate", "none"] | None = Field(
        default=None,
        description="What a reporter's or participant's reply to an automated answer means, on a report waiting "
        "after that answer or resolved by it. Without it the instance's own rule applies.",
    )


class ConnectorCommentAdded(BaseModel):
    comment_id: str | None = None
    replayed: bool = False
    echo: bool = False
    verdict_applied: Literal["resolved", "routed", "reopened", "none"] | None = Field(
        default=None, description="What the `verdict` did; null without one."
    )


def _issues_repo() -> Any:
    from app.api.issues import _issues_repo as resolve

    return resolve()


def _invalid(message: str) -> HTTPException:
    return connector_error(400, "invalid_payload", message)


def _report_ref(row: dict[str, Any], base_url: str) -> ConnectorReportRef:
    issue_id = str(row.get("issue_id") or row["id"])
    return ConnectorReportRef(
        id=issue_id, number=row.get("number"), url=report_url(base_url, issue_id), status=row["status"]
    )


def _rate_limited(retry_after: int, message: str) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail={"error": "rate_limited", "message": message},
        headers={"Retry-After": str(retry_after)},
    )


def _over_cap(connector: dict[str, Any], kind: str, cap: int) -> int | None:
    count, oldest_age = issue_connectors_repo().recent_writes(connector["id"], kind, window_seconds=CAP_WINDOW_SECONDS)
    if count < cap:
        return None
    return max(1, int(CAP_WINDOW_SECONDS - (oldest_age or 0.0)) + 1)


def _paused_event_key(connector_id: str) -> str:
    return f"issue_connector_paused:{connector_id}"


def _notify_paused(connector: dict[str, Any]) -> None:
    from app.notifications import admin_recipients, publish_notification

    payload = {
        "kind": "issue_connector_paused",
        "event_key": _paused_event_key(connector["id"]),
        "title": f"Issue Connector {connector['name']} stopped filing reports",
        "body": "It went over its filing cap twice within ten minutes. Resume filing once its operator has fixed it.",
        "url": "/admin/issues",
        "target_type": "issue_connector",
        "target_id": connector["id"],
    }
    for admin in admin_recipients():
        publish_notification(admin["id"], payload, reopen=True)


def _check_filing_cap(connector: dict[str, Any]) -> None:
    retry_after = _over_cap(connector, "filing", connector["filing_cap_per_min"])
    if retry_after is None:
        return
    paused = issue_connectors_repo().record_filing_overrun(
        connector["id"],
        episode_seconds=CAP_WINDOW_SECONDS,
        within_seconds=BREAKER_WINDOW_SECONDS,
        reason="over the filing cap twice",
    )
    if paused:
        _notify_paused(connector)
        log_safe(
            user_id=connector["service_account_id"],
            action="issue_connector.filing_paused",
            resource=f"issue_connector:{connector['id']}",
            params={"connector_id": connector["id"], "cap": connector["filing_cap_per_min"]},
        )
    raise _rate_limited(
        retry_after, f"Over this connector's cap of {connector['filing_cap_per_min']} reports a minute."
    )


def _refuse_filing(connector: dict[str, Any]) -> None:
    _check_filing_cap(connector)
    raise _rate_limited(1, f"Over this connector's cap of {connector['filing_cap_per_min']} reports a minute.")


def _refuse_comment(connector: dict[str, Any]) -> HTTPException:
    retry_after = _over_cap(connector, "comment", connector["comment_cap_per_min"]) or 1
    return _rate_limited(
        retry_after, f"Over this connector's cap of {connector['comment_cap_per_min']} comments a minute."
    )


def _hold_cap(conn: Any, connector: dict[str, Any], kind: str) -> None:
    cap = connector["filing_cap_per_min"] if kind == "filing" else connector["comment_cap_per_min"]
    if issue_connectors_repo().over_cap_locked(conn, connector["id"], kind, cap=cap, window_seconds=CAP_WINDOW_SECONDS):
        raise CapReached(kind)


def _remember_poster(
    conn: Any, connector: dict[str, Any], poster: ConnectorPoster, matched: dict[str, Any] | None
) -> None:
    issue_connectors_repo().upsert_person(
        conn,
        connector_id=connector["id"],
        external_user_id=poster.user_id,
        display_name=poster.name,
        email=(poster.email or "").lower() or None,
        matched_user_id=matched["id"] if matched else None,
    )


def _filed_replay(connector: dict[str, Any], thread_ref: str, base_url: str) -> ConnectorReportFiled | None:
    link = issue_connectors_repo().link_by_thread(connector["id"], thread_ref)
    if link is None:
        return None
    return ConnectorReportFiled(report=_report_ref(link, base_url), link_id=link["id"], replayed=True)


def _connector_context(connector: dict[str, Any], given: dict[str, Any] | None, request: Request) -> dict[str, Any]:
    from app.api.issues import _cap_context, _server_context

    client = {k: v for k, v in (_cap_context(given) or {}).items() if k != "connector"}
    server = {k: v for k, v in _server_context(request).items() if v}
    return {**client, "connector": connector["name"], **server}


@connector_router.post("/reports", status_code=201, response_model=ConnectorReportFiled)
async def file_connector_report(
    payload: ConnectorReportCreate,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    connector: dict = Depends(require_issue_connector),
    repo: Any = Depends(_issues_repo),
) -> ConnectorReportFiled:
    """File a report from a new thread, in the poster's name when they match a user of this instance and as an
    external reporter otherwise. `thread_ref` is the idempotency key: a repeat answers 200 with the first report and
    `replayed: true`. `409 filing_paused` while the filing breaker holds; `429 rate_limited` over the filing cap."""
    from app.api.issues import _clean, _public_base_url, file_report

    base_url = await run_in_threadpool(_public_base_url, request)
    replay = await run_in_threadpool(_filed_replay, connector, payload.thread_ref, base_url)
    if replay is not None:
        response.status_code = 200
        return replay
    if connector["filing_paused_at"] is not None:
        raise connector_error(409, "filing_paused", "An admin has to resume filing for this connector.")
    await run_in_threadpool(_check_filing_cap, connector)
    body = _clean(payload.body)
    if body is None:
        raise _invalid("body is required.")
    title = _clean(payload.title) or default_title(body)
    matched = await run_in_threadpool(match_poster, connector, payload.poster.email)
    link_id = new_link_id()

    def write(conn: Any, issue_id: str) -> None:
        _hold_cap(conn, connector, "filing")
        _remember_poster(conn, connector, payload.poster, matched)
        issue_connectors_repo().insert_link(
            conn,
            link_id=link_id,
            issue_id=issue_id,
            connector_id=connector["id"],
            role="origin",
            thread_ref=payload.thread_ref,
            reporter_external_user_id=payload.poster.user_id,
            thread_url=payload.thread_url,
        )
        issue_connectors_repo().insert_inbound_message(
            conn, connector_id=connector["id"], message_id=payload.message_id, issue_id=issue_id, comment_id=None
        )

    def file() -> dict[str, Any]:
        return file_report(
            repo,
            background,
            base_url=base_url,
            in_transaction=write,
            title=title,
            body=body,
            kind="bug",
            created_by=matched["id"] if matched else connector["service_account_id"],
            created_by_email=matched["email"] if matched else None,
            source_surface=SOURCE_SURFACE,
            page_url=None,
            context=_connector_context(connector, payload.context, request),
            expect_screenshot=payload.expect_screenshot,
        )

    try:
        row = await run_in_threadpool(file)
    except CapReached:
        await run_in_threadpool(_refuse_filing, connector)
        raise
    except IntegrityError as exc:
        if violates(exc, "uq_issue_connector_links_thread"):
            replay = await run_in_threadpool(_filed_replay, connector, payload.thread_ref, base_url)
            if replay is not None:
                response.status_code = 200
                return replay
        if violates(exc, "pk_issue_connector_messages"):
            raise _message_id_taken() from None
        raise
    log_safe(
        user_id=connector["service_account_id"],
        action="issue.connector_report_filed",
        resource=row["id"],
        params={"connector_id": connector["id"], "link_id": link_id, "matched": matched is not None},
    )
    return ConnectorReportFiled(report=_report_ref(row, base_url), link_id=link_id)


def _comment_author(
    connector: dict[str, Any], link: dict[str, Any], row: dict[str, Any], payload: ConnectorCommentCreate
) -> tuple[dict[str, Any] | None, str]:
    from app.api.issues import _responds_to

    matched = match_poster(connector, payload.poster.email)
    if matched is not None:
        if matched["id"] == row["created_by"]:
            return matched, "reporter"
        return matched, "admin" if _responds_to(row, matched) else "participant"
    external_reporter = (
        row["created_by"] == connector["service_account_id"]
        and link.get("reporter_external_user_id") == payload.poster.user_id
    )
    return None, "reporter" if external_reporter else "participant"


def _may_join(row: dict[str, Any], matched: dict[str, Any] | None, kind: str) -> bool:
    from src.issue_participants import may_see

    return matched is not None and kind == "participant" and may_see(row, matched["id"])


def _message_id_taken() -> HTTPException:
    return connector_error(409, "message_id_taken", "That message_id is already on another report or comment.")


def _comment_replay(connector: dict[str, Any], message_id: str, issue_id: str) -> ConnectorCommentAdded | None:
    known = issue_connectors_repo().message(connector["id"], message_id)
    if known is None:
        return None
    if known["issue_id"] != issue_id:
        raise _message_id_taken()
    if known["direction"] == "out":
        return ConnectorCommentAdded(echo=True)
    if known["comment_id"] is None:
        raise _message_id_taken()
    return ConnectorCommentAdded(comment_id=known["comment_id"], replayed=True)


def _thread_link(
    connector: dict[str, Any], payload: ConnectorCommentCreate | ConnectorAnswerCreate | ConnectorFollowupCreate
) -> dict[str, Any] | None:
    connectors = issue_connectors_repo()
    if payload.thread_ref is not None:
        return connectors.link_by_thread(connector["id"], payload.thread_ref)
    return connectors.link_by_issue(connector["id"], str(payload.report_id))


async def _with_original(refusal: HTTPException, connector_id: str, issue_id: str, request: Request) -> HTTPException:
    from app.api.issues import _public_base_url

    originals = await run_in_threadpool(
        lambda: duplicate_originals(connector_id, [issue_id], _public_base_url(request))
    )
    if issue_id in originals and isinstance(refusal.detail, dict):
        refusal.detail = {**refusal.detail, "original": originals[issue_id][1]}
    return refusal


@connector_router.post("/comments", status_code=201, response_model=ConnectorCommentAdded)
async def add_connector_comment(
    payload: ConnectorCommentCreate,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    connector: dict = Depends(require_issue_connector),
    repo: Any = Depends(_issues_repo),
) -> ConnectorCommentAdded:
    """Add one thread message to the report its thread is linked to. `message_id` is the idempotency key: a repeat
    answers 200 with `replayed: true`, and the id of a message the connector posted from Agnes answers 200 with
    `echo: true` and stores nothing. `verdict` says what a reporter's or participant's reply to an automated answer
    means, and `verdict_applied` what it did. `404 unknown_thread`, `409 message_id_taken` (the id is on another report,
    or is a report's first message), `409 replies_closed`, `409 marked_duplicate`, `403 verdict_not_allowed` (the poster
    is not the reporter or a participant), `409 verdict_not_expected` (the report is not waiting after an automated
    answer or resolved by one), `429 rate_limited`."""
    from app.api.issues import _add_comment, _clean, _responder_team, after_comment

    if (payload.thread_ref is None) == (payload.report_id is None):
        raise _invalid("Name the thread with exactly one of thread_ref or report_id.")
    link = await run_in_threadpool(_thread_link, connector, payload)
    row = await run_in_threadpool(repo.get, link["issue_id"]) if link else None
    if link is None or row is None:
        raise connector_error(404, "unknown_thread", "No report is linked to that thread for this connector.")
    replay = await run_in_threadpool(_comment_replay, connector, payload.message_id, row["id"])
    if replay is not None:
        response.status_code = 200
        return replay
    if await run_in_threadpool(_over_cap, connector, "comment", connector["comment_cap_per_min"]) is not None:
        raise await run_in_threadpool(_refuse_comment, connector)
    body = _clean(payload.body) or ""
    if not body and not payload.attachment_count:
        raise _invalid("body is required.")
    matched, kind = await run_in_threadpool(_comment_author, connector, link, row, payload)
    if payload.verdict is not None and kind not in ("reporter", "participant"):
        raise connector_error(
            403, "verdict_not_allowed", "A verdict reads a reply from the reporter or a participant, not this poster."
        )
    may_join = await run_in_threadpool(_may_join, row, matched, kind)
    joined: list[str] = []

    def write(conn: Any, comment_id: str) -> None:
        from src.issue_participants import MAX_PARTICIPANTS

        _hold_cap(conn, connector, "comment")
        _remember_poster(conn, connector, payload.poster, matched)
        issue_connectors_repo().insert_inbound_message(
            conn, connector_id=connector["id"], message_id=payload.message_id, issue_id=row["id"], comment_id=comment_id
        )
        if may_join and matched is not None:
            if repo.join_participant(
                conn, row["id"], matched["id"], added_by=connector["service_account_id"], cap=MAX_PARTICIPANTS
            ):
                joined.append(matched["id"])

    def add() -> dict[str, Any]:
        return _add_comment(
            repo,
            row["id"],
            author_id=matched["id"] if matched else None,
            author_email=matched["email"] if matched else None,
            author_kind=kind,
            author_team=_responder_team(row) if kind == "admin" else None,
            author_display_name=None if matched else payload.poster.name,
            body=body,
            in_transaction=write,
            verdict=payload.verdict,
            attachments_expected=payload.attachment_count,
        )

    try:
        comment = await run_in_threadpool(add)
    except CapReached:
        raise await run_in_threadpool(_refuse_comment, connector) from None
    except HTTPException as refused:
        if isinstance(refused.detail, dict) and refused.detail.get("error") == "marked_duplicate":
            raise await _with_original(refused, connector["id"], row["id"], request) from None
        raise
    except VerdictNotExpected:
        replay = await run_in_threadpool(_comment_replay, connector, payload.message_id, row["id"])
        if replay is not None:
            response.status_code = 200
            return replay
        raise connector_error(
            409, "verdict_not_expected", "This report is not waiting on its reporter after an automated answer."
        ) from None
    except IntegrityError as exc:
        if violates(exc, "pk_issue_connector_messages"):
            replay = await run_in_threadpool(_comment_replay, connector, payload.message_id, row["id"])
            if replay is not None:
                response.status_code = 200
                return replay
        raise
    effect = comment.pop("hold_effect", None)
    applied, verdict_params = None, {}
    if payload.verdict is not None:
        applied = effect
        verdict_params = {"verdict": payload.verdict, "verdict_applied": applied}
    log_safe(
        user_id=connector["service_account_id"],
        action="issue.connector_comment_added",
        resource=row["id"],
        params={"connector_id": connector["id"], "comment_id": comment["id"], "author_kind": kind, **verdict_params},
    )
    for participant_id in joined:
        from app.services.issue_reply_notify import notify_participant_added
        from app.services.support_sender import send_pending_participants

        log_safe(
            user_id=connector["service_account_id"],
            action="issue.participant_added",
            resource=row["id"],
            params={"participant_id": participant_id, "added": True, "connector_id": connector["id"]},
        )
        background.add_task(notify_participant_added, row, participant_id)
        background.add_task(send_pending_participants, issue_id=row["id"])
    await after_comment(background, repo, row, comment, kind=kind, author_id=comment["author_id"], hold_effect=effect)
    return ConnectorCommentAdded(comment_id=comment["id"], verdict_applied=applied)


class ConnectorUploadAdded(BaseModel):
    id: str
    comment_id: str
    filename: str
    media_type: str
    size_bytes: int


def _own_comment(connector: dict[str, Any], comment_id: str, repo: Any) -> dict[str, Any]:
    missing = connector_error(404, "comment_not_found", "No comment this connector added has that id.")
    issue_id = issue_connectors_repo().inbound_comment_issue(connector["id"], comment_id)
    if issue_id is None:
        raise missing
    row, comment = repo.get(issue_id), repo.get_comment(comment_id)
    if row is None or comment is None:
        raise missing
    if not comment.get("attachments_expected"):
        raise connector_error(
            409, "uploads_not_expected", "Announce the files with attachment_count when adding the comment."
        )
    if comment.get("external_comment_id"):
        raise connector_error(409, "already_sent", "The comment has gone on to the support tracker without this file.")
    if comment.get("external_error"):
        raise connector_error(
            409, "comment_refused", "The support tracker refused the comment; files cannot follow it."
        )
    return row


def _octet_stream(request: Request) -> None:
    if _content_type(request) != "application/octet-stream":
        raise connector_error(415, "unsupported_media_type", "Send the file's bytes as application/octet-stream.")


@connector_router.post(
    "/comments/{comment_id}/uploads", status_code=201, response_model=ConnectorUploadAdded, openapi_extra=_RAW_BODY
)
async def upload_connector_comment_file(
    comment_id: str,
    request: Request,
    background: BackgroundTasks,
    filename: str = Query(max_length=1024),
    media_type: str | None = Query(default=None, max_length=255),
    connector: dict = Depends(require_issue_connector),
    repo: Any = Depends(_issues_repo),
) -> ConnectorUploadAdded:
    """Attach one file to a comment this connector added with `attachment_count`, on a report it filed or carries.
    The body is the file's bytes, sent as `application/octet-stream`; its name and type go in `filename` and
    `media_type`. The caps of a comment upload in the web app: at most 5 files a comment (`400 too_many_uploads`) and
    the instance's upload size (`413 upload_too_large`). Each call adds a file, a retry included.
    `404 comment_not_found` for any other comment, `409 uploads_not_expected` for a comment that announced no files,
    `409 already_sent` once the comment has gone on to the support tracker, `409 comment_refused` once it has
    refused it, `409 comment_sending` while it is being sent (retry), `415 unsupported_media_type`,
    `400 empty_upload`, `400 missing_filename`, `400 filename_too_long`, `409 replies_closed`,
    `409 marked_duplicate`."""
    from app.api.issues import refuse_closed_thread, store_comment_upload, upload_filename

    _octet_stream(request)
    name = upload_filename(filename)
    row = await run_in_threadpool(_own_comment, connector, comment_id, repo)
    try:
        await run_in_threadpool(refuse_closed_thread, repo, row)
    except HTTPException as refused:
        if isinstance(refused.detail, dict) and refused.detail.get("error") == "marked_duplicate":
            refused.detail = {k: v for k, v in refused.detail.items() if k != "hint"}
            raise await _with_original(refused, connector["id"], row["id"], request) from None
        raise
    upload = await store_comment_upload(
        repo,
        request,
        background,
        row,
        comment_id,
        name,
        media_type,
        user_id=connector["service_account_id"],
        fenced=True,
        connector_id=connector["id"],
    )
    return ConnectorUploadAdded(**upload)


_SCREENSHOT_REFUSALS = {
    "missing": (404, "unknown_report", "This connector filed no report with that id."),
    "not_expected": (409, "screenshot_not_expected", "File the report with expect_screenshot first."),
    "taken": (409, "screenshot_taken", "This report already has its screenshot."),
    "sent": (409, "already_sent", "The report has gone on to the support tracker without it."),
    "late": (409, "screenshot_too_late", "The report stopped waiting for its screenshot."),
}


def _filed_report_id(connector: dict[str, Any], report_id: str) -> str:
    link = issue_connectors_repo().link_by_issue(connector["id"], report_id)
    if link is None or link["role"] != "origin":
        raise connector_error(*_SCREENSHOT_REFUSALS["missing"])
    return str(link["issue_id"])


@connector_router.put(
    "/reports/{report_id}/screenshot", status_code=204, response_class=Response, openapi_extra=_RAW_BODY
)
async def put_connector_screenshot(
    report_id: str,
    request: Request,
    connector: dict = Depends(require_issue_connector),
    repo: Any = Depends(_issues_repo),
) -> Response:
    """Attach the screenshot of a report this connector filed with `expect_screenshot`, once. The body is a PNG,
    JPEG, WebP or GIF image of at most 3 MiB, sent as `application/octet-stream` and stored as a PNG.
    `404 unknown_report` for a report it did not file, `409 screenshot_not_expected` for one filed without
    `expect_screenshot`, `409 screenshot_taken` once it has one, `409 already_sent` once it has gone on to the
    support tracker, `409 screenshot_too_late` past 14 minutes after filing, `415 unsupported_media_type`,
    `413 screenshot_too_large`, `400 screenshot_not_image`."""
    from app.api.issues import expected_screenshot_refusal, store_expected_screenshot, streamed_screenshot

    _octet_stream(request)
    issue_id = await run_in_threadpool(_filed_report_id, connector, report_id)
    early = await run_in_threadpool(expected_screenshot_refusal, repo, issue_id)
    if early is not None:
        raise connector_error(*_SCREENSHOT_REFUSALS[early])
    png = await streamed_screenshot(request)
    refused = await run_in_threadpool(store_expected_screenshot, repo, issue_id, png)
    if refused is not None:
        raise connector_error(*_SCREENSHOT_REFUSALS[refused])
    await run_in_threadpool(
        log_safe,
        user_id=connector["service_account_id"],
        action="issue.screenshot",
        resource=issue_id,
        params={"bytes": len(png), "connector_id": connector["id"]},
    )
    return Response(status_code=204)


class ConnectorResolve(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_ref: str = Field(min_length=1, max_length=THREAD_REF_MAX_LENGTH)
    actor: ConnectorPoster = Field(description="The person resolving; they must match a user who responds to it.")
    note: str | None = Field(default=None, max_length=4000, description="The resolution note the reporter sees.")


class ConnectorReportResolved(BaseModel):
    report: ConnectorReportRef


_RESOLVE_REFUSALS: dict[str, tuple[int, str, str]] = {
    "issue_not_found": (404, "unknown_thread", "No report is linked to that thread for this connector."),
    "externally_managed": (409, "externally_managed", "#{n} is with the support tracker, which sets its status."),
    "already_resolved": (409, "already_resolved", "#{n} is already resolved."),
    "changed_meanwhile": (409, "changed_meanwhile", "#{n} moved to another responder meanwhile."),
}


def _resolve_refusal(code: str, row: dict[str, Any]) -> HTTPException:
    status, error, message = _RESOLVE_REFUSALS[code]
    return connector_error(status, error, message.format(n=row.get("number")))


def _resolve_target(
    connector: dict[str, Any], payload: ConnectorResolve, repo: Any
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], int | None]:
    from app.api.issues import _is_withheld, _tracker_bound_after
    from src.issue_responders import active_rubric, responds_to
    from src.repositories import issue_triage_repo

    link = issue_connectors_repo().link_by_thread(connector["id"], payload.thread_ref)
    row = repo.get(link["issue_id"]) if link else None
    if link is None or row is None:
        raise _resolve_refusal("issue_not_found", {})
    rubric = active_rubric()
    actor = match_poster(connector, payload.actor.email) if rubric is not None else None
    triage = issue_triage_repo().get(row["id"]) if actor is not None else None
    if (
        rubric is None
        or actor is None
        or actor["id"] == row["created_by"]
        or _is_withheld(row, actor)
        or not responds_to(actor, triage, rubric)
    ):
        raise connector_error(
            403, "actor_cannot_resolve", "Only a user of this instance who responds to the report can resolve it."
        )
    if repo.tracker_holds(row["id"], bound_after=_tracker_bound_after()):
        raise _resolve_refusal("externally_managed", row)
    return link, row, actor, triage["version"] if triage else None


@connector_router.post("/resolve", response_model=ConnectorReportResolved)
@refreshes_admin_queue
async def resolve_connector_report(
    payload: ConnectorResolve,
    request: Request,
    connector: dict = Depends(require_issue_connector),
    repo: Any = Depends(_issues_repo),
) -> ConnectorReportResolved:
    """Resolve the report linked to a thread in a person's name. The actor must match a user of this instance who
    responds to the report and did not file it (`403 actor_cannot_resolve`); the move and the audit row name them.
    `404 unknown_thread`, `409 externally_managed` while the support tracker holds the report, `409 already_resolved`
    for a report resolved before, which a retry treats as done, `409 changed_meanwhile` for a report that moved to
    another responder while it was being resolved."""
    from app.api.issues import IssueResolve, _public_base_url, _resolve_report

    base_url = await run_in_threadpool(_public_base_url, request)
    link, row, actor, version = await run_in_threadpool(_resolve_target, connector, payload, repo)
    note = IssueResolve(resolution_note=payload.note)
    try:
        done = await run_in_threadpool(_resolve_report, repo, row, actor, note, version=version, audited=False)
    except HTTPException as refused:
        code = str(refused.detail.get("error")) if isinstance(refused.detail, dict) else ""
        if code in _RESOLVE_REFUSALS:
            raise _resolve_refusal(code, row) from None
        raise
    log_safe(
        user_id=connector["service_account_id"],
        action="issue.connector_resolved",
        resource=row["id"],
        params={"connector_id": connector["id"], "link_id": link["id"], "actor_user_id": actor["id"]},
    )
    return ConnectorReportResolved(report=_report_ref(done, base_url))


class ConnectorAnswerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_ref: str | None = Field(default=None, min_length=1, max_length=THREAD_REF_MAX_LENGTH)
    report_id: str | None = Field(
        default=None, min_length=1, max_length=64, description="The report's id, in place of `thread_ref`."
    )
    message_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=MESSAGE_ID_MAX_LENGTH,
        description="The answer's idempotency key; required with a body.",
    )
    body: str | None = Field(
        default=None, max_length=BODY_MAX_LENGTH, description="The answer; required with `solved`."
    )
    verdict: Literal["solved", "escalate"]


class ConnectorAnswered(BaseModel):
    report: ConnectorReportRef
    comment_id: str | None = None
    verdict: str
    replayed: bool = False
    responder: dict[str, Any] | None = Field(
        default=None,
        description="The responder an `escalate` answer routed the report to, as on the feed; null with `solved` or when it cannot be read.",
    )


def _unknown_answer_thread() -> HTTPException:
    return connector_error(404, "unknown_thread", "No report is linked to that thread or held for this connector.")


def _answer_target(connector: dict[str, Any], payload: ConnectorAnswerCreate | ConnectorFollowupCreate) -> str:
    from src.repositories import issue_triage_repo

    link = _thread_link(connector, payload)
    if link is not None:
        return str(link["issue_id"])
    issue_id = payload.report_id
    hold = issue_triage_repo().answer_hold(issue_id) if issue_id is not None else None
    if issue_id is None or hold is None or hold["connector_id"] != connector["id"]:
        raise _unknown_answer_thread()
    return issue_id


def _answer_refusal(refused: Any) -> HTTPException:
    if refused.code == "already_answered":
        return connector_error(409, "already_answered", "A different answer to this report is already recorded.")
    return HTTPException(
        status_code=409,
        detail={
            "error": "not_held",
            "message": "This report is not waiting for an answer from this connector.",
            "outcome": refused.outcome,
        },
    )


@connector_router.post("/answer", response_model=ConnectorAnswered)
async def answer_connector_report(
    payload: ConnectorAnswerCreate,
    request: Request,
    background: BackgroundTasks,
    connector: dict = Depends(require_issue_connector),
    repo: Any = Depends(_issues_repo),
) -> ConnectorAnswered:
    """Answer a report held for this answer-first connector, once, with a verdict. `solved` needs a body and moves
    the report to waiting on its reporter; `escalate` routes it to its responder. The body is stored as a staff
    comment marked `automated`. A repeat of the same answer answers `replayed: true`.
    `404 unknown_thread`, `409 not_held` (with the hold's `outcome`), `409 already_answered`, `409 message_id_taken`."""
    from app.api.issues import _clean, _public_base_url

    if (payload.thread_ref is None) == (payload.report_id is None):
        raise _invalid("Name the report with exactly one of thread_ref or report_id.")
    body = _clean(payload.body)
    if body is None and payload.verdict == VERDICT_SOLVED:
        raise _invalid("body is required with the solved verdict.")
    if body is not None and payload.message_id is None:
        raise _invalid("message_id is required with a body.")
    base_url = await run_in_threadpool(_public_base_url, request)
    issue_id = await run_in_threadpool(_answer_target, connector, payload)

    def record() -> dict[str, Any]:
        return repo.record_answer(
            issue_id,
            connector_id=connector["id"],
            connector_name=connector["name"],
            author_id=connector["service_account_id"],
            verdict=payload.verdict,
            body=body,
            message_id=payload.message_id if body is not None else None,
        )

    try:
        answered = await run_in_threadpool(record)
    except AnswerRefused as refused:
        raise _answer_refusal(refused) from None
    except KeyError:
        raise _unknown_answer_thread() from None
    except IntegrityError as exc:
        if violates(exc, "pk_issue_connector_messages"):
            raise _message_id_taken() from None
        raise
    done = await run_in_threadpool(repo.get, issue_id)
    routed_id, routed_kind = answered.pop("routed_to") or (None, None)
    if not answered["replayed"]:
        log_safe(
            user_id=connector["service_account_id"],
            action="issue.connector_answered",
            resource=issue_id,
            params={"connector_id": connector["id"], "verdict": payload.verdict, "has_body": body is not None},
        )
        _notify_answer(background, done, answered)
    responders = Responders(people=bool(connector["shares_people"]))
    try:
        responder = await run_in_threadpool(responders.view, routed_id, routed_kind, done)
    except Exception:
        logger.warning("issue %s: could not name the responder an answer routed to", issue_id, exc_info=True)
        responder = None
    return ConnectorAnswered(report=_report_ref(done, base_url), responder=responder, **answered)


def _notify_answer(background: BackgroundTasks, report: dict[str, Any], answered: dict[str, Any]) -> None:
    from app.services.issue_reply_notify import notify_awaiting

    if answered["verdict"] == VERDICT_SOLVED:
        if report["status"] == "awaiting_customer":
            background.add_task(notify_awaiting, report, actor_id=None)
    elif answered["comment_id"] is not None:
        _notify_automated_reply(background, report, answered["comment_id"])


def _notify_automated_reply(background: BackgroundTasks, report: dict[str, Any], comment_id: str) -> None:
    from app.services.issue_reply_notify import notify_staff_reply

    background.add_task(notify_staff_reply, report, {"id": comment_id, "author_id": None})


class ConnectorFollowupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_ref: str | None = Field(default=None, min_length=1, max_length=THREAD_REF_MAX_LENGTH)
    report_id: str | None = Field(
        default=None, min_length=1, max_length=64, description="The report's id, in place of `thread_ref`."
    )
    message_id: str = Field(min_length=1, max_length=MESSAGE_ID_MAX_LENGTH, description="The idempotency key.")
    body: str = Field(max_length=BODY_MAX_LENGTH, description="The follow-up answer.")


class ConnectorFollowupAdded(BaseModel):
    comment_id: str
    replayed: bool = False


@connector_router.post(
    "/followups",
    status_code=201,
    response_model=ConnectorFollowupAdded,
    responses={200: {"model": ConnectorFollowupAdded, "description": "A replay of a follow-up already stored."}},
)
async def add_connector_followup(
    payload: ConnectorFollowupCreate,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    connector: dict = Depends(require_issue_connector),
    repo: Any = Depends(_issues_repo),
) -> ConnectorFollowupAdded:
    """Add a follow-up answer to a report this answer-first connector has answered, with or without a body. It is
    stored as a staff comment marked `automated`, and a report waiting on its reporter after a `solved` answer waits
    seven working days from now. The same `message_id` and body again answers 200 with `replayed: true`.
    `404 unknown_thread`, `409 not_answered`, `409 marked_duplicate`, `409 replies_closed`, `409 message_id_taken`,
    `429 rate_limited`."""
    from app.api.issues import _clean, _marked_duplicate, _replies_closed

    if (payload.thread_ref is None) == (payload.report_id is None):
        raise _invalid("Name the report with exactly one of thread_ref or report_id.")
    body = _clean(payload.body)
    if body is None:
        raise _invalid("body is required.")
    issue_id = await run_in_threadpool(_answer_target, connector, payload)

    def record() -> dict[str, Any]:
        return repo.record_followup(
            issue_id,
            connector_id=connector["id"],
            connector_name=connector["name"],
            author_id=connector["service_account_id"],
            body=body,
            message_id=payload.message_id,
            answers_first=bool(connector["answers_first"]),
            in_transaction=lambda conn: _hold_cap(conn, connector, "comment"),
        )

    try:
        added = await run_in_threadpool(record)
    except AnswerRefused:
        raise connector_error(
            409, "not_answered", "This connector has not answered this report, so it cannot add a follow-up."
        ) from None
    except KeyError:
        raise _unknown_answer_thread() from None
    except IssueRepliesClosed as closed:
        if isinstance(closed, IssueMarkedDuplicate):
            raise await _with_original(
                _marked_duplicate(closed.original_number), connector["id"], issue_id, request
            ) from None
        raise _replies_closed() from None
    except CapReached:
        raise await run_in_threadpool(_refuse_comment, connector) from None
    except FollowupIdTaken:
        raise _message_id_taken() from None
    except IntegrityError as exc:
        if violates(exc, "pk_issue_connector_messages"):
            raise _message_id_taken() from None
        raise
    if added["replayed"]:
        response.status_code = 200
        return ConnectorFollowupAdded(**added)
    await run_in_threadpool(
        log_safe,
        user_id=connector["service_account_id"],
        action="issue.connector_followup_added",
        resource=issue_id,
        params={"connector_id": connector["id"], "comment_id": added["comment_id"]},
    )
    from app.services.support_sender import deliver_comment_by_id

    background.add_task(deliver_comment_by_id, added["comment_id"])
    background.add_task(_notify_followup, repo, issue_id, added["comment_id"])
    return ConnectorFollowupAdded(**added)


def _notify_followup(repo: Any, issue_id: str, comment_id: str) -> None:
    from app.api.issues import _tracker_bound_after
    from app.services.issue_reply_notify import notify_staff_reply

    report = repo.get(issue_id)
    if report is not None and not repo.tracker_holds(issue_id, bound_after=_tracker_bound_after()):
        notify_staff_reply(report, {"id": comment_id, "author_id": None})


class ConnectorEventReport(BaseModel):
    id: str
    number: int | None = None
    url: str


class ConnectorEvent(BaseModel):
    event_id: str
    type: str = Field(
        description="comment.created, status.changed, responder.changed, thread.requested or answer.requested."
    )
    occurred_at: datetime
    report: ConnectorEventReport
    thread_ref: str | None = None
    data: dict[str, Any]


class ConnectorFeedPage(BaseModel):
    events: list[ConnectorEvent]
    cursor: str = Field(description="Opaque; send it back as `cursor` to read on.")
    more: bool


class ConnectorAck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str | None = Field(default=None, min_length=1, max_length=64)
    comment_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        description="In place of `event_id`: a pending comment from `GET /links` or a thread request's ack.",
    )
    message_id: str = Field(
        min_length=1, max_length=MESSAGE_ID_MAX_LENGTH, description="The id of the message the connector posted."
    )
    thread_ref: str | None = Field(
        default=None,
        min_length=1,
        max_length=THREAD_REF_MAX_LENGTH,
        description="Required on a `thread.requested` ack: the thread the connector opened.",
    )
    thread_url: ThreadUrl = _THREAD_URL


class ConnectorAcks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    acks: list[ConnectorAck] = Field(min_length=1, max_length=ACKS_MAX)


class ConnectorAckRejected(BaseModel):
    index: int
    error: str


class ConnectorCommentView(BaseModel):
    comment_id: str
    body: str
    author: dict[str, Any]
    files: int
    created_at: datetime
    automated: bool = Field(
        default=False, description="True for the answer-first connector's automated or follow-up answer."
    )


_HELD_ANSWER = Field(
    default=None,
    description="While the report is held for an automated answer: `responder` is null and `answer.responder` "
    "names the responder it is held for.",
)


class ConnectorAckLink(BaseModel):
    event_id: str
    report_id: str
    link_id: str
    status: str | None = None
    responder: dict[str, Any] | None = None
    answer: dict[str, Any] | None = _HELD_ANSWER
    pending_comments: list[ConnectorCommentView]
    pending_more: bool


class ConnectorAckResult(BaseModel):
    acked: int
    rejected: list[ConnectorAckRejected]
    links: list[ConnectorAckLink]


class ConnectorLinkReport(BaseModel):
    id: str
    number: int | None = None
    title: str
    status: str
    url: str


class ConnectorLinkEntry(BaseModel):
    link_id: str
    report: ConnectorLinkReport
    thread_ref: str
    role: str
    responder: dict[str, Any] | None = None
    answer: dict[str, Any] | None = _HELD_ANSWER
    pending_comments: list[ConnectorCommentView]
    pending_more: bool


class ConnectorThreadRequest(BaseModel):
    event_id: str
    occurred_at: datetime
    report: ConnectorLinkReport
    data: dict[str, Any]


class ConnectorAnswerRequest(BaseModel):
    report: ConnectorEventReport
    thread_ref: str | None = None
    data: dict[str, Any]


class ConnectorLinksPage(BaseModel):
    data: list[ConnectorLinkEntry]
    has_more: bool
    next_cursor: str | None = None
    thread_requests: list[ConnectorThreadRequest] = Field(
        default_factory=list,
        description="First page only: thread requests not acked yet, each to ack as its feed event would be.",
    )
    thread_requests_more: bool = False
    answer_requests: list[ConnectorAnswerRequest] = Field(
        default_factory=list,
        description="First page only: the reports this connector was asked to answer and has not, each in the shape "
        "of its `answer.requested` event.",
    )
    answer_requests_more: bool = False


def _cursor_expired() -> HTTPException:
    return HTTPException(
        status_code=410,
        detail={
            "error": "cursor_expired",
            "message": "This cursor has expired: catch up from GET /links, then read on from a new head cursor.",
            "resync": True,
        },
    )


def _invalid_cursor() -> HTTPException:
    return connector_error(400, "invalid_cursor", "The cursor is not one this feed issued.")


def _shares_people(connector_id: str) -> bool:
    current = issue_connectors_repo().get(connector_id)
    return bool(current and current["shares_people"])


@connector_router.get("/feed", response_model=ConnectorFeedPage)
async def read_connector_feed(
    request: Request,
    cursor: str | None = Query(default=None, max_length=512),
    from_: str | None = Query(default=None, alias="from", pattern="^now$", description="`now` takes a head cursor."),
    limit: int = Query(default=FEED_LIMIT_DEFAULT, ge=1, le=FEED_LIMIT_MAX),
    wait: int = Query(default=0, ge=0, le=FEED_WAIT_MAX_SECONDS, description="Seconds to wait for a first event."),
    connector: dict = Depends(require_issue_connector),
) -> ConnectorFeedPage:
    """The events of the connector's linked reports after `cursor`, oldest first. No cursor, or `from=now`, answers
    an empty page with the head cursor. `400 invalid_cursor`; `410 cursor_expired` after an admin resync or once the
    events past the cursor were purged (7 days): catch up from `GET /links` and read on from a new head cursor."""
    from app.api.issues import _public_base_url

    epoch = connector["cursor_epoch"]
    if cursor is None or from_ is not None:
        head = await run_in_threadpool(head_position)
        await run_in_threadpool(record_feed_read, connector["id"], head)
        return ConnectorFeedPage(events=[], cursor=encode_cursor(epoch, head), more=False)
    try:
        given_epoch, position = decode_cursor(cursor)
    except InvalidCursor:
        raise _invalid_cursor() from None
    purged, head = await run_in_threadpool(feed_bounds)
    if position > head:
        raise _invalid_cursor()
    if given_epoch != epoch or position < purged:
        raise _cursor_expired()
    base_url = await run_in_threadpool(_public_base_url, request)
    deadline = time.monotonic() + wait
    shares_people = bool(connector["shares_people"])
    while True:
        try:
            events, position, more = await run_in_threadpool(
                read_page,
                connector["id"],
                after=position,
                limit=limit,
                base_url=base_url,
                responders=Responders(people=shares_people),
            )
        except CursorExpired:
            raise _cursor_expired() from None
        if events or more or time.monotonic() >= deadline:
            break
        await asyncio.sleep(1)
        shares_people = await run_in_threadpool(_shares_people, connector["id"])
    await run_in_threadpool(record_feed_read, connector["id"], position)
    return ConnectorFeedPage(
        events=[ConnectorEvent(**event) for event in events], cursor=encode_cursor(epoch, position), more=more
    )


def _ack_target(connector: dict[str, Any], ack: ConnectorAck) -> dict[str, Any] | str:
    connectors = issue_connectors_repo()
    if ack.event_id is not None:
        event = connectors.visible_event(connector["id"], ack.event_id)
        if event is None or withheld_from_connectors(event):
            return "unknown_event"
        if event["kind"] == "thread.requested" and ack.thread_ref is None:
            return "thread_ref_required"
        return {**event, "comment_id": (event["data"] or {}).get("comment_id")}
    comment = connectors.visible_comment(connector["id"], str(ack.comment_id))
    if comment is None or withheld_from_connectors(comment):
        return "unknown_comment"
    return {**comment, "kind": "comment", "event_id": None, "comment_id": ack.comment_id}


def _ack_one(connector: dict[str, Any], ack: ConnectorAck, responders: Responders) -> dict[str, Any] | str:
    target = _ack_target(connector, ack)
    if isinstance(target, str):
        return target
    try:
        result = issue_connectors_repo().ack(
            connector_id=connector["id"],
            target=target,
            message_id=ack.message_id,
            thread_ref=ack.thread_ref,
            thread_url=ack.thread_url,
            new_link_id=new_link_id(),
            pending_limit=PENDING_COMMENTS_MAX,
        )
    except AckRefused as refused:
        return refused.code
    except IntegrityError as exc:
        for constraint, code in _ACK_CONFLICTS:
            if violates(exc, constraint):
                return code
        raise
    if target["kind"] == "thread.requested":
        result = {**result, **thread_state(target["issue_id"], responders=responders)}
    return {**result, "target": target}


_ACK_CONFLICTS = (
    ("pk_issue_connector_messages", "message_id_taken"),
    ("uq_issue_connector_messages_event", "already_acked_differently"),
    ("uq_issue_connector_links_thread", "thread_ref_taken"),
    ("uq_issue_connector_links_issue", "already_acked_differently"),
)


@connector_router.post("/acks", response_model=ConnectorAckResult)
def ack_connector_events(
    payload: ConnectorAcks, connector: dict = Depends(require_issue_connector)
) -> ConnectorAckResult:
    """Tell Agnes what the connector posted, up to 100 a call: each entry names an `event_id` or a pending
    `comment_id`, with the id of the message it posted, which then counts as delivered and is answered as an echo. A
    `thread.requested` ack carries the `thread_ref` of the thread opened, creates that link, and answers the report's
    status, responder and comments not yet delivered to it. Re-acking with the same message id is a no-op; per-entry
    errors: `invalid_ack`, `unknown_event`, `unknown_comment`, `thread_ref_required`, `message_id_taken`,
    `thread_ref_taken`, `already_acked_differently`."""
    rejected: list[ConnectorAckRejected] = []
    links: list[ConnectorAckLink] = []
    acked = 0
    responders = Responders(people=connector["shares_people"])
    for index, ack in enumerate(payload.acks):
        if (ack.event_id is None) == (ack.comment_id is None):
            rejected.append(ConnectorAckRejected(index=index, error="invalid_ack"))
            continue
        result = _ack_one(connector, ack, responders)
        if isinstance(result, str):
            rejected.append(ConnectorAckRejected(index=index, error=result))
            continue
        acked += 1
        if result["target"]["kind"] == "thread.requested":
            links.append(
                ConnectorAckLink(
                    event_id=str(ack.event_id),
                    report_id=result["target"]["issue_id"],
                    link_id=result["link_id"],
                    status=result["status"],
                    responder=result["responder"],
                    answer=result["answer"],
                    pending_comments=[ConnectorCommentView(**comment_view(c)) for c in result["pending"]],
                    pending_more=result["pending_more"],
                )
            )
    log_safe(
        user_id=connector["service_account_id"],
        action="issue.connector_acked",
        resource=f"issue_connector:{connector['id']}",
        params={"connector_id": connector["id"], "acked": acked, "rejected": len(rejected)},
    )
    return ConnectorAckResult(acked=acked, rejected=rejected, links=links)


@connector_router.get("/links", response_model=ConnectorLinksPage)
def list_connector_links(
    request: Request,
    after: str | None = Query(default=None, max_length=64, description="The `next_cursor` of the previous page."),
    limit: int = Query(default=LINKS_LIMIT_MAX, ge=1, le=LINKS_LIMIT_MAX),
    connector: dict = Depends(require_issue_connector),
) -> ConnectorLinksPage:
    """The connector's links whose report is open or was resolved in the last 7 days, by link id: the answer to a
    resync. Each carries the report, its responder and up to 50 comments not yet delivered to that link. The first
    page also lists the thread requests the connector has not acked yet."""
    from app.api.issues import _public_base_url

    base_url = _public_base_url(request)
    responders = Responders(people=connector["shares_people"])
    entries, next_after = links_page(
        connector["id"], after=after, limit=limit, base_url=base_url, responders=responders
    )
    requests, requests_more = (
        thread_requests(connector["id"], base_url=base_url, responders=responders) if after is None else ([], False)
    )
    answers, answers_more = (
        answer_requests(connector["id"], base_url=base_url, responders=responders) if after is None else ([], False)
    )
    return ConnectorLinksPage(
        data=[ConnectorLinkEntry(**entry) for entry in entries],
        has_more=next_after is not None,
        next_cursor=next_after,
        thread_requests=[ConnectorThreadRequest(**r) for r in requests],
        thread_requests_more=requests_more,
        answer_requests=[ConnectorAnswerRequest(**r) for r in answers],
        answer_requests_more=answers_more,
    )
