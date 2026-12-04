from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict

from app.api.artifacts_models import (
    ArtifactDataProgress,
    ArtifactDataStatus,
    ArtifactLiveCursorsChoice,
    ArtifactLiveDataStatus,
    ArtifactPresenceRoster,
)
from app.artifacts.access import human_id, require_artifact_level, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from app.observability.metrics import artifact_live_phase
from src.artifacts import reader_data_status
from src.artifacts.errors import ArtifactError
from src.audit_helpers import WindowedAuditGate, log_safe

NO_STORE = "private, no-store"
STATUS_RATE_LIMIT = "120/minute"
PROGRESS_RATE_LIMIT = "180/minute"
PRESENCE_RATE_LIMIT = "30/minute"
CHOICE_RATE_LIMIT = "60/minute"
_PAGE_ID = r"^[A-Za-z0-9_-]{1,64}$"
_ROSTER_AUDIT = WindowedAuditGate(15 * 60)


class _NoStoreRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def no_store(request: Request) -> Response:
            try:
                response = await handler(request)
            except HTTPException as exc:
                raise HTTPException(
                    status_code=exc.status_code,
                    detail=exc.detail,
                    headers={**(exc.headers or {}), "Cache-Control": NO_STORE},
                ) from exc
            except RequestValidationError as exc:
                response = await request_validation_exception_handler(request, exc)
            response.headers["cache-control"] = NO_STORE
            return response

        return no_store


def _require_viewer_switch() -> None:
    from app.switches import switch_value

    if not switch_value("artifact_viewer"):
        raise HTTPException(status_code=404, detail={"error": "artifact_viewer_disabled"})


router = APIRouter(
    tags=["artifacts"],
    route_class=_NoStoreRoute,
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_viewer_switch)],
)
agent_router = APIRouter(
    tags=["artifacts"],
    route_class=_NoStoreRoute,
    dependencies=[Depends(require_artifacts_enabled)],
)
_require_read = require_artifact_level("read")


class LiveCursorsChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visibility: Literal["visible", "hidden"]


def _under_limit(limit: str, scope: str, *identifiers: str) -> None:
    from limits import parse

    from app.auth.rate_limit import limiter

    if limiter.enabled and not limiter.limiter.hit(parse(limit), scope, *identifiers):
        raise HTTPException(status_code=429, detail={"error": "rate_limited"}, headers={"Retry-After": "10"})


def _live() -> Any:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    return attribute(live_data_service(), "reader_snapshot")


def _caller(request: Request, user: Any, level: str) -> reader_data_status.Caller:
    from app.artifacts.reader_auth import interactive_self
    from src.repositories import users_repo
    from src.source_access.principal import is_view_as

    person_id = interactive_self(request, user)
    if person_id is not None:
        row = users_repo().get_by_id(person_id)
        if row is not None and bool(row.get("active", True)) and not row.get("deactivated_at"):
            return reader_data_status.Caller(reader_data_status.READER_SELF, dict(row), level)
    if isinstance(user, dict) and is_view_as(user):
        return reader_data_status.Caller(reader_data_status.READER_VIEW_AS, None, level)
    return reader_data_status.Caller(reader_data_status.READER_NON_INTERACTIVE, None, level)


def _live_version(pub: dict, version: int) -> None:
    from src.repositories import artifacts_repo

    if pub.get("status") == "trashed":
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    row = artifacts_repo().get_version(str(pub["id"]), int(version))
    if row is None or row.get("state") != "live":
        raise HTTPException(status_code=404, detail={"error": "version_not_found", "number": version})


@router.get(
    "/api/artifacts/{artifact_id}/data-status",
    response_model=ArtifactDataStatus,
    response_model_exclude_unset=True,
)
def get_data_status(
    request: Request,
    version: int = Query(..., ge=1, le=1_000_000_000, description="The version the viewer shows."),
    frame: str | None = Query(
        default=None, max_length=4096, description="The frame ticket returned with the version's view code."
    ),
    ctx: Any = Depends(_require_read),
    live: Any = Depends(_live),
) -> dict:
    """Live-data state of one version for the caller, for the artifact viewer's chrome.

    Answers what the reader host would answer this caller's frame for the
    version: freshness, refusals, a held version, whether a refresh may run
    and whether a refresh is under way. Per-reader state goes only to a
    person in their own browser session; view-as, personal access tokens and
    principals get the shared state or nothing. ``frame`` tells whether the
    frame opened with that view code still has live data. Never rows, SQL or
    error text. Behind the ``artifact_viewer`` switch.
    """
    from app.artifacts.reader_auth import browser_reader

    user, pub, level = ctx
    _under_limit(STATUS_RATE_LIMIT, "artifact-viewer-data-status", human_id(user), str(pub["id"]))
    with artifact_live_phase("version"):
        _live_version(pub, version)
        caller = _caller(request, user, level)
    try:
        out = reader_data_status.status_for(live, pub, version, caller, reader=browser_reader(request, user))
    except ArtifactError as exc:
        reason = {"reason": exc.extra["reason"]} if exc.extra.get("reason") else {}
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, **reason}) from exc
    with artifact_live_phase("frame"):
        out["frame"] = reader_data_status.frame_state(
            frame,
            pub,
            user_id=caller.person["id"] if caller.person else None,
            version=version,
            level=level,
        )
    return out


