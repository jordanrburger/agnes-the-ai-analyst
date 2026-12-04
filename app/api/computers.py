from __future__ import annotations

import asyncio
import ipaddress
import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.auth.access import require_admin
from app.auth.dependencies import get_current_user, require_session_or_user_pat
from app.auth.elevation import admin_reach
from app.auth.human_witnessed import deny_non_human
from app.chat.audit import write_audit
from src.computers import hand, service
from src.computers.config import (
    browser_enabled,
    enabled,
    settings,
)
from src.computers.errors import ComputerError
from src.computers.runner_client import ComputersRunnerUnavailable
from src.repositories import agents_repo, computers_repo, users_repo

logger = logging.getLogger(__name__)

router = APIRouter(tags=["computers"])

_caller = require_session_or_user_pat()
_reader = require_session_or_user_pat(allow_stack_surface=True, stack_surface_login_token_only=True)

ACTIVE_STATUSES = ("starting", "running")
DEFAULT_FILES_PATH = "/home/agent"


def require_computers_enabled(user: Any = Depends(get_current_user)) -> None:
    if not enabled():
        raise HTTPException(status_code=404, detail="computers_disabled")


class ComputerAgentRef(BaseModel):
    id: str
    name: str


class HandRequestOut(BaseModel):
    reason: str
    session_id: str | None = None
    requested_at: str | None = None
    on_its_screen: bool = Field(
        default=False, description="The owner holds the screen of the agent that asked, so Hand back answers it."
    )


class HoldStateOut(BaseModel):
    held: bool
    held_at: str | None = None
    hand_request: HandRequestOut | None = None
    held_profile: str | None = Field(
        default=None,
        description="With the hold taken for an agent's hand request: the "
        "browser profile of that agent (`agent-<id>` or `default`), whose browser tools wait; null otherwise.",
    )


class HandRequestBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class TeachStateOut(BaseModel):
    recording_id: str | None = Field(default=None, description="The open recording of this computer, if any.")
    started_at: str | None = None
    unsaved_recording_id: str | None = Field(
        default=None, description="The latest recording that was stopped but not saved as a draft skill."
    )


class SnapshotOut(BaseModel):
    name: str
    created_at: str


class HandBackBody(BaseModel):
    note: str = Field(default="", max_length=500)
    reopen: bool = Field(
        default=False,
        description="The agent's browser closed while it waited: ask the agent to open the page again and ask once more, instead of carrying on.",
    )
    requested_at: str | None = Field(
        default=None,
        description="With `reopen`: the `requested_at` of the hand request being answered; a request replaced meanwhile answers `409 hand_request_replaced`.",
    )


class TakeControlBody(BaseModel):
    display: str | None = Field(
        default=None,
        max_length=32,
        description="The screen to take, by its `display`: an agent's screen from `screens`, or any other value "
        "(the owner's own screen is `:99`) for the owner's own screen. It wins over a pending hand request. Without "
        "it the hold goes to the screen of the agent that asked for a hand, else to the owner's own screen.",
    )


