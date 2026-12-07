from __future__ import annotations

from datetime import datetime
from typing import Literal, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api._people_search import find_people
from app.api.data_apps import _can_view, _feature_gate, _get_row_or_404
from app.auth.dependencies import get_current_user, reject_keboola_header_credential, require_person_credential
from app.cursor import MAX_OFFSET, decode_cursor, encode_cursor, raise_invalid_cursor
from src.data_apps import ownership_offers
from src.data_apps.ownership_offers import OfferError

router = APIRouter(tags=["data-apps"], dependencies=[Depends(reject_keboola_header_credential)])

PERSON_ONLY_MESSAGE = (
    "Handing an app over needs your own sign-in: a chat assistant or an OAuth connector cannot offer, accept, "
    "decline or cancel it."
)
PERSON_ONLY_HINT = (
    "Do it on the app's settings page, with `agnes app transfer`, or from an MCP client signed in with your "
    "personal token."
)


def require_app_handover_person(request: Request, user: dict = Depends(get_current_user)) -> dict:
    try:
        return require_person_credential(request, user)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        raise HTTPException(
            status_code=403,
            detail={"error": "person_credential_required", "message": PERSON_ONLY_MESSAGE, "hint": PERSON_ONLY_HINT},
        ) from exc


class OfferPerson(BaseModel):
    id: str
    name: str | None = None
    email: str | None = None


class DataAppOwnershipOffer(BaseModel):
    id: str
    app_slug: str | None = Field(default=None, description="Null once the app no longer exists.")
    app_name: str | None = None
    from_user: OfferPerson
    to_user: OfferPerson
    message: str
    status: Literal["pending", "accepted", "declined", "cancelled", "closed"]
    close_reason: str | None = None
    keep_as_collaborator: bool = Field(description="Whether the previous owner becomes a collaborator on accept.")
    owner_data_access: bool = Field(description="The app reads data with its owner's access.")
    owner_data_access_warning: str | None = Field(
        default=None, description="What the new owner agrees to by accepting; set while the offer is pending."
    )
    created_at: datetime
    decided_at: datetime | None = None
    redeploy_required: bool | None = Field(
        default=None, description="Set on the accepting call only: the new owner has to deploy the app."
    )
    redeployed: bool | None = Field(
        default=None, description="Set on the accepting call only: The app was redeployed for the new owner."
    )
    new_owner_can_deploy: bool | None = Field(
        default=None, description="Set on the accepting call only: the new owner may deploy apps."
    )


class DataAppOwnershipOfferList(BaseModel):
    data: list[DataAppOwnershipOffer]
    has_more: bool = False
    next_cursor: str | None = None


class OfferPersonMatch(BaseModel):
    user_id: str
    email: str
    name: str | None = None


class OfferPeopleSearch(BaseModel):
    data: list[OfferPersonMatch]


class OfferCreate(BaseModel):
    to_user_id: str | None = Field(default=None, max_length=200, description="The new owner, by user id.")
    to_email: str | None = Field(default=None, max_length=320, description="The new owner, by email address.")
    message: str = Field(default="", max_length=10000, description="Optional note for them, at most 1000 characters.")
    keep_as_collaborator: bool = Field(default=True, description="Stay on as a collaborator after they accept.")
    confirm_owner_data_access: bool = Field(
        default=False, description="Required while the app reads data with its owner's access."
    )


class OfferAccept(BaseModel):
    confirm_owner_data_access: bool = Field(
        default=False, description="Required while the app reads data with its owner's access."
    )


def _raise(exc: OfferError) -> NoReturn:
    raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc


def _out(result: ownership_offers.OfferResult) -> dict:
    body = ownership_offers.present(result.row)
    body["redeploy_required"] = result.redeploy_required
    body["redeployed"] = result.redeployed
    body["new_owner_can_deploy"] = result.new_owner_can_deploy
    return body


@router.post("/api/data-apps/{slug}/ownership-offers", status_code=201, response_model=DataAppOwnershipOffer)
async def offer_data_app_ownership(
    slug: str, body: OfferCreate, user: dict = Depends(require_app_handover_person)
) -> dict:
    """Offer a hosted app to another person; it changes hands only when they accept.

    Owner only, with a person's credential. Name the person with `to_user_id` or `to_email` (exactly one): an
    active person who is not you. Until they answer nothing changes and you can cancel. On acceptance the app's
    credentials are replaced and it is redeployed when the new owner may deploy; you become a collaborator
    unless `keep_as_collaborator` is false. While the app reads data with its owner's access the call answers
    `409 transfer_needs_confirmation` until `confirm_owner_data_access` is true.

    `404` for anyone who cannot see the app, `403 only_owner_can_offer`, `400 linked_app_has_no_owner_to_transfer`
    or `use_parent_app_slug`, `409 data_app_trashed`, `409 transfer_pending`, `422 invalid_transfer_target`,
    `422 message_too_long`, `429 quota_exceeded` past 50 offers a day.
    """
    _feature_gate()
    row = await run_in_threadpool(_get_row_or_404, slug, user=user)
    if not await run_in_threadpool(_can_view, user, row):
        raise HTTPException(status_code=404, detail="data_app_not_found")
    try:
        created = await run_in_threadpool(
            lambda: ownership_offers.offer(
                row,
                str(user["id"]),
                to_user_id=body.to_user_id,
                to_email=body.to_email,
                message=body.message,
                keep_as_collaborator=body.keep_as_collaborator,
                confirm_owner_data_access=body.confirm_owner_data_access,
            )
        )
    except OfferError as exc:
        _raise(exc)
    return await run_in_threadpool(ownership_offers.present, created)


