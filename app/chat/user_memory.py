from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from src.audit_helpers import log_safe
from src.corporate_memory.explicit_capture import organization_capture_available

logger = logging.getLogger(__name__)


def chat_user_memory_available() -> bool:
    try:
        from app.instance_config import get_agent_profiles_enabled
        from app.switches import switch_value
        from src.repositories import use_pg

        return bool(switch_value("chat_user_memory")) and bool(use_pg()) and bool(get_agent_profiles_enabled())
    except Exception:
        logger.exception("chat user memory: availability could not be resolved; treating it as unavailable")
        return False


def user_memory_page_visible(user: dict[str, Any] | None, *, resync: bool = True) -> bool:
    if not user or not chat_user_memory_available():
        return False
    try:
        from app.auth import access
        from app.resource_types import ResourceType

        if resync:
            return bool(access.has_resource_access(user, ResourceType.CHAT, "chat"))
        return bool(access.can_access(user["id"], ResourceType.CHAT.value, "chat"))
    except Exception:
        logger.warning("user memory page visibility check failed", exc_info=True)
        return False


def _merged_into(merged_id: str, survivor_id: str) -> bool:
    from src.repositories import RequiresPostgresBackend, account_merges_repo

    try:
        return account_merges_repo().merged_into(merged_id) == survivor_id
    except RequiresPostgresBackend:
        return False
    except Exception:
        logger.exception("chat user memory: the merge record could not be read; refusing")
        return False


def _subject_of(user: dict[str, Any], claims: dict[str, Any]) -> str | None:
    user_id, subject = str(user.get("id")), str(claims.get("sub"))
    if user_id == subject or _merged_into(subject, user_id):
        return user_id
    return None


def _token_claims(authorization: str) -> dict[str, Any]:
    from app.auth.jwt import verify_token
    from app.auth.pat_resolver import resolve_token_to_user
    from app.auth.session_principal import PRINCIPAL_TYPES

    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token:
        return {}
    try:
        claims = verify_token(token) or {}
        if not claims.get("chat_session_id"):
            return {}
        user, _reason = resolve_token_to_user(None, token)
    except Exception:
        logger.exception("chat user memory: token could not be verified")
        return {}
    if not isinstance(user, dict) or isinstance(user, PRINCIPAL_TYPES):
        return {}
    subject = _subject_of(user, claims)
    if subject is None:
        return {}
    return {**claims, "sub": subject}


def _may_chat(user_id: str) -> bool:
    try:
        from app.auth.access import can_access
        from app.resource_types import ResourceType

        return bool(can_access(user_id, ResourceType.CHAT.value, "chat", None))
    except Exception:
        logger.exception("chat user memory: chat grant could not be resolved; refusing")
        return False


def _session(session_id: str) -> Any:
    from src.repositories import chat_session_repo

    return chat_session_repo().get_session(session_id)