class ComputerOut(BaseModel):
    id: str
    name: str
    kind: str
    status: str
    is_default: bool
    cpus: int | None = None
    memory_mb: int | None = None
    disk_gb: int | None = None
    last_used_at: str | None = None
    created_at: str
    view_path: str
    ready: bool | None = None
    agents: list[ComputerAgentRef] = Field(default_factory=list)
    allowed_sites: list[str] = Field(
        default_factory=list,
        description="The sites the computer's browser may open, as origins; empty means any site.",
    )
    browser: bool = Field(
        default=False, description="The computer's agents have a browser (the `computer_browser` switch is on)."
    )
    browser_ready: bool | None = Field(
        default=None,
        description="The computer's image has the browser pieces the agents use (the Playwright MCP, the screens "
        "service, the vault extension). False means the image is out of date: Agnes builds a new one on the host, "
        "and the computer takes it after a restart. Null when unknown; present only on the single-computer read of a "
        "running computer with the `computer_browser` switch on.",
    )
    sleeps_after_minutes: int | None = Field(
        default=None,
        description="Minutes without use after which the computer goes to sleep; null when it never sleeps.",
    )
    logins: bool = Field(
        default=False, description="Saved logins are on for this computer (the `computer_browser` switch is on)."
    )
    snapshots: bool = Field(default=False, description="Snapshots are on for this computer (always true).")
    held: bool = Field(
        default=False, description="The owner has taken control of the screen; the agent's browser waits."
    )
    held_at: str | None = None
    hand_request: HandRequestOut | None = Field(
        default=None, description="An agent on this computer asked its owner to take over, and why."
    )
    teach: TeachStateOut | None = Field(
        default=None, description="Teach a task is on for this computer (the `computer_browser` switch) and its state."
    )
    held_screen: ScreenOut | None = Field(
        default=None,
        description="While the owner holds an agent's screen (the one they took, or the one of the agent that asked "
        "for a hand), that screen, which is the one the owner works on; null when the hold is on the owner's own "
        "screen. Present only "
        "with the `computer_browser` switch on and only on the single-computer read and the take-control answer.",
    )
    screens: list[ScreenOut] | None = Field(
        default=None,
        description="The agents' screens open on a running computer, besides the owner's own screen at `view_path`; "
        "present only with the `computer_browser` switch on and only on the single-computer read; null when they "
        "could not be read this time.",
    )


class ScreenOut(BaseModel):
    agent_id: str | None = Field(default=None, description="The agent whose browser the screen shows, if any.")
    agent_name: str | None = None
    session_id: str | None = Field(default=None, description="The conversation that opened the screen.")
    display: str = Field(description="The display inside the computer, such as `:100`.")
    view_path: str = Field(description="The page that shows this screen, served by the app.")


class AdminComputerOut(ComputerOut):
    owner_user_id: str
    owner_email: str | None = None


class ComputerCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["auto", "vm", "container"] | None = None


MAX_ALLOWED_SITES = 50


class ComputerSitesBody(BaseModel):
    sites: list[str] = Field(default_factory=list, max_length=MAX_ALLOWED_SITES)


def _origin(value: str) -> str:
    from urllib.parse import urlsplit

    text = value.strip().rstrip("/")
    if "://" not in text:
        text = f"https://{text}"
    try:
        parts = urlsplit(text)
        port_number = parts.port
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid_site") from None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path or parts.query or parts.fragment:
        raise HTTPException(status_code=422, detail="invalid_site")
    if parts.username or parts.password or any(c.isspace() for c in text):
        raise HTTPException(status_code=422, detail="invalid_site")
    host = parts.hostname.lower()
    if ":" in host:
        try:
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        except ValueError:
            raise HTTPException(status_code=422, detail="invalid_site") from None
    port = f":{port_number}" if port_number else ""
    return f"{parts.scheme}://{host}{port}"


def require_computer_browser_enabled(user: Any = Depends(get_current_user)) -> None:
    if not browser_enabled():
        raise HTTPException(status_code=404, detail="computer_browser_disabled")


def require_computer_browser_on() -> None:
    if not browser_enabled():
        raise HTTPException(status_code=404, detail="computer_browser_disabled")


class ComputerAgentsBody(BaseModel):
    agent_ids: list[str] = Field(default_factory=list, max_length=200)


class ServiceOut(BaseModel):
    name: str
    image: str
    status: str
    ports: str


class FileEntryOut(BaseModel):
    name: str
    size: int
    mtime: float
    type: str


class Capacity(BaseModel):
    running: int
    max: int


class AdminComputers(BaseModel):
    computers: list[AdminComputerOut]
    capacity: Capacity


@contextmanager
def _mapped() -> Iterator[None]:
    try:
        yield
    except ComputerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except ComputersRunnerUnavailable as exc:
        raise HTTPException(status_code=503, detail="computers_runner_unavailable") from exc


def _view_path(computer_id: str) -> str:
    return f"/computers/{computer_id}/view/agnes-screen.html?path=computers/{computer_id}/view/websockify"


