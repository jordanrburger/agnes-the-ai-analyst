from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Query
from pydantic import BaseModel, Field

from app.api.artifacts import _translate
from app.api.artifacts_models import OwnershipTransfer
from app.auth.dependencies import get_current_user, require_person_credential
from app.cursor import MAX_OFFSET, decode_cursor, encode_cursor, raise_invalid_cursor
from src.artifacts import ownership_offer_notify, ownership_offers
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe

router = APIRouter(tags=["artifacts"])


class OwnershipTransferCreate(BaseModel):
    to_user_id: str | None = Field(
        default=None, max_length=200, description="The person to hand the artifact to, by user id."
    )
    to_email: str | None = Field(
        default=None, max_length=320, description="The person to hand the artifact to, by email address."
    )
    message: str = Field(default="", max_length=10000, description="Optional note for them, at most 1000 characters.")


class OwnershipTransferList(BaseModel):
    data: list[OwnershipTransfer]
    has_more: bool = Field(default=False, description="More offers exist past this page.")
    next_cursor: str | None = Field(
        default=None, description="Pass as `cursor` to read the next page; null when there is none."
    )


PERSON_ONLY_MESSAGE = (
    "Ownership changes need your own sign-in: a chat assistant or an OAuth connector cannot offer, accept, "
    "decline or cancel them."
)
PERSON_ONLY_HINT = (
    "Do it on the artifact page, with `agnes artifact transfer`, or from an MCP client signed in with your "
    "personal token."
)


def require_ownership_person(request: Request, user: dict = Depends(get_current_user)) -> dict:
    try:
        return require_person_credential(request, user)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        raise HTTPException(
            status_code=403,
            detail={"error": "person_credential_required", "message": PERSON_ONLY_MESSAGE, "hint": PERSON_ONLY_HINT},
        ) from exc


def _decided(user: Any, action: str, row: dict, extra: dict | None = None) -> None:
    log_safe(
        user_id=str(user["id"]),
        action=action,
        resource=row["artifact_id"],
        params={"transfer_id": row["id"], "status": row["status"], **(extra or {})},
    )


