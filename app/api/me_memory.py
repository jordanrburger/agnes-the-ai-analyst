from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, field_validator

from app.api.agent_memory import MEMORY_SCOPES, MemoryWriteRefused, current_memory_config, write_memory
from app.api.agents_admin import (
    MemoryListResponse,
    MemoryRow,
    _in_budget_ids,
    _record_personal_decline,
    _serialize_memory,
)
from app.auth.dependencies import is_chat_session_credential, require_person_credential, require_session_or_user_pat
from app.chat import user_memory
from src.audit_helpers import log_safe
from src.corporate_memory import explicit_capture
from src.corporate_memory.scope import MemoryReader
from src.repositories import agents_repo, client_sessions_repo, memory_notes_repo, memory_signals_repo
from src.sharepoint_access.manifest import readable_agent_memories
from src.sharepoint_access.scope import read_scope_for_request

router = APIRouter(prefix="/api/me/memory", tags=["me-memory"])

_session_or_user_pat = require_session_or_user_pat(allow_stack_surface=True)


def current_user(request: Request, user: dict = Depends(_session_or_user_pat)) -> dict:
    payload = getattr(request.state, "token_payload", None) or {}
    from_sandbox_or_connector = (
        getattr(request.state, "chat_session_id", None)
        or is_chat_session_credential(request)
        or payload.get("scope") == "mcp-oauth"
    )
    if from_sandbox_or_connector:
        raise HTTPException(
            status_code=403,
            detail={
                "code": "sandbox_credential_not_allowed",
                "message": "Memory Notes are written by the person, with their own token or an interactive "
                "session, never from a chat sandbox or a connector token.",
            },
        )
    from src.source_access.principal import is_view_as

    person = require_person_credential(request, user)
    if is_view_as(person):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "view_as_not_allowed",
                "message": "A person's Memory Notes are theirs alone; they are not shown while viewing as them.",
            },
        )
    return person


CLIENTS = ("claude_code", "codex")
_CLIENT_SESSION_ID = re.compile(r"[A-Za-z0-9_\-]{1,150}")

_HINTS = {
    "memory_unavailable": "Personal memory is not turned on on this instance",
    "chat_not_granted": "You have no chat access, so there is no notebook to write to",
    "invalid_client": "client must be claude_code or codex",
    "invalid_client_session_id": "client_session_id is not a session id",
    "client_session_not_yours": "That session belongs to someone else",
    "organization_scope_unavailable": "Suggesting a fact for everyone is not turned on on this instance",
    "memory_suggested": "The note was suggested for everyone and is no longer in your notebook",
    "memory_not_found": "Note not found",
}


class NoteCreateRequest(BaseModel):
    content: str
    scope: Literal["personal", "organization"] = "personal"
    origin: Literal["stated", "observed"] = "stated"
    reason: str | None = None
    replaces: str | None = None
    client: Literal["claude_code", "codex"] | None = None
    client_session_id: str | None = None

    @field_validator("content")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("content must be non-empty")
        return v


class NoteWritten(BaseModel):
    id: str
    status: str
    scope: str
    agent_id: str
    replaces: str | None = None
    flags: list[dict[str, Any]] = []
    client: str | None = None
    client_session_id: str | None = None
    signal_id: str | None = None
    checked_by: Literal["agnes", "reviewer"] | None = None


def _err(exc: MemoryWriteRefused) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code, detail={"code": exc.code, "message": exc.hint or _HINTS.get(exc.code, exc.code)}
    )


def personal_notebook(user: dict[str, Any], *, create: bool = True) -> dict[str, Any] | None:
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    if not user_memory.chat_user_memory_available():
        raise MemoryWriteRefused(404, "memory_unavailable", _HINTS["memory_unavailable"])
    user_id = str(user["id"])
    if not can_access(user_id, ResourceType.CHAT.value, "chat", None):
        raise MemoryWriteRefused(403, "chat_not_granted", _HINTS["chat_not_granted"])
    if create:
        return agents_repo().get_or_create_default(user_id)
    return next((a for a in agents_repo().list_for_user(user_id) if a.get("is_default")), None)


def _client_session(user_id: str, client: str | None, client_session_id: str | None) -> tuple[str | None, str | None]:
    if not client and not client_session_id:
        return None, None
    if client not in CLIENTS:
        raise MemoryWriteRefused(400, "invalid_client", _HINTS["invalid_client"])
    if not client_session_id or not _CLIENT_SESSION_ID.fullmatch(client_session_id):
        raise MemoryWriteRefused(400, "invalid_client_session_id", _HINTS["invalid_client_session_id"])
    row = client_sessions_repo().find(client, client_session_id)
    owner = str(row.get("owner_user_id") or "") if row else ""
    if owner and owner != user_id:
        raise MemoryWriteRefused(403, "client_session_not_yours", _HINTS["client_session_not_yours"])
    return client, client_session_id


def _audit_step(user_id: str, agent_id: str, action: str, memory_id: str, surface: str, **params: Any) -> None:
    log_safe(
        user_id=user_id,
        action=action,
        resource=f"agent:{agent_id}",
        params={"memory_id": memory_id, "surface": surface, **params},
        result="success",
    )