def _agents(computer_id: str) -> list[ComputerAgentRef]:
    refs = []
    for link in computers_repo().assignments_for(computer_id):
        agent = agents_repo().get_by_id(link["agent_id"])
        if agent is not None and agent.get("deleted_at") is None:
            refs.append(ComputerAgentRef(id=agent["id"], name=agent["name"]))
    return refs


def _out(row: dict, ready: bool | None = False) -> ComputerOut:
    return ComputerOut(
        id=row["id"],
        name=row["name"],
        kind=row["kind"],
        status=row["status"],
        is_default=bool(row["is_default"]),
        cpus=row.get("cpus"),
        memory_mb=row.get("memory_mb"),
        disk_gb=row.get("disk_gb"),
        last_used_at=row.get("last_used_at"),
        created_at=row["created_at"],
        view_path=_view_path(row["id"]),
        ready=ready,
        agents=_agents(row["id"]),
        allowed_sites=list(row.get("allowed_origins") or []) if browser_enabled() else [],
        **({"browser": True, "logins": True, **hand.state(row)} if browser_enabled() else {}),
        snapshots=True,
        teach=_teach_state(row) if browser_enabled() else None,
        sleeps_after_minutes=_sleeps_after(),
    )


def _sleeps_after() -> int | None:
    minutes = settings().idle_stop_minutes
    return minutes if minutes > 0 else None


def with_browser_ready(out: ComputerOut, row: dict) -> ComputerOut:
    from src.computers import screens

    if out.ready:
        out.browser_ready = screens.image_has_browser(row)
    return out


def _with_screens(out: ComputerOut, row: dict) -> ComputerOut:
    with_browser_ready(out, row)
    if not browser_enabled():
        return out
    from src.computers import screens

    if row.get("status") == "running":
        known = screens.known_screens(row)
        out.screens = None if known is None else [ScreenOut(**item) for item in known]
    else:
        out.screens = []
    return _with_held_screen(out, row)


def _with_held_screen(out: ComputerOut, row: dict) -> ComputerOut:
    if not browser_enabled() or not row.get("held_by_user_id"):
        return out
    item = hand.held_screen(row)
    out.held_screen = ScreenOut(**item) if item else None
    return out


def _teach_state(row: dict) -> TeachStateOut:
    from src.computers import teach

    return TeachStateOut(**teach.state(row))


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="computer_not_found")


def owned_computer(computer_id: str, user: dict) -> dict:
    row = computers_repo().get(computer_id)
    if row is None or row["owner_user_id"] != user["id"]:
        raise _not_found()
    return row


def _audit_admin_read(user: dict, what: str, computer: dict | None = None) -> None:
    details: dict[str, Any] = {"scope": what}
    if computer is not None:
        details.update(computer_id=computer["id"], owner_user_id=computer["owner_user_id"])
    write_audit(user_email=user["email"], action="computer.admin_read", details=details, user_id=user["id"])


@router.get("/api/v1/computers", response_model=list[ComputerOut], dependencies=[Depends(require_computers_enabled)])
def list_computers(user: dict = Depends(_reader)) -> list[ComputerOut]:
    if user.get("credential_surface") in (None, "all"):
        try:
            with _mapped():
                service.ensure_default(user["id"])
        except HTTPException as exc:
            if exc.status_code < 500:
                raise
            logger.warning("ensure_default for %s failed: %s", user["id"], exc.detail)
    return [_out(row) for row in computers_repo().list_for_owner(user["id"])]


@router.post(
    "/api/v1/computers",
    response_model=ComputerOut,
    status_code=201,
    dependencies=[Depends(require_computers_enabled)],
)
def create_computer(body: ComputerCreate, request: Request, user: dict = Depends(_caller)) -> ComputerOut:
    deny_non_human(user, request, what="Creating a computer")
    with _mapped():
        row = service.create(user["id"], body.name.strip(), body.kind)
    return _out(row)