@agent_router.get(
    "/api/artifacts/{artifact_id}/live-data-status",
    response_model=ArtifactLiveDataStatus,
    response_model_exclude_unset=True,
)
def get_live_data_status(
    request: Request,
    version: int | None = Query(
        default=None,
        ge=1,
        le=1_000_000_000,
        description="The version to report on; omit for the version whose live data readers get.",
    ),
    ctx: Any = Depends(_require_read),
    live: Any = Depends(_live),
) -> dict:
    """Live-data state of one version for the caller, with each query's state and timing: for scripts and agents.

    The same service and the same authority rule as the viewer's
    ``data-status``: per-reader (``viewer`` mode) results only for a person
    in their own browser session; a personal access token, an agent or
    view-as gets the shared state, or ``scope: none`` with ``reason:
    not_observable_to_this_credential``. ``scope`` is ``shared``,
    ``personal`` or ``none``; ``reason`` tells ``never_run`` from
    ``not_observable_to_this_credential``, ``held`` and ``no_live_data``.
    Live data belongs to one version, ``served_version`` (the default); any
    other version answers ``scope: none`` with ``reason:
    version_not_current`` (or ``held``) instead of that version's numbers.
    Each query carries ``state``, ``row_count``, ``refreshed_at``,
    ``stale_seconds``, ``result_duration_ms`` (the run behind the result
    shown), ``last_attempt_duration_ms`` and ``last_attempt_status``. A
    status read never runs a query. Never rows, SQL or error text. Behind the
    ``artifacts`` switch only.
    """
    from app.artifacts.reader_auth import browser_reader

    user, pub, level = ctx
    _under_limit(STATUS_RATE_LIMIT, "artifact-live-data-status", human_id(user), str(pub["id"]))
    number = version if version is not None else _served_head(pub)
    if number is None:
        raise HTTPException(status_code=404, detail={"error": "version_not_found", "number": None})
    _live_version(pub, number)
    caller = _caller(request, user, level)
    try:
        return reader_data_status.agent_status_for(live, pub, number, caller, reader=browser_reader(request, user))
    except ArtifactError as exc:
        reason = {"reason": exc.extra["reason"]} if exc.extra.get("reason") else {}
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, **reason}) from exc


@router.get(
    "/api/artifacts/{artifact_id}/data-progress",
    response_model=ArtifactDataProgress,
    response_model_exclude_unset=True,
)
def get_data_progress(
    request: Request,
    version: int = Query(..., ge=1, le=1_000_000_000, description="The version the viewer shows."),
    ctx: Any = Depends(_require_read),
    live: Any = Depends(_live),
) -> dict:
    """How far the caller's own fetch run for this artifact has got.

    ``{state: "idle"}`` unless the caller is a person in their own browser
    session, the artifact is in ``viewer`` mode with fetches, the version's
    data is not held and the fetch gates pass; then the reader host's own
    progress record. Behind the ``artifact_viewer`` switch.
    """
    user, pub, level = ctx
    _under_limit(PROGRESS_RATE_LIMIT, "artifact-viewer-data-progress", human_id(user), str(pub["id"]))
    _live_version(pub, version)
    caller = _caller(request, user, level)
    try:
        return reader_data_status.progress_for(live, pub, version, caller)
    except ArtifactError:
        return {"state": "idle"}


def _roster_gate(request: Request, user: Any, pub: dict, version: int, page: str | None) -> tuple[str, str] | None:
    from app.artifacts import presence
    from app.artifacts.reader_auth import interactive_self

    person = interactive_self(request, user)
    if person is None:
        return None
    if not presence.switch_on() or not presence.artifact_open(pub) or not presence.version_live(pub, version, page):
        return None
    return person, presence.visibility_of(person)


