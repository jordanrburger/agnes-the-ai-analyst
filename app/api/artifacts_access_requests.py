from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response
from pydantic import BaseModel, Field

from app.api.artifacts import _translate
from app.api.sharing import ShareDataBlocker
from app.auth.dependencies import require_person_credential
from app.cursor import MAX_OFFSET
from app.switches import switch_value
from src.artifacts import access_request_notify, access_requests
from src.artifacts.errors import ArtifactError
from src.artifacts.service import service
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/artifacts/access-requests", tags=["artifacts"])

RequestStatus = Literal["pending", "approved", "declined", "resolved", "cancelled"]


class AccessRequestCreate(BaseModel):
    share_id: str = Field(
        min_length=1, max_length=200, description="The share id of the link that could not be opened."
    )
    message: str = Field(default="", description="Optional note for the owner, at most 1000 characters.")


class AccessRequestCreated(BaseModel):
    id: str
    status: RequestStatus
    created_at: datetime


class AccessRequester(BaseModel):
    id: str
    name: str | None = None
    email: str | None = None


class AccessRequestDataOutcome(BaseModel):
    data: Literal["will_see_data", "needs_data_approval", "blocked", "no_shared_data"] = Field(
        description="What the requester would get from the live data if the request were approved now."
    )
    reason: str | None = None
    approvable: bool = Field(
        description="Whether approving would be accepted; false when the live-data account may not serve the requester."
    )
    blockers: list[ShareDataBlocker] = Field(
        default_factory=list, description="What stops the live data for everyone who can open the artifact."
    )


class AccessRequestItem(BaseModel):
    id: str
    artifact_id: str
    artifact_title: str | None = None
    requester: AccessRequester
    message: str
    status: RequestStatus
    created_at: datetime
    decided_at: datetime | None = None
    data_outcome: AccessRequestDataOutcome | None = Field(
        default=None, description="Pending requests the caller may approve; null otherwise."
    )


class AccessRequestDetail(AccessRequestItem):
    granted_level: str | None = None


class AccessRequestList(BaseModel):
    items: list[AccessRequestItem]


class AccessRequestRef(BaseModel):
    id: str
    created_at: datetime


class AccessRequestContext(BaseModel):
    owner_name: str | None = Field(
        default=None, description="The owner's display name; null when it is missing or looks like an email."
    )
    recipient: Literal["owner", "admins"] = Field(
        description="Who can answer the request: the owner, or the instance administrators when the owner cannot."
    )
    updated_at: datetime | None = Field(default=None, description="When the artifact was last updated.")


class AccessRequestMine(BaseModel):
    state: Literal["form", "pending", "declined", "has_access"]
    request: AccessRequestRef | None = None
    reader_url: str | None = None
    context: AccessRequestContext | None = Field(
        default=None,
        description="Owner, recipient and last update of the artifact; null while the rollout switch "
        "`artifact_access_request_context` is off and when state is `has_access`.",
    )


class AccessRequestDecided(BaseModel):
    id: str
    artifact_id: str
    status: RequestStatus
    created_at: datetime
    decided_at: datetime | None = None
    granted_level: str | None = None


def _item(row: dict) -> dict:
    return {
        "id": row["id"],
        "artifact_id": row["artifact_id"],
        "artifact_title": row.get("artifact_title"),
        "requester": {
            "id": row["requester_user_id"],
            "name": row.get("requester_name"),
            "email": row.get("requester_email"),
        },
        "message": row["message"],
        "status": row["status"],
        "created_at": row["created_at"],
        "decided_at": row.get("decided_at"),
    }


@router.post("", status_code=201, response_model=AccessRequestCreated)
def create_access_request(
    body: AccessRequestCreate,
    response: Response,
    background: BackgroundTasks,
    user: dict = Depends(require_person_credential),
) -> dict:
    """Ask the owner of the artifact behind a share link for Reader access.

    Answers `201` for a new request and `200` with the existing one when a
    request from the caller is already pending. `404 not_found` when the link
    is not current or the caller may not ask (nothing about the artifact is
    revealed), `409 request_declined_recently` inside the 7-day cooldown after
    a decline, `422 message_too_long` past 1000 characters, `429
    quota_exceeded` past 150 requests a day.
    """
    try:
        row, created = access_requests.create_request(body.share_id, user, body.message, notify=False)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if created:
        background.add_task(access_request_notify.notify_owner, row["id"])
    else:
        response.status_code = 200
    log_safe(
        user_id=str(user["id"]),
        action="artifact.access_request.create",
        resource=row["artifact_id"],
        params={"request_id": row["id"], "created": created},
    )
    return row