@router.get(
    "/api/v1/computers/{computer_id}",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled)],
)
def get_computer(computer_id: str, user: dict = Depends(_reader)) -> ComputerOut:
    row = computers_repo().get(computer_id)
    if row is None:
        raise _not_found()
    if row["owner_user_id"] != user["id"]:
        if not admin_reach(user):
            raise _not_found()
        _audit_admin_read(user, "computer", row)
        return _out(row)
    try:
        with _mapped():
            answer = service.status(row)
    except HTTPException as exc:
        if exc.status_code < 500:
            raise
        return _out(row, ready=None)
    return _with_screens(_out(answer, ready=bool(answer.get("ready"))), answer)


@router.post(
    "/api/v1/computers/{computer_id}/start",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled)],
)
def start_computer(computer_id: str, user: dict = Depends(_caller)) -> ComputerOut:
    row = owned_computer(computer_id, user)
    with _mapped():
        return _out(service.start(row))


@router.post(
    "/api/v1/computers/{computer_id}/hibernate",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled)],
)
async def hibernate_computer(computer_id: str, user: dict = Depends(_caller)) -> ComputerOut:
    row = await asyncio.to_thread(owned_computer, computer_id, user)
    await release_idle_conversations(row["id"])
    with _mapped():
        return await asyncio.to_thread(_out, await asyncio.to_thread(service.hibernate, row))


@router.get(
    "/api/v1/computers/{computer_id}/snapshots",
    response_model=list[SnapshotOut],
    dependencies=[Depends(require_computers_enabled)],
)
def list_computer_snapshots(computer_id: str, user: dict = Depends(_reader)) -> list[SnapshotOut]:
    """The snapshots of a computer you own, newest first, each with its `name` and `created_at`."""
    row = owned_computer(computer_id, user)
    with _mapped():
        return [SnapshotOut(**item) for item in service.list_snapshots(row)]


@router.post(
    "/api/v1/computers/{computer_id}/snapshots",
    response_model=SnapshotOut,
    status_code=201,
    dependencies=[Depends(require_computers_enabled)],
)
def take_computer_snapshot(computer_id: str, request: Request, user: dict = Depends(_caller)) -> SnapshotOut:
    """Take a snapshot of a computer, named `snap-YYYYMMDD-HHMMSS` in UTC. The newest five are kept and older ones are deleted. Only the computer's owner, signed in as a person; `409 computer_absent` when the computer has no machine yet. Audited as `computer.snapshot`."""
    deny_non_human(user, request, what="Taking a snapshot of a computer")
    row = owned_computer(computer_id, user)
    with _mapped():
        return SnapshotOut(**service.take_snapshot(row))


@router.post(
    "/api/v1/computers/{computer_id}/snapshots/{name}/restore",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled)],
)
async def restore_computer_snapshot(
    computer_id: str, name: str, request: Request, user: dict = Depends(_caller)
) -> ComputerOut:
    """Put a computer back as a snapshot had it: the computer is stopped if it is running, restored, and left asleep (hibernated); start it to use it. Only the computer's owner, signed in as a person; `409 computer_busy` while a conversation has a turn in flight (idle conversations are ended first), `404 snapshot_not_found` (checked before any conversation is ended), `502 restore_incomplete` when the runner fails part way (the computer is left asleep; restore again). Audited as `computer.snapshot_restore`."""
    deny_non_human(user, request, what="Restoring a computer snapshot")
    row = await asyncio.to_thread(owned_computer, computer_id, user)
    with _mapped():
        await asyncio.to_thread(service.check_restore, row, name)
    await release_idle_conversations(row["id"])
    with _mapped():
        return await asyncio.to_thread(_out, await asyncio.to_thread(service.restore_snapshot, row, name))