def _served_head(pub: dict) -> int | None:
    from src.artifacts.code_review import reader_view

    head = reader_view(pub).get("head_version")
    return int(head) if head is not None else None


def _seen_head(pub: dict, level: str) -> int | None:
    from src.artifacts.code_review import as_seen_at

    head = as_seen_at(pub, level).get("head_version")
    return int(head) if head is not None else None


def _roster(artifact_id: str, version: int, page: str | None) -> tuple[int, list[dict]]:
    from app.artifacts import presence, presence_hub

    room = presence_hub.hub().rooms.get(presence.room_key(artifact_id, version, page))
    if room is None:
        return 0, []
    people: dict[str, dict] = {}
    for peer in list(room.local.values()):
        if peer.visible and peer.user_key not in people and len(people) < presence_hub.MAX_PEERS_LISTED:
            people[peer.user_key] = {"u": peer.user_key, "name": peer.name, "colour": peer.colour}
    return room.count(), list(people.values())


@router.get(
    "/api/artifacts/{artifact_id}/presence",
    response_model=ArtifactPresenceRoster,
    response_model_exclude_unset=True,
)
async def get_presence(
    request: Request,
    version: int = Query(..., ge=1, le=1_000_000_000, description="The version the viewer shows."),
    page_id: str | None = Query(
        default=None, pattern=_PAGE_ID, description="The Page's id; the home document when omitted."
    ),
    ctx: Any = Depends(_require_read),
) -> dict:
    """Who is reading this version (or Page) now, for the artifact viewer.

    Only people who chose to be shown are listed, at most 50, with the name
    and colour the live-cursor socket uses. ``enabled`` is false, with nobody
    listed, unless the caller is a person in their own browser session and
    live cursors are on for the instance and the artifact. ``visibility`` is
    the caller's own choice. ``head_version`` is the newest version the caller
    may read, answered whether live cursors are on or not, so the viewer
    notices a new version while it is open. Behind the ``artifact_viewer``
    switch.
    """
    user, pub, level = ctx
    await asyncio.to_thread(
        _under_limit, PRESENCE_RATE_LIMIT, "artifact-viewer-presence", human_id(user), str(pub["id"])
    )
    head = await asyncio.to_thread(_seen_head, pub, level)
    gate = await asyncio.to_thread(_roster_gate, request, user, pub, version, page_id)
    if gate is None:
        return {"enabled": False, "visibility": "unset", "count": 0, "people": [], "head_version": head}
    person, visibility = gate
    count, people = _roster(str(pub["id"]), version, page_id)
    if _ROSTER_AUDIT.should_log((person, str(pub["id"]), version, page_id or "")):
        await asyncio.to_thread(
            log_safe,
            user_id=person,
            action="artifact.presence.read",
            resource=f"artifact:{pub['id']}",
            params={"version": version, "page": bool(page_id), "listed": len(people)},
        )
    return {"enabled": True, "visibility": visibility, "count": count, "people": people, "head_version": head}


@router.put(
    "/api/me/artifact-live-cursors",
    response_model=ArtifactLiveCursorsChoice,
    response_model_exclude_unset=True,
)
def put_live_cursors_choice(
    request: Request, body: LiveCursorsChoiceBody, user: Any = Depends(get_current_user)
) -> dict:
    """Show or hide the caller's cursor and name to others reading the same artifact page.

    The caller's own choice, the same for every artifact. Only a person in
    their own browser session may make it: a personal access token, an agent,
    a shared session or an admin's view-as get ``403
    interactive_session_required``. The person's open live-cursor sockets
    apply it at once. ``404`` while live cursors or the ``artifact_viewer``
    switch is off.
    """
    from app.artifacts import presence
    from app.artifacts.reader_auth import interactive_self

    if not presence.switch_on():
        raise HTTPException(status_code=404, detail={"error": "live_cursors_disabled"})
    person = interactive_self(request, user)
    if person is None:
        raise HTTPException(status_code=403, detail={"error": "interactive_session_required"})
    _under_limit(CHOICE_RATE_LIMIT, "artifact-viewer-live-cursors", person)
    if presence.visibility_of(person) == body.visibility:
        return {"visibility": body.visibility}
    stored = presence.set_visibility(person, body.visibility)
    log_safe(
        user_id=person,
        action="user.artifact_live_cursors.update",
        resource=f"user:{person}",
        params={"visibility": stored, "surface": "viewer"},
    )
    return {"visibility": stored}
