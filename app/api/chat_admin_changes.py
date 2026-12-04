from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

import anyio
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.auth.access import require_chat_access
from app.auth.dependencies import credential_chat_session_id, get_current_user, require_session_token
from app.auth.public_url import public_base_url
from app.auth.session_principal import PRINCIPAL_TYPES
from app.chat import admin_changes
from app.chat.admin_change_execute import DecisionRefused, decide, execute
from app.chat.types import validate_chat_session_id
from app.instance_config import get_instance_brand_short

logger = logging.getLogger(__name__)


def _require_writes_on(user: Any = Depends(get_current_user)) -> None:
    from app.auth.admin_gate import chat_admin_writes_on
    from src.repositories import use_pg
    from src.repository_errors import RequiresPostgresBackend

    if not use_pg():
        raise RequiresPostgresBackend("chat_admin_changes")
    if not chat_admin_writes_on():
        raise HTTPException(
            status_code=404,
            detail={
                "code": "chat_admin_writes_disabled",
                "message": "Admin changes from a chat are turned off on this instance.",
            },
        )


router = APIRouter(tags=["chat-admin-changes"], dependencies=[Depends(_require_writes_on)])

MAX_WAITERS_PER_CHANGE = 4
_waiters: dict[str, int] = {}

_STATE_REFUSALS: dict[str, tuple[int, str, str]] = {
    "declined": (403, "admin_change_declined", "The person declined this admin change."),
    "expired": (410, "admin_change_expired", "This admin change expired before the person decided."),
    "failed": (502, "admin_change_failed", "This admin change did not complete."),
}


class AdminChangeView(BaseModel):
    model_config = ConfigDict(extra="ignore")

    request_id: str
    chat_session_id: str | None = None
    state: str
    state_reason: str | None = None
    category: str | None = None
    policy: str | None = None
    expires_at: str | None = None
    digest: str | None = None
    preview: dict[str, Any] | None = None
    turn_id: str | None = None
    created_at: str | None = None
    result_status: int | None = None


class AdminChangeList(BaseModel):
    changes: list[AdminChangeView]


class AdminChangeDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["run", "decline"]
    digest: str


class AdminChangeDecisionResponse(BaseModel):
    request_id: str
    state: str


class OutsideContentSource(BaseModel):
    kind: str
    label: str
    first_seen_at: str | None = None


class OutsideContentState(BaseModel):
    tainted: bool
    sources: list[OutsideContentSource]


class OutsideContentClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seen_up_to: datetime | None = Field(
        default=None,
        description="The latest first_seen_at the banner showed; only marks first seen by then are cleared.",
    )


class OutsideContentCleared(BaseModel):
    cleared: int
    tainted: bool


def _refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _now() -> datetime:
    return datetime.now(UTC)


def _origin(value: str) -> str:
    parts = urlsplit(value)
    return f"{parts.scheme}://{parts.netloc}".lower() if parts.scheme and parts.netloc else ""


def _require_same_origin(request: Request) -> None:
    sent = _origin(request.headers.get("origin") or "")
    expected = _origin(public_base_url(request=request))
    if not sent or sent != expected:
        raise _refuse(
            403, "admin_change_origin", f"This decision must come from the {get_instance_brand_short()} web app."
        )


def _person(user: Any) -> dict:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not user.get("id"):
        raise _refuse(403, "admin_change_person_only", "Only the person who owns this conversation can do this.")
    return user


def _session_or_none(chat_id: str) -> Any:
    try:
        validate_chat_session_id(chat_id)
    except ValueError:
        return None
    from src import repositories

    return repositories.chat_session_repo().get_session(chat_id)


def _refuse_hidden(session: Any, user: Any) -> None:
    from src.source_access import session_audience

    if session_audience.hidden_under_view_as(session, user):
        raise HTTPException(status_code=404)


def _owned_session(request: Request, chat_id: str, user: dict) -> Any:
    session = _session_or_none(chat_id)
    if session is None or session.user_email != user.get("email"):
        raise HTTPException(status_code=404)
    bound = credential_chat_session_id(request)
    if bound is not None and bound != chat_id:
        raise HTTPException(status_code=404)
    return session