@router.post(
    "/api/v1/computers/{computer_id}/reset",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled)],
)
async def reset_computer(computer_id: str, request: Request, user: dict = Depends(_caller)) -> ComputerOut:
    deny_non_human(user, request, what="Resetting a computer")
    row = await asyncio.to_thread(owned_computer, computer_id, user)
    with _mapped():
        await asyncio.to_thread(service.check_reset, row)
    await release_idle_conversations(row["id"])
    with _mapped():
        return await asyncio.to_thread(_out, await asyncio.to_thread(service.reset, row))


@router.delete(
    "/api/v1/computers/{computer_id}",
    status_code=204,
    dependencies=[Depends(require_computers_enabled)],
)
async def remove_computer(computer_id: str, request: Request, user: dict = Depends(_caller)) -> Response:
    deny_non_human(user, request, what="Removing a computer")
    row = await asyncio.to_thread(owned_computer, computer_id, user)
    await release_idle_conversations(row["id"])
    with _mapped():
        await asyncio.to_thread(service.remove, row)
    return Response(status_code=204)


async def release_idle_conversations(computer_id: str) -> None:
    from app.chat.manager import get_current_chat_manager

    manager = get_current_chat_manager()
    if manager is not None:
        await manager.release_idle_on_computer(computer_id)


@router.put(
    "/api/v1/computers/{computer_id}/agents",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled)],
)
def set_computer_agents(
    computer_id: str, body: ComputerAgentsBody, request: Request, user: dict = Depends(_caller)
) -> ComputerOut:
    deny_non_human(user, request, what="Assigning agents to a computer")
    row = owned_computer(computer_id, user)
    wanted = list(dict.fromkeys(body.agent_ids))
    for agent_id in wanted:
        agent = agents_repo().get_by_id(agent_id)
        if agent is None or agent["owner_user_id"] != user["id"]:
            raise HTTPException(status_code=422, detail="agent_not_owned")
    current = [link["agent_id"] for link in computers_repo().assignments_for(computer_id)]
    with _mapped():
        for agent_id in current:
            if agent_id not in wanted:
                service.unassign(agent_id, user["id"])
        for agent_id in wanted:
            service.assign(agent_id, computer_id, user["id"])
    return _out(row)


@router.post(
    "/api/v1/computers/{computer_id}/take-control",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled), Depends(require_computer_browser_enabled)],
)
def take_control(
    computer_id: str, request: Request, body: TakeControlBody | None = None, user: dict = Depends(_caller)
) -> ComputerOut:
    """Take control of a computer's screen: the agent's browser tools wait (each call is refused with a message to wait) until the owner hands back, so the owner can sign in or finish a step by hand. `display` names the screen to take (the one the owner is looking at): an agent's screen, or the owner's own for any display no live agent screen has; without it the hold goes to the screen of the agent that asked for a hand, else to the owner's own screen. Taking control twice is the same as once. `409 computer_not_running` while the computer is asleep, starting or failed. Only the owner, signed in as a person. Audited as `computer.hold`."""
    deny_non_human(user, request, what="Taking control of a computer")
    row = owned_computer(computer_id, user)
    if row["status"] != "running" and not row.get("held_by_user_id"):
        raise HTTPException(status_code=409, detail="computer_not_running")
    updated = hand.hold(row, user, body.display if body is not None else None)
    return _with_held_screen(_out(updated), updated)


@router.post(
    "/api/v1/computers/{computer_id}/hand-back",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled), Depends(require_computer_browser_enabled)],
)
async def hand_back(
    computer_id: str, request: Request, body: HandBackBody | None = None, user: dict = Depends(_caller)
) -> ComputerOut:
    """Hand a computer back to its agents: the hold is cleared, and so are the open hand request and its *Needs you* item unless the owner held another agent's screen than the one that asked. The conversation the owner helped gets a message from the owner that the computer is back (with the optional `note`), so the agent carries on: the one that asked for the hand, or the one whose screen the owner took. With `reopen`, used when the agent's browser closed while it waited, the message asks the agent to open the page again and ask once more. The message is an automatic one the conversation does not show. Only the owner, signed in as a person. Audited as `computer.hand_back`."""
    deny_non_human(user, request, what="Handing a computer back")
    row = await asyncio.to_thread(owned_computer, computer_id, user)
    if body is not None and body.reopen:
        return await _reopen(request, row, body.requested_at, user)
    updated, session_id = await asyncio.to_thread(hand.hand_back, row, user)
    if session_id and await asyncio.to_thread(_session_of, session_id, user):
        await _resume(request, session_id, hand.resume_text(body.note if body is not None else ""), user)
    return await asyncio.to_thread(_out, updated)


