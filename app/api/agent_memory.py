"""The "remember" tool — `POST /api/v1/sessions/{id}/memories` (agent-api
V1c Task 4). The in-sandbox-agent-facing write half of the memory notebook;
`app.chat.session_memory` is the read half.

**C2 — bind the write to the CALLING session, never the path `{id}`.** The
in-sandbox agent reaches this route through the secret broker
(`app/api/broker.py`), which resolves the sandbox's ticket to the owner's
real identity and mints a fresh JWT carrying `scope=chat` +
`chat_session_id=<the session the ticket was minted for>` (`_mint_identity_
jwt`). `app.auth.dependencies._stash_chat_session_id_from_token` parks that
claim on `request.state.chat_session_id` for every request authenticated
under such a token — the same claim `app/api/query.py` reads for its
per-session BigQuery budget.

That claim is the ONLY trustworthy signal for "which session (and thus
which agent) is actually calling". The path `{id}` is attacker-controlled
content: the broker replays whatever `{method, path, body}` the sandboxed
agent describes (`app/api/broker.py::_replay`), so a prompt-injected agent
A (owner's `memory_write_mode='auto'`) could simply describe a POST to
`/api/v1/sessions/{sessionB_id}/memories` where session B belongs to a
DIFFERENT agent of the SAME owner (agent B, `memory_write_mode='off'`).
`require_session_principal` alone would happily authorize that — the owner
check passes, since both sessions belong to the same user — which is
exactly how agent A could poison agent B's notebook or bypass B's `off`
policy. So: whenever `request.state.chat_session_id` is present, it MUST
equal the path `{id}` or the request is `403 session_mismatch`, full stop,
before anything about the path session's agent is trusted. When no such
claim is present (an interactive owner session token, or an agent PAT —
neither goes through the broker), the path `{id}` — already ownership-
verified by `require_session_principal` — is exactly the calling session,
so no extra check is needed.

Because the mismatch check runs first, by the time the write mode / guards
below execute, `principal.agent` (resolved from the path `{id}` by
`require_session_principal`) IS the calling agent — no separate "look up
the claim's session" round-trip is needed.

Agent-less sessions (spec 2026-09-15): `require_session_principal` now
resolves a SOLO session with `agent_id IS NULL` to
`principal.agent is None`. Such a conversation has no notebook, so this
route answers `409 no_agent` — after the C2 mismatch check above, never
before it, and before any `principal.agent[...]` dereference.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, field_validator

from app.api.agent_sessions import SessionRuntimePrincipal, require_session_principal
from app.auth.access import require_agent_profiles_enabled
from app.chat.artifact_chat import is_artifact_bound
from app.chat.config import ChatConfig
from app.chat.turn_context import read_turn, started_no_later_than
from src.audit_helpers import log_safe
from src.corporate_memory.explicit_capture import organization_capture_available, prepare_statement
from src.corporate_memory.notebook import notebook_reader, notebook_scope
from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.scope_moves import ORGANISATION_CAPTURE, ScopeMoveRefused, refuse_leaving
from src.memory_note_flags import CONTACT_DETAILS, note_flags
from src.repositories import RequiresPostgresBackend, memory_notes_repo, memory_signals_repo, use_pg

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["agent-memory"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

#: Fallback defaults when `request.app.state.chat_config` is unavailable
#: (mirrors the `cfg is not None else _DEFAULT_...` pattern in
#: `app/api/query.py`) — kept in sync with `ChatConfig`'s own field
#: defaults rather than duplicating literals.
_DEFAULTS = ChatConfig()


class RememberBody(BaseModel):
    content: str
    scope: str | None = None

    @field_validator("content")
    @classmethod
    def _non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("content must be non-empty")
        return v


def may_replace(target: dict[str, Any], agent: dict[str, Any], user_id: str) -> bool:
    if str(user_id) == str(agent.get("owner_user_id")):
        return True
    writer = target.get("written_by_user_id")
    return writer is not None and str(writer) == str(user_id)


def _err(status_code: int, code: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code})


def _chat_config(request: Request) -> ChatConfig:
    return getattr(request.app.state, "chat_config", None) or _DEFAULTS


def _audit(
    *,
    action: str,
    result: str,
    user_id: str,
    agent_id: str | None,
    session_id: str,
    extra: dict[str, Any] | None = None,
) -> None:
    """Best-effort audit log for a memory-write call — success or deny.

    Goes through `src.audit_helpers.log_safe`, the one place the
    "a failed audit write never fails the request it describes" policy
    lives. The C2 `session_mismatch` deny in particular is a
    prompt-injection signal worth a durable record — a broker-replayed
    request whose claimed calling session doesn't match the path it
    targeted.

    `agent_id` is nullable: a denial on a SOLO agent-less session
    (`principal.agent is None`, spec 2026-09-15) still gets an audit row,
    with the field recorded as null rather than the row being dropped.

    Wrapped in try/except even though `log_safe` itself already swallows
    a broken `audit_repo()` write: this guards the same policy end-to-end
    against a caller (or test) that replaces `log_safe` itself with
    something that raises, so a broken audit path can never turn a
    legitimate deny (e.g. `409 no_agent`) into a `500`.
    """
    params: dict[str, Any] = {"agent_id": agent_id, "session_id": session_id}
    if extra:
        params.update(extra)
    try:
        log_safe(user_id=user_id, action=action, params=params, result=result, client_kind="agent")
    except Exception:
        logger.exception("agent memory audit log failed (action=%s, result=%s)", action, result)


MEMORY_ORIGINS = frozenset({"stated", "observed"})
MEMORY_SCOPES = ("personal", "organization")
MAX_MEMORY_REASON_CHARS = 200
ORGANIZATION_SCOPE = "organization"
QUEUED_FOR_REVIEW = "queued_for_review"
ORGANIZATION_CORRECTION_HINT = (
    "A fact for everyone never replaces a note. To correct an organization Memory Item, suggest the corrected "
    "fact for everyone again without replaces, in the user's own words; it is weighed against the item."
)


def enqueue_direct_improvement() -> bool:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement as enqueue

    return enqueue()


def current_memory_config() -> ChatConfig:
    from app.chat.config import load_chat_config
    from app.secrets import _state_dir

    return load_chat_config(_state_dir() / "instance.yaml")


def validate_note_content(content: str, cfg: ChatConfig) -> str | None:
    if not (content or "").strip():
        return "empty_content"
    if len(content) > cfg.agent_memory_max_chars:
        return "memory_too_large"
    return None


class MemoryWriteRefused(Exception):
    def __init__(self, status_code: int, code: str, hint: str | None = None) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.hint = hint


def _capture_unconfirmed(
    *,
    user_id: str,
    agent: dict[str, Any],
    session_id: str,
    content: str,
    cfg: ChatConfig,
    refuse: Any,
) -> dict[str, Any]:
    signals = memory_signals_repo()
    since = datetime.now(UTC) - timedelta(hours=1)
    recent = signals.count_direct_since(origin="explicit_capture", user_id=user_id, since=since, reader=MemoryReader.organisation())
    if recent >= cfg.agent_memory_writes_per_hour:
        raise refuse(429, "memory_rate_limited")
    prepared = prepare_statement(content)
    captured_at = datetime.now(UTC)
    turn = read_turn(session_id)
    attribute_turn = turn is not None and turn.is_open() is True and started_no_later_than(turn, captured_at)
    signal = signals.record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id=session_id,
        user_id=user_id,
        subject=prepared.subject,
        statement=prepared.statement,
        pii_findings=prepared.pii_findings,
        confirmed_by_user=False,
        turn_id=turn.turn_id if attribute_turn else None,
        capture_id=str(uuid4()),
    )
    enqueue_direct_improvement()
    _audit(
        action="agent.memory.write",
        result=f"success:{QUEUED_FOR_REVIEW}",
        user_id=user_id,
        agent_id=agent["id"],
        session_id=session_id,
        extra={
            "scope": ORGANIZATION_SCOPE,
            "signal_id": signal["id"],
            "content_length": len(content),
            "directive_flags": len(prepared.directive_findings),
            "pii_findings": len(prepared.pii_findings),
        },
    )
    return {
        "id": signal["id"],
        "status": QUEUED_FOR_REVIEW,
        "replaces": None,
        "flags": note_flags(content),
        "scope": ORGANIZATION_SCOPE,
    }


def record_note_dependencies(memory_id: str, session_id: str | None) -> None:
    from src.sharepoint_access.dependencies import SubjectKind, record, session_files

    if not session_id:
        record(SubjectKind.AGENT_MEMORY, memory_id, [])
        return
    files = session_files([session_id])
    if not files.unknown:
        record(SubjectKind.AGENT_MEMORY, memory_id, files.files)


def _refuse_leaving(
    user_id: str,
    source_kind: str | None,
    private_source: bool,
    target: str,
    refuse: Callable[..., MemoryWriteRefused],
) -> None:
    origin = {
        "scope": f"user:{user_id}",
        "source_kind": source_kind,
        "private_source_at": datetime.now(UTC) if private_source else None,
    }
    try:
        refuse_leaving(origin, target)
    except ScopeMoveRefused as exc:
        raise refuse(exc.status, exc.code) from exc


def write_memory(
    *,
    user_id: str,
    agent: dict[str, Any] | None,
    session: Any,
    session_id: str | None,
    content: str,
    cfg: ChatConfig,
    origin: str | None = None,
    reason: str | None = None,
    replaces: str | None = None,
    scope: str | None = None,
    confirm_line: bool = False,
    client: str | None = None,
    client_session_id: str | None = None,
    surface: str | None = None,
    always_pending: bool = False,
    captured_signal_id: str | None = None,
    apply_check: Callable[[], bool] | None = None,
    source_kind: str | None = None,
    source_ref: dict[str, Any] | None = None,
    private_source: bool = False,
) -> dict[str, Any]:
    audit_session_id = session_id or ""
    provenance: dict[str, Any] = {"client": client, "client_session_id": client_session_id} if client else {}
    if surface:
        provenance["surface"] = surface

    def refuse(
        status_code: int, code: str, *, hint: str | None = None, extra: dict[str, Any] | None = None
    ) -> MemoryWriteRefused:
        _audit(
            action="agent.memory.write",
            result=f"denied:{code}",
            user_id=user_id,
            agent_id=agent["id"] if agent is not None else None,
            session_id=audit_session_id,
            extra={"content_length": len(content or ""), **provenance, **(extra or {})},
        )
        return MemoryWriteRefused(status_code, code, hint)

    if agent is None:
        raise refuse(409, "no_agent", hint="this conversation runs without an agent profile; memories need one")
    from src.source_access.outside_text import (
        REFUSAL_CODE,
        REFUSAL_MESSAGE,
        session_id_is_outside_text,
        session_is_outside_text,
    )

    if session_is_outside_text(session) or (session is None and session_id_is_outside_text(session_id)):
        raise refuse(403, REFUSAL_CODE, hint=REFUSAL_MESSAGE)
    if is_artifact_bound(session):
        _audit(
            action="agent.memory.write",
            result="denied:companion_session",
            user_id=user_id,
            agent_id=agent["id"],
            session_id=audit_session_id,
        )
        raise MemoryWriteRefused(403, "companion_memory_writes_disabled")
    from app.chat.user_memory import write_mode_of

    mode = write_mode_of(agent)

    content_refusal = validate_note_content(content, cfg)
    if content_refusal == "empty_content":
        raise refuse(400, content_refusal)
    if content_refusal == "memory_too_large":
        raise refuse(413, content_refusal)
    if origin is not None and origin not in MEMORY_ORIGINS:
        raise refuse(400, "invalid_origin")
    if scope is not None and scope not in MEMORY_SCOPES:
        raise refuse(400, "invalid_scope")
    if mode == "off" and scope != ORGANIZATION_SCOPE:
        raise refuse(403, "memory_writes_disabled")
    if scope == ORGANIZATION_SCOPE and getattr(session, "knowledge_repository_touched_at", None) is not None:
        raise refuse(
            403,
            "repository_derived_note",
            hint="this conversation read the person's Personal Knowledge Repository; nothing from it is suggested "
            "for everyone",
        )
    if scope == ORGANIZATION_SCOPE:
        _refuse_leaving(user_id, source_kind, private_source, ORGANISATION_CAPTURE, refuse)
        if not organization_capture_available():
            raise refuse(
                501,
                "organization_scope_unavailable",
                hint="suggesting a fact for everyone is not turned on on this instance",
            )
        if origin not in (None, "stated"):
            raise refuse(400, "invalid_organization_note")
        if (replaces or "").strip():
            raise refuse(400, "invalid_organization_note", hint=ORGANIZATION_CORRECTION_HINT)
        if not confirm_line:
            return _capture_unconfirmed(
                user_id=user_id, agent=agent, session_id=audit_session_id, content=content, cfg=cfg, refuse=refuse
            )
    note_reason = (reason or "").strip() or None
    if note_reason is not None and len(note_reason) > MAX_MEMORY_REASON_CHARS:
        raise refuse(400, "reason_too_long")
    if origin == "observed" and note_reason is None:
        raise refuse(400, "reason_required")

    replaced = (replaces or "").strip() or None
    if not use_pg():
        raise RequiresPostgresBackend("memory notes")
    repo = memory_notes_repo()
    reader = notebook_reader(agent, user_id)
    if not reader.admits(notebook_scope(agent, user_id)):
        raise refuse(403, "not_your_notebook")
    if replaced is not None:
        target = repo.get(replaced, reader=reader)
        if (
            target is None
            or target["agent_id"] != agent["id"]
            or target["status"] != "active"
            or not may_replace(target, agent, user_id)
        ):
            raise refuse(404, "replaced_memory_not_found")
        source_kind = source_kind or target.get("source_kind")
        source_ref = source_ref or target.get("source_ref")
        private_source = private_source or target.get("private_source_at") is not None
    _refuse_leaving(user_id, source_kind, private_source, notebook_scope(agent, user_id), refuse)

    since = datetime.now(UTC) - timedelta(hours=1)
    if repo.count_recent(reader=reader, since=since) >= cfg.agent_memory_writes_per_hour:
        raise refuse(429, "memory_rate_limited")
    if repo.count_pending(reader=reader) >= cfg.agent_memory_max_pending:
        raise refuse(429, "memory_pending_full")

    status = "pending" if always_pending or scope == ORGANIZATION_SCOPE or mode != "auto" else "active"
    if status == "active" and apply_check is not None and not apply_check():
        status = "pending"
    memory_id = str(uuid4())
    write_started_at = datetime.now(UTC)
    turn = read_turn(session_id) if session_id else None
    attribute_turn = turn is not None and turn.is_open() is True and started_no_later_than(turn, write_started_at)
    repo.create(
        id=memory_id,
        scope=notebook_scope(agent, user_id),
        content=content,
        status=status,
        created_by=user_id,
        reader=reader,
        source_session_id=session_id or None,
        source_turn_id=turn.turn_id if attribute_turn else None,
        source_message_id=turn.message_id if attribute_turn else None,
        origin=origin,
        reason=note_reason,
        replaces_id=replaced,
        observed_at=write_started_at,
        client=client,
        client_session_id=client_session_id,
        captured_signal_id=captured_signal_id,
        auto_applied_at=write_started_at if captured_signal_id and status == "active" else None,
        source_kind=source_kind,
        source_ref=source_ref,
        private_source=private_source,
    )
    record_note_dependencies(memory_id, session_id)
    flags = note_flags(content)
    _audit(
        action="agent.memory.write",
        result=f"success:{status}",
        user_id=user_id,
        agent_id=agent["id"],
        session_id=audit_session_id,
        extra={
            "memory_id": memory_id,
            "status": status,
            "scope": scope or "personal",
            "content_length": len(content),
            "turn_id": turn.turn_id if attribute_turn else None,
            "directive_flags": sum(1 for flag in flags if flag["kind"] != CONTACT_DETAILS),
            **provenance,
        },
    )
    return {
        "id": memory_id,
        "status": status,
        "replaces": replaced,
        "flags": flags,
        "scope": scope or "personal",
        **provenance,
    }


@router.post("/sessions/{session_id}/memories", status_code=201)
async def remember(
    session_id: str,
    body: RememberBody,
    request: Request,
    principal: SessionRuntimePrincipal = Depends(require_session_principal),
) -> dict[str, Any]:
    """Write a note into the calling session's memory notebook.

    Returns `{"id", "status"}`. With the default personal scope `status` is
    `pending` or `active`, following the notebook's write mode. With
    `scope: organization` the fact is recorded as an unconfirmed signal for
    review (automatically within minutes under Brain autopilot, otherwise by
    a reviewer) and `status` is `queued_for_review`; it answers `501
    organization_scope_unavailable` while corporate memory or session analysis
    is off, or the instance runs on the DuckDB backend.
    """
    calling_session_id = getattr(request.state, "chat_session_id", None)
    if calling_session_id is not None and calling_session_id != session_id:
        _audit(
            action="agent.memory.write",
            result="denied:session_mismatch",
            user_id=principal.user["id"],
            agent_id=principal.agent["id"] if principal.agent is not None else None,
            session_id=session_id,
            extra={"calling_session_id": calling_session_id},
        )
        raise _err(403, "session_mismatch")

    try:
        written = write_memory(
            user_id=principal.user["id"],
            agent=principal.agent,
            session=principal.session,
            session_id=session_id,
            content=body.content,
            cfg=_chat_config(request),
            scope=body.scope,
        )
    except MemoryWriteRefused as exc:
        detail: dict[str, Any] = {"code": exc.code}
        if exc.hint:
            detail["hint"] = exc.hint
        raise HTTPException(status_code=exc.status_code, detail=detail) from exc
    return {"id": written["id"], "status": written["status"]}