def _changes() -> Any:
    from src import repositories

    return repositories.chat_admin_changes_repo()


def _outside() -> Any:
    from src import repositories

    return repositories.chat_outside_content_repo()


def _audit(user_id: str, action: str, resource: str, params: dict[str, Any], result: str = "success") -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=user_id, action=action, resource=resource, params=params, result=result)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _sources(marks: list[dict]) -> list[OutsideContentSource]:
    return [
        OutsideContentSource(
            kind=str(mark["source_kind"]),
            label=str(mark["source_label"]),
            first_seen_at=_iso(mark.get("first_seen_at")),
        )
        for mark in marks
    ]


@router.post(
    "/api/chat/admin-changes/{change_id}/decision",
    response_model=AdminChangeDecisionResponse,
    dependencies=[Depends(require_chat_access)],
    responses={202: {"model": AdminChangeDecisionResponse}},
)
def decide_admin_change(
    change_id: str,
    body: AdminChangeDecisionRequest,
    request: Request,
    response: Response,
    background: BackgroundTasks,
    user: dict = Depends(require_session_token),
) -> AdminChangeDecisionResponse:
    person = _person(user)
    _require_same_origin(request)
    try:
        outcome = decide(
            change_id=change_id,
            user_id=str(person["id"]),
            decision=body.decision,
            digest=body.digest,
            now=_now(),
        )
    except DecisionRefused as refused:
        raise _refuse(refused.status, refused.code, refused.message) from None
    if outcome["state"] == "approved":
        background.add_task(execute, request.app, change_id, outcome["execution_jti"])
        response.status_code = 202
    return AdminChangeDecisionResponse(request_id=change_id, state=outcome["state"])


async def _wait(change_id: str, seconds: int) -> None:
    deadline = asyncio.get_running_loop().time() + seconds
    await admin_changes.wait_for_change(change_id, deadline)


def _visible_row(request: Request, change_id: str, user: dict) -> dict:
    row = _changes().get(change_id)
    if row is None or str(row.get("user_id")) != str(user["id"]):
        raise HTTPException(status_code=404)
    bound = credential_chat_session_id(request)
    if bound is not None and bound != row["chat_session_id"]:
        raise HTTPException(status_code=404)
    return row


@router.get(
    "/api/chat/admin-changes/{change_id}",
    response_model=AdminChangeView,
    dependencies=[Depends(require_chat_access)],
    responses={
        202: {"model": AdminChangeView},
        403: {"description": "The person declined the change."},
        410: {"description": "The change expired before the person decided."},
        502: {"description": "The change did not complete."},
    },
)
async def get_admin_change(
    change_id: str,
    request: Request,
    wait: int = Query(0, ge=0, le=admin_changes.WAIT_MAX_S),
    user: dict = Depends(get_current_user),
) -> Response:
    person = _person(user)
    row = await run_in_threadpool(_visible_row, request, change_id, person)
    if (
        wait
        and admin_changes.effective_state(row, _now()) in ("pending", "approved")
        and _waiters.get(change_id, 0) < MAX_WAITERS_PER_CHANGE
    ):
        _waiters[change_id] = _waiters.get(change_id, 0) + 1
        try:
            await _wait(change_id, wait)
        finally:
            remaining = _waiters.get(change_id, 1) - 1
            if remaining > 0:
                _waiters[change_id] = remaining
            else:
                _waiters.pop(change_id, None)
        row = await run_in_threadpool(_visible_row, request, change_id, person)
    return await run_in_threadpool(_answer, change_id, row, person)