async def _reopen(request: Request, row: dict, requested_at: str | None, user: dict) -> ComputerOut:
    with _mapped():
        session_id = await asyncio.to_thread(hand.reopen_target, row, requested_at)
    if not await asyncio.to_thread(_session_of, session_id, user):
        raise HTTPException(status_code=409, detail="hand_request_without_conversation")
    if not await _deliver(request, session_id, hand.reopen_text(), user):
        raise HTTPException(status_code=409, detail="reopen_not_delivered")
    updated = await asyncio.to_thread(hand.close_reopened, row, user, requested_at)
    return await asyncio.to_thread(_out, updated)


def _automatic_msg_id() -> str:
    return f"card:computer-hand:{uuid.uuid4().hex}"


def _session_of(session_id: str, user: dict) -> bool:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    email = str(user.get("email") or "").lower()
    return session is not None and bool(email) and str(getattr(session, "user_email", "") or "").lower() == email


async def _resume(request: Request, session_id: str, text: str, user: dict) -> None:
    await _deliver(request, session_id, text, user)


async def _deliver(request: Request, session_id: str, text: str, user: dict) -> bool:
    from app.chat.manager import get_current_chat_manager, produce_inbound_user_message

    try:
        manager = get_current_chat_manager()
        if manager is not None:
            await manager.send_user_message(
                session_id, text, sender_email=user["email"], client_msg_id=_automatic_msg_id()
            )
            return True
        repo = getattr(request.app.state, "chat_repo", None)
        config = getattr(request.app.state, "chat_config", None)
        if repo is None or config is None:
            logger.warning("hand back: no chat runtime on this process to resume %s", session_id)
            return False
        await produce_inbound_user_message(
            repo, config, session_id, text, sender_email=user["email"], client_msg_id=_automatic_msg_id()
        )
    except Exception:
        logger.info("hand back: conversation %s could not be resumed", session_id, exc_info=True)
        return False
    return True


def _agent_side(request: Request, user: Any) -> tuple[dict, str | None]:
    from app.auth.dependencies import credential_chat_session_id
    from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal

    if isinstance(user, AgentPrincipal):
        if not user.caller_user_id or not user.caller_email:
            raise HTTPException(status_code=403, detail="hand_request_requires_resolved_caller")
        return {"id": user.caller_user_id, "email": user.caller_email}, user.session_id
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail="hand_request_requires_single_driver")
    return user, credential_chat_session_id(request)


@router.post(
    "/api/v1/computers/{computer_id}/hand-request",
    response_model=HoldStateOut,
    dependencies=[Depends(require_computers_enabled), Depends(require_computer_browser_enabled)],
)
def request_hand(
    computer_id: str, body: HandRequestBody, request: Request, caller: Any = Depends(get_current_user)
) -> HoldStateOut:
    """Ask the computer's owner to take over: the agent says why (`reason`, up to 500 characters), the owner gets the *Needs you* item `computer_hand_request` and a phone notification, and the computer shows the request until the owner hands back. Raised by an agent from its own conversation, which is taken from the caller's credential only (an agent's own credential, or a chat session); the agent then ends its turn and is resumed by the Hand back. Without a conversation the request is still shown, with no phone notification and nothing to resume. Only for a computer of the person the run answers to. Audited as `computer.hand_request`."""
    user, session_id = _agent_side(request, caller)
    row = owned_computer(computer_id, user)
    return HoldStateOut(**hand.state(hand.request_person(row, user, body.reason, session_id)))