def _agent(agent_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    return agents_repo().get_by_id(agent_id, include_managed=True)


_ORGANIZATION_MESSAGE = (
    "Proposed for everyone. The user sees it under your answer and chooses: suggest it for everyone, "
    "which queues it for review, or save it for themselves. Nothing is saved or shared until they choose; "
    "tell them it will be queued for review, never that it is saved or known to everyone."
)

AUTOPILOT_ORGANIZATION_MESSAGE = (
    "Sent to the Brain; there is nothing for the user to choose or approve. It is checked within a few minutes "
    "and, when it is lasting company knowledge the user stated, added to the Brain for everyone who may see it; "
    "otherwise it is not added. A few facts wait for people instead: if it disagrees with what the Brain says now, "
    "nothing changes yet and the people behind each version are asked to pick one; one that touches an agreed "
    "metric or term, or would reach more people than an item does now, waits for a person. Tell the user this in a sentence or two, and never say it is "
    "already saved, known to everyone, or waiting for a reviewer."
)

_OUTCOME_MESSAGES = {
    "active": (
        "Saved. The note is active and applies from the user's next conversation; "
        "no approval is needed, and the user can undo or edit it on the line under your answer."
    ),
    "pending": ("Proposed. The user sees it under your answer and decides; nothing is saved until they approve it."),
}


def _write(**kwargs: Any) -> dict[str, Any]:
    from app.api.agent_memory import current_memory_config, write_memory

    return write_memory(cfg=current_memory_config(), **kwargs)


def session_agent_in_scope(session: Any, agent: dict[str, Any] | None, owner_user_id: Any) -> bool:
    from app.chat.agent_profile import memory_audience_is_public

    return bool(
        session is not None
        and not memory_audience_is_public(session)
        and not getattr(session, "profile", None)
        and agent
        and agent.get("deleted_at") is None
        and agent.get("is_default")
        and owner_user_id is not None
        and str(agent.get("owner_user_id")) == str(owner_user_id)
    )


_STORED_MODE = {"propose": "ask", "auto": "auto", "off": "off"}
_WRITE_MODE = {stored: shown for shown, stored in _STORED_MODE.items()}


def personal_mode(user_id: str) -> str:
    from src.repositories import use_pg, user_memory_settings_repo

    if not use_pg():
        return "off"
    return _WRITE_MODE[user_memory_settings_repo().get_mode(str(user_id))]


def personal_modes(user_ids: list[str]) -> dict[str, str]:
    from src.repositories import use_pg, user_memory_settings_repo

    if not use_pg():
        return dict.fromkeys(map(str, user_ids), "off")
    return {
        user_id: _WRITE_MODE[mode]
        for user_id, mode in user_memory_settings_repo().modes_for([str(u) for u in user_ids]).items()
    }


def set_personal_mode(user_id: str, write_mode: str) -> None:
    from src.repositories import user_memory_settings_repo

    user_memory_settings_repo().set_mode(str(user_id), _STORED_MODE[write_mode])


def write_mode_of(agent: dict[str, Any]) -> str:
    if agent.get("is_default"):
        return personal_mode(str(agent["owner_user_id"]))
    return agent.get("memory_write_mode") or "propose"


def memory_on_for(session: Any, agent: dict[str, Any]) -> bool:
    return not getattr(session, "memory_off", False) and write_mode_of(agent) != "off"


def _audit_refusal(code: str, claims: dict[str, Any]) -> None:
    log_safe(
        user_id=str(claims.get("sub") or ""),
        action="agent.memory.write",
        params={"agent_id": None, "session_id": str(claims.get("chat_session_id") or ""), "surface": "mcp"},
        result=f"denied:{code}",
        client_kind="agent",
    )


def _resolve_caller(authorization: str) -> tuple[dict[str, Any] | None, str | None, dict[str, Any]]:
    if not chat_user_memory_available():
        return None, "memory_unavailable", {}
    claims = _token_claims(authorization)
    if not claims:
        return _local_caller(authorization)
    session_id, subject = claims.get("chat_session_id"), claims.get("sub")
    if not session_id or not subject or claims.get("typ") not in (None, "session"):
        return None, "not_a_chat_session", claims
    session = _session(str(session_id))
    if session is None:
        return None, "not_a_chat_session", claims
    agent_id = getattr(session, "agent_id", None)
    agent = _agent(agent_id) if agent_id else None
    if not session_agent_in_scope(session, agent, subject):
        return None, "not_your_notebook", claims
    if not _may_chat(str(subject)):
        return None, "chat_not_granted", claims
    if getattr(session, "memory_off", False):
        return None, "memory_off_for_session", claims
    return {"user_id": str(subject), "session_id": str(session_id), "session": session, "agent": agent}, None, claims


def _local_caller(authorization: str) -> tuple[dict[str, Any] | None, str | None, dict[str, Any]]:
    from app.auth.jwt import verify_token
    from app.auth.pat_resolver import resolve_token_to_user
    from app.auth.session_principal import PRINCIPAL_TYPES

    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token:
        return None, "not_a_chat_session", {}
    try:
        claims = verify_token(token) or {}
        if claims.get("typ") != "pat":
            return None, "not_a_chat_session", claims
        user, _reason = resolve_token_to_user(None, token)
    except Exception:
        logger.exception("chat user memory: personal token could not be verified")
        return None, "not_a_chat_session", {}
    if not isinstance(user, dict) or isinstance(user, PRINCIPAL_TYPES) or _subject_of(user, claims) is None:
        return None, "not_a_chat_session", claims
    if (user.get("credential_surface") or "all") not in ("all", "stack"):
        return None, "not_a_chat_session", claims
    from app.auth.dependencies import is_person_token_payload
    from src.service_accounts import is_person

    if not is_person(user) or not is_person_token_payload(claims):
        return None, "not_a_chat_session", claims
    user_id = str(user["id"])
    if not _may_chat(user_id):
        return None, "chat_not_granted", claims
    caller = {
        "user_id": user_id,
        "session_id": None,
        "session": None,
        "agent": default_agent_of(user_id),
        "user": user,
        "local": True,
    }
    return caller, None, claims


_LOCAL_SAVED_MESSAGE = (
    "Saved. The note is active and applies from the user's next conversation; they take it back with "
    "`agnes memory notes remove {id}` or on their notes page."
)

_LOCAL_SUGGESTED_MESSAGE = (
    "Suggested for everyone. It is queued for a reviewer and nothing uses it until they approve it; "
    "tell the user it is queued for review, never that it is saved or known to everyone."
)


def brain_decides_alone() -> bool:
    from src.corporate_memory.autopilot import autopilot_on

    return autopilot_on()


def _organization_message(reviewed: str) -> str:
    return AUTOPILOT_ORGANIZATION_MESSAGE if brain_decides_alone() else reviewed


def _send_to_brain(user_id: str, agent: dict[str, Any], written: dict[str, Any]) -> dict[str, Any]:
    from app.api.agent_memory import MemoryWriteRefused, current_memory_config
    from src.corporate_memory.explicit_capture import SuggestRefused, suggest_memory_note
    from src.corporate_memory.notebook import notebook_reader
    from src.repositories import memory_notes_repo

    repo = memory_notes_repo()
    reader = notebook_reader(agent, user_id)
    note = repo.get(written["id"], reader=reader)
    try:
        if note is None:
            raise SuggestRefused(409, "memory_not_pending")
        signal = suggest_memory_note(note=note, user_id=user_id, content=None, cfg=current_memory_config())
    except SuggestRefused as exc:
        repo.erase(written["id"], reader=reader)
        raise MemoryWriteRefused(exc.status_code, exc.code) from exc
    log_safe(
        user_id=user_id,
        action="agent.memory.suggest",
        resource=f"agent:{agent['id']}",
        params={"memory_id": written["id"], "surface": "chat", "signal_id": signal["id"], "autopilot": True},
        result="success",
    )
    return {**written, "status": "suggested", "signal_id": signal["id"]}


def _refused(exc: Any) -> dict[str, Any]:
    refused: dict[str, Any] = {"ok": False, "code": exc.code}
    if exc.hint:
        refused["hint"] = exc.hint
    return refused


def _remember_from_local(
    caller: dict[str, Any],
    *,
    content: str,
    origin: str,
    reason: str,
    replaces: str,
    scope: str,
    client: str,
    client_session_id: str,
) -> dict[str, Any]:
    from app.api.agent_memory import MemoryWriteRefused
    from app.api.me_memory import write_personal_note

    try:
        written = write_personal_note(
            user=caller["user"],
            content=content,
            scope=(scope or "").strip() or "personal",
            origin=(origin or "").strip() or "stated",
            reason=(reason or "").strip() or None,
            replaces=(replaces or "").strip() or None,
            client=(client or "").strip() or None,
            client_session_id=(client_session_id or "").strip() or None,
            surface="mcp",
        )
    except MemoryWriteRefused as exc:
        return _refused(exc)
    message = (
        _organization_message(_LOCAL_SUGGESTED_MESSAGE)
        if written["status"] == "suggested"
        else _LOCAL_SAVED_MESSAGE.format(id=written["id"])
    )
    return {"ok": True, **written, "can_suggest": organization_capture_available(), "message": message}


def caller_may_remember(authorization: str) -> bool:
    try:
        caller, _code, _claims = _resolve_caller(authorization)
        if caller is None:
            return False
        if caller["agent"] is None or organization_capture_available():
            return True
        return memory_on_for(caller["session"], caller["agent"])
    except Exception:
        logger.exception("chat user memory: could not decide whether to list the tool; hiding it")
        return False


def caller_may_search_conversations(authorization: str) -> bool:
    try:
        from app.chat.types import Surface
        from src.source_access.session_origin import effective_origin

        caller, _code, _claims = _resolve_caller(authorization)
        if caller is None or personal_mode(caller["user_id"]) == "off":
            return False
        session = caller["session"]
        return session is None or (
            getattr(session, "surface", None) == Surface.WEB and effective_origin(session) == "session"
        )
    except Exception:
        logger.exception("chat user memory: could not decide whether to list the conversation search; hiding it")
        return False


def remember_from_chat(
    authorization: str,
    *,
    content: str,
    origin: str = "stated",
    reason: str = "",
    replaces: str = "",
    scope: str = "personal",
    client: str = "",
    client_session_id: str = "",
) -> dict[str, Any]:
    from app.api.agent_memory import MemoryWriteRefused

    caller, code, claims = _resolve_caller(authorization)
    if caller is None:
        _audit_refusal(str(code), claims)
        return {"ok": False, "code": code}
    if caller.get("local"):
        return _remember_from_local(
            caller,
            content=content,
            origin=origin,
            reason=reason,
            replaces=replaces,
            scope=scope,
            client=client,
            client_session_id=client_session_id,
        )
    agent = caller["agent"]
    try:
        written = _write(
            user_id=caller["user_id"],
            agent=agent,
            session=caller["session"],
            session_id=caller["session_id"],
            content=content,
            origin=(origin or "").strip() or "stated",
            reason=(reason or "").strip() or None,
            replaces=(replaces or "").strip() or None,
            scope=(scope or "").strip() or None,
            confirm_line=True,
        )
        organization = written.get("scope") == "organization"
        if organization and brain_decides_alone():
            written = _send_to_brain(caller["user_id"], agent, written)
    except MemoryWriteRefused as exc:
        return _refused(exc)
    if organization:
        message = _organization_message(_ORGANIZATION_MESSAGE)
    else:
        message = _OUTCOME_MESSAGES[written["status"]]
    return {
        "ok": True,
        **written,
        "scope": written.get("scope") or "personal",
        "can_suggest": organization_capture_available(),
        "agent_id": agent["id"],
        "message": message,
    }


def default_agent_of(user_id: str) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    for agent in agents_repo().list_for_user(user_id):
        if agent.get("is_default"):
            return agent
    return None


def _notes_a_new_conversation_would_load(user_id: str) -> list[dict[str, Any]]:
    from app.chat.session_memory import within_share
    from src.corporate_memory.allocation import PERSONAL
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo
    from src.sharepoint_access.manifest import readable_agent_memories, reader_scopes

    notes = readable_agent_memories(
        reader_scopes([user_id]), memory_notes_repo().list_active(reader=MemoryReader.notebook_of_user(user_id))
    )
    return within_share(notes, PERSONAL)


AUTO_NOTED_LIMIT = 10


def _chatted_since(user_email: str, since: datetime) -> list[datetime]:
    from src.repositories import chat_session_repo

    repo = chat_session_repo()
    active = repo.recently_active_session_ids(user_email, since)
    sessions = [session_id for session_id, _agent in active]
    return list(repo.last_message_at_for(sessions).values())


def _auto_noted(loaded: list[dict[str, Any]], user_email: str | None) -> list[dict[str, Any]]:
    from app.services.memory_capture_notify import REMEMBERED_WINDOW_DAYS, recently_applied

    since = datetime.now(UTC) - timedelta(days=REMEMBERED_WINDOW_DAYS)
    notes = [note for note in loaded if recently_applied(note, since)]
    if not notes:
        return []
    chats = _chatted_since(user_email, min(note["auto_applied_at"] for note in notes)) if user_email else []
    unseen = [note for note in notes if not any(moment > note["auto_applied_at"] for moment in chats)]
    unseen.sort(key=lambda note: note["auto_applied_at"], reverse=True)
    return [{"id": note["id"], "content": note["content"]} for note in unseen[:AUTO_NOTED_LIMIT]]


def composer_state(user_id: str, user_email: str | None = None, *, viewing_as: bool = False) -> dict[str, Any]:
    off: dict[str, Any] = {"on": False, "notes": 0, "agent_id": None, "auto_noted": []}
    if viewing_as or not chat_user_memory_available():
        return off
    try:
        agent = default_agent_of(user_id)
        if agent is None:
            return {**off, "on": True}
        if personal_mode(user_id) == "off":
            return off
        loaded = _notes_a_new_conversation_would_load(user_id)
        return {
            "on": True,
            "notes": len(loaded),
            "agent_id": agent["id"],
            "auto_noted": _auto_noted(loaded, user_email),
        }
    except Exception:
        logger.exception("chat user memory: composer state could not be resolved")
        return off