def _answer(change_id: str, row: dict, person: dict) -> Response:
    state = admin_changes.effective_state(row, _now())
    headers = {admin_changes.HEADER: change_id}
    if state in ("pending", "approved"):
        return JSONResponse(admin_changes.pending_body(row), status_code=202, headers=headers)
    params = {
        "admin_change_id": change_id,
        "chat_session_id": row["chat_session_id"],
        "category": row.get("category"),
        "state": state,
    }
    _audit(str(person["id"]), "chat.admin_change.read", f"admin_change:{change_id}", params)
    if state in _STATE_REFUSALS:
        status, code, message = _STATE_REFUSALS[state]
        reason = admin_changes.public_view(row, _now()).get("state_reason")
        return JSONResponse(
            {"detail": {"code": code, "message": message, "state_reason": reason, "request_id": change_id}},
            status_code=status,
            headers=headers,
        )
    stored = _changes().get_result(change_id)
    _changes().mark_result_read(change_id, now=_now())
    if stored is None:
        return JSONResponse(
            {
                "detail": {
                    "code": "admin_change_result_gone",
                    "message": "The result of this admin change is no longer stored.",
                    "request_id": change_id,
                }
            },
            status_code=410,
            headers=headers,
        )
    content = stored if isinstance(stored, bytes) else json.dumps(stored).encode()
    if row.get("result_truncated"):
        headers["X-Agnes-Admin-Change-Truncated"] = "1"
    return Response(
        content=content,
        status_code=int(row.get("result_status") or 200),
        media_type=row.get("result_content_type") or "application/json",
        headers=headers,
    )


@router.get(
    "/api/chat/sessions/{chat_id}/admin-changes",
    response_model=AdminChangeList,
    dependencies=[Depends(require_chat_access)],
)
def list_session_admin_changes(
    chat_id: str, request: Request, user: dict = Depends(get_current_user)
) -> AdminChangeList:
    person = _person(user)
    bound = credential_chat_session_id(request)
    if bound is not None and bound != chat_id:
        raise HTTPException(status_code=404)
    session = _session_or_none(chat_id)
    if session is not None and session.user_email == person.get("email"):
        _refuse_hidden(session, user)
    now = _now()
    rows = _changes().list_for_session(chat_id, str(person["id"]))
    return AdminChangeList(changes=[AdminChangeView(**admin_changes.public_view(row, now)) for row in rows])


@router.get("/api/me/admin-changes", response_model=AdminChangeList)
def list_my_admin_changes(
    request: Request,
    before: datetime | None = None,
    limit: int = Query(50, ge=1, le=100),
    user: dict = Depends(get_current_user),
) -> AdminChangeList:
    person = _person(user)
    if credential_chat_session_id(request) is not None:
        raise _refuse(403, "admin_change_person_only", "Only the person's own session can list every change.")
    now = _now()
    rows = _changes().list_for_user(str(person["id"]), before=before, limit=limit)
    return AdminChangeList(changes=[AdminChangeView(**admin_changes.public_view(row, now)) for row in rows])


@router.get(
    "/api/chat/sessions/{chat_id}/outside-content",
    response_model=OutsideContentState,
    dependencies=[Depends(require_chat_access)],
)
def get_outside_content(chat_id: str, request: Request, user: dict = Depends(get_current_user)) -> OutsideContentState:
    person = _person(user)
    _refuse_hidden(_owned_session(request, chat_id, person), user)
    from app.chat.outside_observer import outside_content_checks_on

    if not outside_content_checks_on():
        return OutsideContentState(tainted=False, sources=[])
    sources = _sources(_outside().uncleared(chat_id))
    return OutsideContentState(tainted=bool(sources), sources=sources)


@router.post(
    "/api/chat/sessions/{chat_id}/outside-content/clear",
    response_model=OutsideContentCleared,
    dependencies=[Depends(require_chat_access)],
)
def clear_outside_content(
    chat_id: str,
    body: OutsideContentClearRequest,
    request: Request,
    user: dict = Depends(require_session_token),
) -> OutsideContentCleared:
    person = _person(user)
    _require_same_origin(request)
    _owned_session(request, chat_id, person)
    repo = _outside()
    cleared = int(repo.clear(chat_id, by_user_id=str(person["id"]), now=_now(), seen_up_to=body.seen_up_to))
    _audit(
        str(person["id"]),
        "chat.outside_content.clear",
        f"chat_session:{chat_id}",
        {"chat_session_id": chat_id, "cleared": cleared},
    )
    try:
        from app.chat import inbound

        anyio.from_thread.run(inbound.publish_control, chat_id, "outside_content")
    except Exception:
        logger.warning("outside content %s: control message failed", chat_id, exc_info=True)
    return OutsideContentCleared(cleared=cleared, tainted=repo.is_tainted(chat_id))