@router.post("/api/artifacts/{artifact_id}/ownership-transfer", status_code=201, response_model=OwnershipTransfer)
def offer_ownership(
    artifact_id: str,
    body: OwnershipTransferCreate,
    background: BackgroundTasks,
    user: dict = Depends(require_ownership_person),
) -> dict:
    """Offer the artifact to another person; it changes hands only when they accept.

    Owner only, with a person's credential: a session or a personal access
    token. Name the person with `to_user_id` or `to_email` (exactly one); they
    must be an active person on this instance and not you. Until they answer
    nothing changes and you can cancel. On acceptance you stay an Editor. The
    offered person is told by inbox, email and chat, and sees the title, your
    name and your message.

    `404 not_found` for anyone who cannot open the artifact, `403
    insufficient_level` for a reader who is not its owner or a credential that
    is not a person's, `409 artifact_trashed`, `409 use_workflow_handover` for
    a workflow, `409 transfer_pending` while an offer is open, `409
    audience_exceeded` when the live data would reach people the backing
    account does not cover, `422 invalid_transfer_target`, `422
    message_too_long`, `429 quota_exceeded` past 50 offers a day.
    """
    try:
        row = ownership_offers.offer(
            artifact_id, user, to_user_id=body.to_user_id, to_email=body.to_email, message=body.message
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    background.add_task(ownership_offer_notify.notify_target, row["id"])
    log_safe(
        user_id=str(user["id"]),
        action="artifact.ownership.offer",
        resource=artifact_id,
        params={"transfer_id": row["id"], "to_user_id": row["to_user_id"], "message_chars": len(row["message"])},
    )
    return ownership_offers.present(row, user)


@router.get("/api/artifacts/{artifact_id}/ownership-transfer", response_model=OwnershipTransfer | None)
def get_artifact_ownership_transfer(artifact_id: str, user: dict = Depends(require_ownership_person)) -> dict | None:
    """The artifact's pending ownership offer, or `null`. Only the owner who made it and the person it
    is offered to see it; for anyone else the answer is `null`."""
    try:
        row = ownership_offers.pending_for_artifact(artifact_id, user)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return ownership_offers.present(row, user) if row else None


@router.get("/api/artifact-ownership-transfers/{transfer_id}", response_model=OwnershipTransfer)
def get_ownership_transfer(transfer_id: str, user: dict = Depends(require_ownership_person)) -> dict:
    """One offer, of any status. `404 not_found` for anyone but the owner who made it and the person it
    is offered to."""
    try:
        row = ownership_offers.get_offer(transfer_id, user)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return ownership_offers.present(row, user)


@router.post("/api/artifact-ownership-transfers/{transfer_id}/accept", response_model=OwnershipTransfer)
def accept_ownership_transfer(
    transfer_id: str, background: BackgroundTasks, user: dict = Depends(require_ownership_person)
) -> dict:
    """Accept the offer and become the artifact's owner, as the artifact is at this moment.

    Only the person it is offered to, with a person's credential. The previous
    owner becomes an Editor and is told. Answering again after accepting
    returns the accepted offer without doing anything twice. `404 not_found`
    for anyone else, `409 transfer_closed` when the offer was cancelled,
    declined or overtaken, `409 audience_exceeded` (no names) when the owner has
    to change who the live data reaches first: the offer then stays open.
    """
    try:
        result = ownership_offers.accept(transfer_id, user)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    row = result.row
    if result.changed:
        background.add_task(ownership_offer_notify.notify_outcome, row["id"])
        _decided(user, "artifact.ownership.offer_accept", row)
        log_safe(
            user_id=str(user["id"]),
            action="artifact.ownership.transfer",
            resource=row["artifact_id"],
            params={
                "from_user_id": row["from_user_id"],
                "to_user_id": row["to_user_id"],
                "via": "offer",
                "transfer_id": row["id"],
            },
        )
    return ownership_offers.present(row, user)


@router.post("/api/artifact-ownership-transfers/{transfer_id}/decline", response_model=OwnershipTransfer)
def decline_ownership_transfer(
    transfer_id: str, background: BackgroundTasks, user: dict = Depends(require_ownership_person)
) -> dict:
    """Decline the offer; the owner is told and stays the owner. Only the person it is offered to. `404
    not_found` for anyone else, `409 transfer_closed` when it is no longer open; declining again returns
    the declined offer."""
    try:
        result = ownership_offers.decline(transfer_id, user)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if result.changed:
        background.add_task(ownership_offer_notify.notify_outcome, result.row["id"])
        _decided(user, "artifact.ownership.offer_decline", result.row)
    return ownership_offers.present(result.row, user)


@router.post("/api/artifact-ownership-transfers/{transfer_id}/cancel", response_model=OwnershipTransfer)
def cancel_ownership_transfer(transfer_id: str, user: dict = Depends(require_ownership_person)) -> dict:
    """Withdraw the offer. Only the owner who made it, by the offer's id, so a stale screen cannot withdraw a
    newer offer. `404 not_found` for anyone else, `409 transfer_closed` when it is no longer open; cancelling
    again returns the cancelled offer."""
    try:
        result = ownership_offers.cancel(transfer_id, user)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if result.changed:
        _decided(user, "artifact.ownership.offer_cancel", result.row)
    return ownership_offers.present(result.row, user)


@router.get("/api/me/artifact-ownership-transfers", response_model=OwnershipTransferList)
def list_my_ownership_transfers(
    direction: Literal["incoming", "outgoing"] = Query(
        default="incoming", description="incoming: offered to you; outgoing: offered by you."
    ),
    limit: int = Query(default=50, ge=1, le=50),
    cursor: str | None = Query(default=None, description="The `next_cursor` of the previous page."),
    user: dict = Depends(require_ownership_person),
) -> dict:
    """Your pending ownership offers, newest first."""
    try:
        offset = decode_cursor(cursor)
    except ValueError:
        raise_invalid_cursor()
    if offset > MAX_OFFSET:
        raise_invalid_cursor()
    try:
        rows, has_more = ownership_offers.list_pending(user, direction=direction, limit=limit, offset=offset)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {
        "data": [ownership_offers.present(row, user) for row in rows],
        "has_more": has_more,
        "next_cursor": encode_cursor(offset + len(rows)) if has_more else None,
    }
