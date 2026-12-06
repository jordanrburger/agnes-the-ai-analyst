from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict

from app.artifacts.access import require_artifacts_enabled
from app.auth.dependencies import get_current_user

router = APIRouter(tags=["artifacts"], dependencies=[Depends(require_artifacts_enabled)])

PreparedState = Literal[
    "active",
    "paused_signin",
    "paused_failures",
    "paused_budget",
    "paused_capacity",
    "paused_inactive",
    "needs_reconsent",
]


class PreparedNumbersState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available: bool
    reason: str | None = None
    consent: bool
    state: PreparedState | None = None
    prepared_at: datetime | None = None
    expires_at: datetime | None = None
    last_error_code: str | None = None
    offer_after_s: int | None = None


class PreparedNumbersItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str
    title: str
    state: PreparedState
    prepared_at: datetime | None = None
    last_open_at: datetime | None = None
    last_error_code: str | None = None
    switched_on_at: datetime


class PreparedNumbersList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    items: list[PreparedNumbersItem]


def _person(request: Request, user: Any) -> str:
    from src.artifacts.prepared_numbers import main_origin_person

    person = main_origin_person(request, user)
    if person is None:
        raise HTTPException(status_code=403, detail={"error": "interactive_session_required"})
    return person


def _csrf(request: Request) -> None:
    from app.web.csrf import web_csrf_ok

    if not web_csrf_ok(request, request.headers.get("x-csrf-token", "")):
        raise HTTPException(status_code=403, detail={"error": "csrf_check_failed"})


def _enabled() -> None:
    from src.artifacts import prepared_numbers

    if not prepared_numbers.enabled():
        raise HTTPException(status_code=404, detail={"error": "prepared_numbers_disabled"})


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"error": "artifact_not_found"})


def _granted(user: Any, artifact: dict | None) -> bool:
    from src.artifacts.prepared_numbers import granted_reader

    return granted_reader(user, artifact)


def _person_with_report(artifact_id: str, request: Request, user: Any, *, change: bool = False) -> tuple[str, dict]:
    from src.artifacts.code_review import reader_view
    from src.artifacts.prepared_numbers import main_origin_person
    from src.repositories import artifacts_repo

    if change:
        _csrf(request)
    person = main_origin_person(request, user)
    if person is None:
        raise _not_found()
    artifact = artifacts_repo().get(artifact_id)
    if not _granted(user, artifact):
        raise _not_found()
    assert artifact is not None
    return person, reader_view(artifact)


NO_LONGER_OPEN = "A report you can no longer open"


def _shown_title(row: dict, user: Any) -> str:
    from src.repositories import artifacts_repo

    if not _granted(user, artifacts_repo().get(str(row["artifact_id"]))):
        return NO_LONGER_OPEN
    return str(row.get("title") or "Untitled")


def _raise(exc: Any) -> None:
    raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc


@router.get("/api/me/prepared-numbers", response_model=PreparedNumbersList)
def list_prepared_numbers(request: Request, user: Any = Depends(get_current_user)) -> dict:
    """The reports this instance keeps ready for the caller with their own sign-in.

    Only the person in their own browser session: a personal access token, an
    agent, a chat session or an admin's view-as get ``403
    interactive_session_required``. ``404 prepared_numbers_disabled`` while the
    ``artifact_prepared_numbers`` switch is off. Carries no numbers.
    """
    _enabled()
    person = _person(request, user)
    from src.repositories import artifact_prepared_numbers_repo

    rows = artifact_prepared_numbers_repo().list_for_user(person)
    return {
        "enabled": True,
        "items": [
            {
                "artifact_id": row["artifact_id"],
                "title": _shown_title(row, user),
                "state": row["state"],
                "prepared_at": row.get("computed_at"),
                "last_open_at": row.get("last_open_at"),
                "last_error_code": row.get("last_error_code"),
                "switched_on_at": row["created_at"],
            }
            for row in rows
        ],
    }


@router.delete("/api/me/prepared-numbers", status_code=204)
def switch_off_all_prepared_numbers(request: Request, user: Any = Depends(get_current_user)) -> Response:
    """Switch off prepared numbers for every report and delete what the server kept.

    Only the person in their own browser session. ``404
    prepared_numbers_disabled`` while the switch is off.
    """
    _enabled()
    _csrf(request)
    person = _person(request, user)
    from src.artifacts import prepared_numbers

    prepared_numbers.withdraw_all(person, surface="list")
    return Response(status_code=204)


@router.get("/api/me/prepared-numbers/{artifact_id}", response_model=PreparedNumbersState)
def prepared_numbers_state(artifact_id: str, request: Request, user: Any = Depends(get_current_user)) -> dict:
    """Whether the caller keeps their numbers of this report ready, and since when.

    Only the person in their own browser session with read access to the report; anyone else, and a
    report that does not exist, get the same ``404 artifact_not_found``. Never carries a number.
    """
    _enabled()
    person, artifact = _person_with_report(artifact_id, request, user)
    from src.artifacts import prepared_numbers
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    return prepared_numbers.state_of(attribute(live_data_service(), "prepared_numbers"), artifact, person)


@router.put("/api/me/prepared-numbers/{artifact_id}", response_model=PreparedNumbersState)
def switch_on_prepared_numbers(artifact_id: str, request: Request, user: Any = Depends(get_current_user)) -> dict:
    """Keep the caller's numbers of this per-reader report ready.

    The server keeps the caller's last numbers encrypted for at most 72 hours and
    computes them again each working-day morning with the caller's own sign-in.
    Only the person in their own browser session may switch it on (an admin's view-as browser gets
    ``403 view_as_read_only`` from the read-only view-as guard before any check here): a personal
    access token, an agent, a chat session or an admin's view-as get ``403
    interactive_session_required`` on the list routes and ``404 artifact_not_found`` here, the same
    answer as for a missing report. ``409 not_per_reader`` for a report without
    per-reader data, ``409 vault_key_unstable`` when the server has no stable
    encryption key.
    """
    _enabled()
    person, artifact = _person_with_report(artifact_id, request, user, change=True)
    from src.artifacts import prepared_numbers
    from src.artifacts.errors import ArtifactError
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    live = attribute(live_data_service(), "prepared_numbers")
    try:
        prepared_numbers.give_consent(live, artifact, dict(user), surface="viewer")
    except ArtifactError as exc:
        _raise(exc)
    return prepared_numbers.state_of(live, artifact, person)


@router.delete("/api/me/prepared-numbers/{artifact_id}", status_code=204)
def switch_off_prepared_numbers(artifact_id: str, request: Request, user: Any = Depends(get_current_user)) -> Response:
    """Stop keeping the caller's numbers of this report and delete what the server kept.

    Only the person in their own browser session. Switching off an artifact the
    caller can no longer read still works: it only deletes their own row.
    """
    _enabled()
    _csrf(request)
    person = _person(request, user)
    from src.artifacts import prepared_numbers

    prepared_numbers.withdraw({"id": artifact_id}, person, surface="viewer")
    return Response(status_code=204)