@router.get(
    "/api/v1/computers/{computer_id}/hold",
    response_model=HoldStateOut,
    dependencies=[Depends(require_computers_enabled), Depends(require_computer_browser_enabled)],
)
def hold_state(computer_id: str, request: Request, caller: Any = Depends(get_current_user)) -> HoldStateOut:
    """Whether the owner holds the computer's screen and whether an agent asked for the hand. Read by the agent's browser before each browser tool, and by the owner. Only the owner."""
    user, _ = _agent_side(request, caller)
    row = owned_computer(computer_id, user)
    return HoldStateOut(**hand.state(row), held_profile=hand.held_profile(row))


@router.put(
    "/api/v1/computers/{computer_id}/sites",
    response_model=ComputerOut,
    dependencies=[Depends(require_computers_enabled), Depends(require_computer_browser_enabled)],
)
def set_computer_sites(
    computer_id: str, body: ComputerSitesBody, request: Request, user: dict = Depends(_caller)
) -> ComputerOut:
    """Set the sites a computer's browser may open: each a site such as `example.com` or an origin such as `https://app.example.com:8443`, stored as its origin (scheme, host and port, no path). An empty list allows any site. Takes effect for conversations that start afterwards. Only the computer's owner, signed in as a person; `422 invalid_site` for a value that is not a site, `404 computer_browser_disabled` while the `computer_browser` switch is off. Audited as `computer.sites_update`."""
    deny_non_human(user, request, what="Changing a computer's allowed sites")
    row = owned_computer(computer_id, user)
    sites = list(dict.fromkeys(_origin(site) for site in body.sites if site.strip()))
    updated = computers_repo().update(row["id"], allowed_origins=sites)
    return _out(updated)


@router.get(
    "/api/v1/computers/{computer_id}/files",
    response_model=list[FileEntryOut],
    dependencies=[Depends(require_computers_enabled)],
)
def list_computer_files(
    computer_id: str, path: str = Query(DEFAULT_FILES_PATH, max_length=1024), user: dict = Depends(_reader)
) -> list[FileEntryOut]:
    row = owned_computer(computer_id, user)
    try:
        with _mapped():
            entries = service.list_files(row, path)
    except ValueError:
        raise HTTPException(status_code=400, detail="not_a_directory") from None
    return [FileEntryOut(**entry) for entry in entries]


@router.get(
    "/api/v1/computers/{computer_id}/services",
    response_model=list[ServiceOut],
    dependencies=[Depends(require_computers_enabled)],
)
def list_computer_services(computer_id: str, user: dict = Depends(_reader)) -> list[ServiceOut]:
    row = owned_computer(computer_id, user)
    with _mapped():
        return [ServiceOut(**item) for item in service.list_services(row)]


@router.post(
    "/api/v1/computers/{computer_id}/services/{container}/stop",
    status_code=204,
    dependencies=[Depends(require_computers_enabled)],
)
def stop_computer_service(computer_id: str, container: str, user: dict = Depends(_caller)) -> Response:
    row = owned_computer(computer_id, user)
    with _mapped():
        service.stop_service(row, container)
    write_audit(
        user_email=user["email"],
        action="computer.service_stop",
        details={"computer_id": row["id"], "name": row["name"], "container": container},
        user_id=user["id"],
    )
    return Response(status_code=204)


@router.get(
    "/api/admin/computers",
    response_model=AdminComputers,
    dependencies=[Depends(require_admin), Depends(require_computers_enabled)],
)
def admin_list_computers() -> AdminComputers:
    rows = computers_repo().list_all()
    emails: dict[str, str | None] = {}
    out = []
    for row in rows:
        owner = row["owner_user_id"]
        if owner not in emails:
            found = users_repo().get_by_id(owner)
            emails[owner] = found["email"] if found else None
        out.append(AdminComputerOut(**_out(row).model_dump(), owner_user_id=owner, owner_email=emails[owner]))
    running = sum(1 for row in rows if row["status"] in ACTIVE_STATUSES)
    return AdminComputers(computers=out, capacity=Capacity(running=running, max=settings().max_running))