@router.get("/api/data-apps/{slug}/ownership-offers", response_model=list[DataAppOwnershipOffer])
async def list_data_app_ownership_offers(slug: str, user: dict = Depends(require_app_handover_person)) -> list[dict]:
    """The app's pending ownership offer as a list of at most one, visible to the owner who made it and the
    person it is offered to; empty for anyone else."""
    _feature_gate()
    try:
        row = await run_in_threadpool(_get_row_or_404, slug, user=user, allow_trashed=True)
    except HTTPException:
        return []
    found = await run_in_threadpool(ownership_offers.pending_for_app, row["id"], str(user["id"]))
    return [await run_in_threadpool(ownership_offers.present, found)] if found else []


@router.get("/api/data-app-ownership-offers/people", response_model=OfferPeopleSearch)
def search_offer_recipients(
    q: str = Query(...),
    limit: int = Query(default=10, ge=1, le=10),
    user: dict = Depends(require_app_handover_person),
) -> dict:
    """Type-ahead search behind the app hand-over picker: active people to offer an app to.

    A signed-in person while apps are on, independent of the Artifacts switch. `q` must be 2-64 characters
    after trimming, else `422 invalid_query`; `limit` is at most 10; 30 requests a minute per person
    (`429 rate_limited`). Returns `{data: [{user_id, email, name}]}` of active, non-service people, never the
    caller. Browser-only: the CLI and MCP offer by email or user id.
    """
    _feature_gate()
    return {"data": find_people("data-app-offer-people-search", str(user["id"]), q, limit)}


@router.get("/api/data-app-ownership-offers", response_model=DataAppOwnershipOfferList)
async def list_my_data_app_ownership_offers(
    direction: Literal["incoming", "outgoing"] = Query(
        default="incoming", description="incoming: offered to you; outgoing: offered by you."
    ),
    limit: int = Query(default=50, ge=1, le=50),
    cursor: str | None = Query(default=None, description="The `next_cursor` of the previous page."),
    user: dict = Depends(require_app_handover_person),
) -> dict:
    """Your pending app ownership offers, newest first."""
    _feature_gate()
    try:
        offset = decode_cursor(cursor)
    except ValueError:
        raise_invalid_cursor()
    if offset > MAX_OFFSET:
        raise_invalid_cursor()
    rows, has_more = await run_in_threadpool(
        lambda: ownership_offers.list_pending(str(user["id"]), direction=direction, limit=limit, offset=offset)
    )
    return {
        "data": await run_in_threadpool(lambda: [ownership_offers.present(r) for r in rows]),
        "has_more": has_more,
        "next_cursor": encode_cursor(offset + len(rows)) if has_more else None,
    }


@router.post("/api/data-app-ownership-offers/{offer_id}/accept", response_model=DataAppOwnershipOffer)
async def accept_data_app_ownership_offer(
    offer_id: str, body: OfferAccept | None = None, user: dict = Depends(require_app_handover_person)
) -> dict:
    """Accept the offer and become the app's owner. Only the person it is offered to.

    The previous owner's credentials are revoked first, then the app (and its drafts) moves to you. It is
    redeployed when you may deploy apps; otherwise `redeploy_required` is true and a person who may deploy has
    to do it. A failed redeploy does not undo the transfer. While the app reads data with its owner's access you
    must send `confirm_owner_data_access: true`: from then on it reads what you can reach. Answering again after
    accepting returns the accepted offer. `404 not_found` for anyone else, `409 transfer_closed`.
    """
    _feature_gate()
    confirmed = bool(body and body.confirm_owner_data_access)
    try:
        result = await run_in_threadpool(
            lambda: ownership_offers.accept(offer_id, str(user["id"]), confirm_owner_data_access=confirmed)
        )
    except OfferError as exc:
        _raise(exc)
    return await run_in_threadpool(_out, result)


@router.post("/api/data-app-ownership-offers/{offer_id}/decline", response_model=DataAppOwnershipOffer)
async def decline_data_app_ownership_offer(offer_id: str, user: dict = Depends(require_app_handover_person)) -> dict:
    """Decline the offer; the owner is told and stays the owner. Only the person it is offered to."""
    _feature_gate()
    try:
        result = await run_in_threadpool(ownership_offers.decline, offer_id, str(user["id"]))
    except OfferError as exc:
        _raise(exc)
    return await run_in_threadpool(_out, result)


@router.post("/api/data-app-ownership-offers/{offer_id}/cancel", response_model=DataAppOwnershipOffer)
async def cancel_data_app_ownership_offer(offer_id: str, user: dict = Depends(require_app_handover_person)) -> dict:
    """Withdraw the offer. Only the owner who made it."""
    _feature_gate()
    try:
        result = await run_in_threadpool(ownership_offers.cancel, offer_id, str(user["id"]))
    except OfferError as exc:
        _raise(exc)
    return await run_in_threadpool(_out, result)