def write_personal_note(
    *,
    user: dict[str, Any],
    content: str,
    scope: str = "personal",
    origin: str = "stated",
    reason: str | None = None,
    replaces: str | None = None,
    client: str | None = None,
    client_session_id: str | None = None,
    surface: str = "cli",
) -> dict[str, Any]:
    agent = personal_notebook(user)
    assert agent is not None
    user_id = str(user["id"])
    client, client_session_id = _client_session(user_id, client, client_session_id)
    if scope not in MEMORY_SCOPES:
        raise MemoryWriteRefused(400, "invalid_scope", "scope must be personal or organization")
    organization = scope == "organization"
    cfg = current_memory_config()
    if organization:
        if not explicit_capture.organization_capture_available():
            raise MemoryWriteRefused(501, "organization_scope_unavailable", _HINTS["organization_scope_unavailable"])
        since = datetime.now(UTC) - timedelta(hours=1)
        recent = memory_signals_repo().count_direct_since(
            origin="explicit_capture", user_id=user_id, since=since, reader=MemoryReader.organisation()
        )
        if recent >= cfg.agent_memory_writes_per_hour:
            raise MemoryWriteRefused(429, "memory_rate_limited")
    written = write_memory(
        user_id=user_id,
        agent=agent,
        session=None,
        session_id=None,
        content=content,
        cfg=cfg,
        origin=origin,
        reason=reason,
        replaces=replaces,
        scope="organization" if organization else None,
        confirm_line=True,
        client=client,
        client_session_id=client_session_id,
        surface=surface,
    )
    repo = memory_notes_repo()
    reader = MemoryReader.notebook_of_user(user_id)
    result: dict[str, Any] = {
        **written,
        "agent_id": agent["id"],
        "client": client,
        "client_session_id": client_session_id,
    }
    if organization:
        note = repo.get(written["id"], reader=reader)
        try:
            signal = explicit_capture.suggest_memory_note(note=note, user_id=user_id, content=None, cfg=cfg)
        except explicit_capture.SuggestRefused as exc:
            repo.erase(written["id"], reader=reader)
            raise MemoryWriteRefused(exc.status_code, exc.code, _HINTS.get(exc.code)) from exc
        _audit_step(user_id, agent["id"], "agent.memory.suggest", written["id"], surface, signal_id=signal["id"])
        checked_by = "agnes" if user_memory.brain_decides_alone() else "reviewer"
        return {**result, "status": "suggested", "signal_id": signal["id"], "checked_by": checked_by}
    if written["status"] == "pending":
        repo.approve(written["id"], reader=reader)
        _audit_step(user_id, agent["id"], "agent.memory.approve", written["id"], surface)
        result["status"] = "active"
    return result


@router.get("/notes", response_model=MemoryListResponse)
def list_notes(status: str | None = None, user: dict = Depends(current_user)) -> dict[str, Any]:
    """Your own Memory Notes, newest first: the notebook your conversations use. `status` keeps one of `pending`, `active`, `archived` or `suggested`."""
    try:
        agent = personal_notebook(user, create=False)
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc
    if agent is None:
        return {"data": [], "has_more": False, "next_cursor": None}
    reader = MemoryReader.notebook_of_user(str(user["id"]))
    rows = readable_agent_memories(
        [read_scope_for_request(user)], memory_notes_repo().list(reader=reader, status=status)
    )
    in_budget = _in_budget_ids(agent, reader)
    return {
        "data": [MemoryRow(**_serialize_memory(r, in_budget)) for r in rows],
        "has_more": False,
        "next_cursor": None,
    }


@router.post("/notes", status_code=201, response_model=NoteWritten)
def create_note(body: NoteCreateRequest, user: dict = Depends(current_user)) -> dict[str, Any]:
    """Save a Memory Note you confirmed outside a chat, for instance in a Claude Code or Codex session. `personal` is active at once; `organization` is suggested for everyone and is checked before anyone gets it: automatically within minutes under Brain autopilot (`checked_by` `agnes`), otherwise by a reviewer (`checked_by` `reviewer`). `client` and `client_session_id` record the session it came from."""
    try:
        return write_personal_note(
            user=user,
            content=body.content,
            scope=body.scope,
            origin=body.origin,
            reason=body.reason,
            replaces=body.replaces,
            client=body.client,
            client_session_id=body.client_session_id,
            surface="cli",
        )
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc


@router.delete("/notes/{memory_id}", status_code=204)
def remove_note(memory_id: str, user: dict = Depends(current_user)) -> None:
    """Take one of your notes out of use. It moves to Removed on your notes page, where Restore brings it back."""
    try:
        agent = personal_notebook(user, create=False)
    except MemoryWriteRefused as exc:
        raise _err(exc) from exc
    repo = memory_notes_repo()
    reader = MemoryReader.notebook_of_user(str(user["id"]))
    row = repo.get(memory_id, reader=reader)
    if agent is None or row is None or row["agent_id"] != agent["id"]:
        raise _err(MemoryWriteRefused(404, "memory_not_found"))
    if row["status"] == "suggested":
        raise _err(MemoryWriteRefused(409, "memory_suggested"))
    if row["status"] == "archived":
        return
    repo.archive(memory_id, reader=reader)
    _record_personal_decline(agent["id"], row)
    _audit_step(str(user["id"]), agent["id"], "agent.memory.archive", memory_id, "cli")