@router.get("", response_model=AccessRequestList)
def list_access_requests(
    artifact_id: str | None = Query(default=None, description="Only requests for this artifact."),
    request_id: str | None = Query(
        default=None, max_length=200, description="Only this pending request; an empty list when it is not open."
    ),
    status: RequestStatus = Query(default="pending"),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: dict = Depends(require_person_credential),
) -> dict:
    """Access requests for artifacts the caller owns; an Admin sees every
    artifact's. Pending requests whose requester already has access, was
    deactivated, or whose artifact is in the bin are left out."""
    try:
        rows = access_requests.list_requests(
            user, artifact_id=artifact_id, request_id=request_id, status=status, limit=limit, offset=offset
        )
        outcomes = access_requests.data_outcomes(rows, user)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {"items": [{**_item(r), "data_outcome": outcomes.get(r["id"])} for r in rows]}


@router.get("/mine", response_model=AccessRequestMine)
def my_access_request_state(
    response: Response,
    share_id: str = Query(min_length=1, max_length=200),
    user: dict = Depends(require_person_credential),
) -> dict:
    """The caller's own state for a share link: `form` (may ask), `pending`,
    `declined` (inside the cooldown) or `has_access` (with the `reader_url` to open). `404 not_found` when the
    link is not current or the caller may not ask."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    try:
        state, request, artifact = access_requests.request_page_state(share_id, user)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    ref = {"id": request["id"], "created_at": request["created_at"]} if request else None
    reader_url = None
    context = None
    if state is access_requests.RequestState.HAS_ACCESS:
        reader_url = service().reader_urls(artifact).get("url")
    elif switch_value("artifact_access_request_context"):
        context = access_requests.page_context(artifact)
    return {"state": state.value, "request": ref, "reader_url": reader_url, "context": context}


def _decided(row: dict, user: Any, action: str) -> dict:
    log_safe(
        user_id=str(user["id"]),
        action=action,
        resource=row["artifact_id"],
        params={"request_id": row["id"], "status": row["status"], "granted_level": row.get("granted_level")},
    )
    return row


@router.get("/{request_id}", response_model=AccessRequestDetail)
def get_access_request(
    request_id: str,
    response: Response,
    user: dict = Depends(require_person_credential),
) -> dict:
    """One access request, for its artifact's owner or an Admin: the page an
    owner's request email links to. Any status, so a request answered
    elsewhere says so. `404 not_found` for anyone else and while the rollout
    switch `artifact_quick_share` is off."""
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    try:
        row = access_requests.get_for_decider(request_id, user)
        outcome = access_requests.data_outcomes([row], user).get(row["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {
        **_item(row),
        "granted_level": row.get("granted_level"),
        "data_outcome": outcome,
    }


class AccessRequestDecision(BaseModel):
    decision: Literal["approve", "decline"]
    level: str | None = Field(
        default=None,
        description='The role an approval grants: "reader", "commenter" or "editor" (or "read", "contribute", '
        '"manage"). Omitted: Reader. A role other than Reader needs the rollout switch `artifact_quick_share`.',
    )


@router.post("/{request_id}/decision", response_model=AccessRequestDecided)
def decide_access_request(
    request_id: str,
    body: AccessRequestDecision,
    background: BackgroundTasks,
    user: dict = Depends(require_person_credential),
) -> dict:
    """Approve or decline the request (owner or Admin).

    `approve` grants the requester the role in `level` (Reader when omitted):
    it adds one grant and keeps every other. `422 invalid_level` for an
    unknown role, `422 level_not_available` for a role other than Reader
    while `artifact_quick_share` is off. `decline` tells the requester once, neutrally, with no
    reviewer identity. `404 not_found` for anyone who may not decide, `409
    request_closed` when the request was already answered or is no longer
    open, `409 audience_exceeded` when the artifact's audience rule forbids
    the grant."""
    try:
        if body.decision == "approve":
            row = access_requests.approve(request_id, user, access_requests.approval_level(body.level))
        else:
            row = access_requests.decline(request_id, user, notify=False)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if body.decision == "decline" and row["status"] == "declined":
        background.add_task(access_request_notify.notify_declined, row)
    return _decided(row, user, f"artifact.access_request.{body.decision}")
