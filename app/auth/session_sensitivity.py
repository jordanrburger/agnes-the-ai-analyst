from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from app.auth.super_admin import SUPER_ADMIN_REQUIRED, is_super_admin_session
from src.repositories import RequiresPostgresBackend, session_classification_repo
from src.session_sensitivity.events import (
    SessionEvent,
    chat_message_events,
    chat_messages,
    checked_prefix,
    has_store_session,
    session_events,
)
from src.session_sensitivity.projection import project_chat_messages, project_turns

SENSITIVITY_RESTRICTED = "session_restricted"
ANALYST = "analyst"
CHAT = "chat"
RATED = (ANALYST, CHAT)
HELD = ("restrict", "erase")


@dataclass(frozen=True)
class Visibility:
    kind: Literal["none", "partial", "full"]
    through_key: str | None = None
    reason: str = "ok"
    checked: frozenset[tuple[str, str]] = frozenset()
    store_backed: bool = False
    owner: bool = False
    raw: bool = True
    read_bytes: int = 0
    whole: bool = False


FULL = Visibility("full", whole=True)
OWNER = Visibility("full", owner=True, whole=True)


def actor_reaches_restricted(actor: Any, conn: Any = None) -> bool:
    return is_super_admin_session(actor, conn)


def _config() -> Any:
    from app.instance_config import get_session_sensitivity_config

    return get_session_sensitivity_config()


def sensitivity_on() -> bool:
    return _config() is not None


def _user_email(user_id: str | None) -> str:
    if not user_id:
        return ""
    from src.repositories import users_repo

    return str((users_repo().get_by_id(user_id) or {}).get("email") or "")


def real_actor(actor: Any) -> Any:
    from src.source_access.principal import is_view_as, read_actor

    if not isinstance(actor, Mapping) or not is_view_as(actor):
        return actor
    from app.auth.view_as import active_ticket

    ticket = active_ticket()
    if ticket is not None:
        return {"id": getattr(ticket, "viewer_user_id", "") or "", "email": getattr(ticket, "viewer_email", "") or ""}
    carried = read_actor(actor)
    viewer = carried.actor_user_id if carried is not None else None
    return {"id": viewer or "", "email": _user_email(viewer)}


def chat_participations(actor: Mapping[str, Any], chat_ids: Iterable[str | None]) -> set[str]:
    ids = [chat_id for chat_id in chat_ids if chat_id]
    if not ids:
        return set()
    actor = real_actor(actor)
    try:
        readers = session_classification_repo().chat_readers(
            ids, str(actor.get("id") or ""), str(actor.get("email") or "")
        )
    except RequiresPostgresBackend:
        return set()
    return set(readers)


def chat_participant(actor: Mapping[str, Any], chat_id: str) -> bool:
    return chat_id in chat_participations(actor, [chat_id])


def held_back_threads(source: str, thread_ids: Iterable[str | None]) -> dict[str, str | None]:
    ids = [t for t in thread_ids if t]
    if not ids:
        return {}
    try:
        return session_classification_repo().held_back(source, ids, fail_safe=source == ANALYST and sensitivity_on())
    except RequiresPostgresBackend:
        return {}


def effective_decision(row: Mapping[str, Any] | None) -> str:
    if row is None:
        return "pending"
    decided = row.get("override_decision") or row.get("decision") or "pending"
    if row.get("owner_restricted") and decided == "normal":
        return "restrict"
    return str(decided)


def chat_held(chat_id: str) -> bool:
    return effective_decision(_row(CHAT, chat_id)) in HELD


def sensitivity_label(row: Mapping[str, Any] | None) -> str:
    if row is not None and row.get("error_mark"):
        return "error"
    if row is None or row.get("rated_at") is None:
        return "pending"
    return effective_decision(row)


def visible_through_key(stored_checked: object, current_events: Sequence[SessionEvent]) -> str | None:
    matched = checked_prefix(current_events, stored_checked)
    return current_events[matched - 1].key if matched else None


def _held_reason(decision: str) -> str:
    return "erase" if decision == "erase" else "restricted"


def _read_held(actor: Any, source: str, thread_id: str, reason: str, via: str | None) -> Visibility:
    if not actor_reaches_restricted(actor):
        return Visibility("none", None, reason)
    if via:
        from src.audit_helpers import log_safe

        log_safe(
            user_id=actor.get("id"),
            action="session_analysis.restricted_read",
            resource=f"{source}/{thread_id}",
            params={"via": via},
        )
    return Visibility("full", None, reason, whole=True)


def _normal(
    source: str,
    thread_id: str,
    owner: str | None,
    row: Mapping[str, Any],
    verify: bool,
    known: Sequence[SessionEvent] | None = None,
) -> Visibility:
    if not verify:
        checked = row.get("checked") if isinstance(row.get("checked"), list) else []
        if not checked:
            return Visibility("none", None, "unchecked_tail")
        return Visibility("partial", str(checked[-1][0]), "unchecked_tail")
    if known is not None:
        events, raw_lines = list(known), []
    elif source == CHAT:
        events, raw_lines = chat_message_events(chat_messages(thread_id)), []
    else:
        events, raw_lines = session_events(thread_id, owner)
    read_bytes = sum(len(line.encode()) + 1 for line in raw_lines) or sum(len(event.text.encode()) for event in events)
    matched = checked_prefix(events, row.get("checked"))
    if not events or not matched:
        return Visibility("none", None, "unchecked_tail")
    full = matched == len(events)
    return Visibility(
        "full" if full else "partial",
        events[matched - 1].key,
        "ok" if full else "unchecked_tail",
        frozenset((event.key, event.sha256) for event in events[:matched]),
        source == ANALYST and has_store_session(thread_id, owner),
        read_bytes=read_bytes,
    )


def _decide(
    actor: Any,
    source: str,
    thread_id: str,
    row: Mapping[str, Any] | None,
    owner_id: str | None,
    config: Any,
    via: str | None,
    verify: bool,
    participant: bool | None = None,
    known: Sequence[SessionEvent] | None = None,
) -> Visibility:
    actor = real_actor(actor)
    owner = str((row or {}).get("user_id") or owner_id or "") or None
    decision = effective_decision(row)
    rated = row is not None and row.get("rated_at") is not None and decision != "pending"
    if source not in RATED and decision not in HELD and not (row or {}).get("error_mark"):
        return FULL
    joined = source == CHAT and (chat_participant(actor, thread_id) if participant is None else participant)
    if joined or (owner and owner == str(actor.get("id") or "")):
        if not (rated and decision in HELD and not config.owner_reads_restricted):
            return OWNER
    if row is not None and row.get("error_mark"):
        return _read_held(actor, source, thread_id, "error", via)
    if source not in RATED:
        return _read_held(actor, source, thread_id, _held_reason(decision), via)
    if not rated or row is None:
        return Visibility("none", None, "pending")
    if decision in HELD:
        return _read_held(actor, source, thread_id, _held_reason(decision), via)
    return _normal(source, thread_id, owner, row, verify, known)


def _row(source: str, thread_id: str) -> dict[str, Any] | None:
    try:
        return session_classification_repo().get(source, thread_id)
    except RequiresPostgresBackend:
        return None


def visibility(
    actor: dict, source: str, thread_id: str | None, *, owner_id: str | None = None, via: str | None = None
) -> Visibility:
    config = _config()
    if config is None:
        return FULL
    if not thread_id:
        if owner_id and str(owner_id) == str(real_actor(actor).get("id") or ""):
            return OWNER
        if source not in RATED:
            return FULL
        return Visibility("none", None, "pending")
    return _decide(actor, source, thread_id, _row(source, thread_id), owner_id, config, via, True)


def analysis_readiness(
    thread_id: str, owner_id: str | None, source: str = ANALYST
) -> Literal["ready", "wait", "never"]:
    if _config() is None:
        return "ready"
    row = _row(source, thread_id)
    decision = effective_decision(row)
    if row is not None and (row.get("error_mark") or (row.get("rated_at") is not None and decision in HELD)):
        return "never"
    if row is None or row.get("rated_at") is None or decision == "pending":
        return "wait"
    owner = str(row.get("user_id") or owner_id or "") or None
    return "ready" if _normal(source, thread_id, owner, row, True).kind == "full" else "wait"


def chat_analysis_readiness(chat_ids: Iterable[str | None]) -> dict[str, str]:
    ids = [chat_id for chat_id in dict.fromkeys(chat_ids) if chat_id]
    if _config() is None:
        return dict.fromkeys(ids, "ready")
    readiness: dict[str, str] = {chat_id: analysis_readiness(chat_id, None, CHAT) for chat_id in ids}
    waiting = [chat_id for chat_id, state in readiness.items() if state == "wait"]
    if waiting:
        try:
            unratable = session_classification_repo().unratable_chats(waiting)
        except RequiresPostgresBackend:
            unratable = set()
        readiness.update(dict.fromkeys(unratable, "never"))
    return readiness


def chats_shown_in_full(actor: dict, chat_ids: Iterable[str | None], *, via: str | None = None) -> set[str]:
    ids = [chat_id for chat_id in dict.fromkeys(chat_ids) if chat_id]
    config = _config()
    if config is None or not ids:
        return set(ids)
    joined = chat_participations(actor, ids)
    try:
        rows = session_classification_repo().rows_for_threads(CHAT, ids)
    except RequiresPostgresBackend:
        rows = {}
    return {
        chat_id
        for chat_id in ids
        if _decide(actor, CHAT, chat_id, rows.get(chat_id), None, config, via, True, chat_id in joined).kind == "full"
    }


def _seen_whole(row: Mapping[str, Any] | None, session: Any) -> bool:
    if row is None or row.get("rated_at") is None or row.get("error_mark"):
        return False
    seen = row.get("content_seen_at")
    last = getattr(session, "last_message_at", None)
    return seen is not None and (last is None or last <= seen)


def chats_hidden_from(actor: dict, sessions: Iterable[Any]) -> set[str]:
    config = _config()
    by_id = {str(session.id): session for session in sessions if getattr(session, "id", None)}
    if config is None or not by_id:
        return set()
    joined = chat_participations(actor, by_id)
    try:
        rows = session_classification_repo().rows_for_threads(CHAT, list(by_id))
    except RequiresPostgresBackend:
        rows = {}
    hidden: set[str] = set()
    for chat_id, session in by_id.items():
        row = rows.get(chat_id)
        vis = _decide(actor, CHAT, chat_id, row, None, config, None, False, chat_id in joined)
        if vis.kind == "full" or (vis.reason == "unchecked_tail" and _seen_whole(row, session)):
            continue
        hidden.add(chat_id)
    return hidden


def reads_as_participant(actor: dict, chat_id: str) -> bool:
    config = _config()
    if config is None:
        return True
    if not chat_participant(actor, chat_id):
        return False
    return _decide(actor, CHAT, chat_id, _row(CHAT, chat_id), None, config, None, False, True).owner


def listing_visibilities(
    actor: dict, source: str, owners: Mapping[str, str | None]
) -> dict[str, tuple[str, Visibility]]:
    config = _config()
    if config is None or not owners:
        return {}
    try:
        rows = session_classification_repo().rows_for_threads(source, list(owners))
    except RequiresPostgresBackend:
        rows = {}
    joined = chat_participations(actor, owners) if source == CHAT else set()
    return {
        thread_id: (
            sensitivity_label(rows.get(thread_id)),
            _decide(actor, source, thread_id, rows.get(thread_id), owner, config, None, False, thread_id in joined),
        )
        for thread_id, owner in owners.items()
    }


def cut_turns(turns: list[dict], vis: Visibility, keys_of: Callable[[dict], Sequence[tuple[str, str]]]) -> list[dict]:
    if vis.kind == "none":
        return []
    if not vis.checked:
        return list(turns)
    out: list[dict] = []
    for turn in turns:
        if any(pair not in vis.checked for pair in keys_of(turn)):
            break
        out.append(turn)
    return out


def visible_turns(
    actor: dict, turns: list[dict], *, owner_id: str | None = None, via: str | None = None, name: str = ""
) -> tuple[Visibility, list[dict]]:
    if not sensitivity_on():
        return FULL, turns
    from services.session_pipeline.lib import thread_id_of
    from src.session_purge import chat_transcript_name

    thread_id = thread_id_of(turns)
    if thread_id and name == chat_transcript_name(thread_id):
        return _chat_export_turns(actor, thread_id, turns, via)
    vis = visibility(actor, ANALYST, thread_id, owner_id=owner_id, via=via)
    if vis.kind == "none":
        return vis, []
    if vis.whole:
        return vis, turns
    return project(vis, project_turns(turns, vis.checked, store_backed=vis.store_backed, name=name))


def visible_chat(
    actor: dict, chat_id: str, messages: Sequence[Any] | None = None, *, via: str | None = None
) -> tuple[Visibility, list[Any]]:
    config = _config()
    if config is None:
        return FULL, list(messages) if messages is not None else chat_messages(chat_id)
    row = _row(CHAT, chat_id)
    loaded: list[Any] | None = None
    if chat_participant(actor, chat_id):
        vis = _decide(actor, CHAT, chat_id, row, None, config, via, True, True)
        if vis.owner:
            return vis, list(messages) if messages is not None else []
    else:
        loaded = list(messages) if messages is not None else chat_messages(chat_id)
        vis = _decide(actor, CHAT, chat_id, row, None, config, via, True, False, chat_message_events(loaded))
    if vis.kind == "none":
        return vis, []
    if loaded is None:
        loaded = list(messages) if messages is not None else chat_messages(chat_id)
    if vis.whole:
        return vis, loaded
    return project(vis, project_chat_messages(loaded, vis.checked))


def chat_message_view(actor: dict, via: str) -> Callable[[str, list[Any]], tuple[list[Any], dict[str, Any]]] | None:
    if not sensitivity_on():
        return None

    def view(chat_id: str, messages: list[Any]) -> tuple[list[Any], dict[str, Any]]:
        vis, shown = visible_chat(actor, chat_id, messages, via=via)
        if vis.kind == "none":
            return [], {"content_hidden": True}
        if vis.kind == "partial":
            return shown, {"content_hidden_after": vis.through_key}
        return shown, {}

    return view


def _chat_export_turns(actor: dict, chat_id: str, turns: list[dict], via: str | None) -> tuple[Visibility, list[dict]]:
    from app.chat.session_export import messages_to_turns

    vis, messages = visible_chat(actor, chat_id, via=via)
    if vis.whole:
        return vis, turns
    if vis.kind == "none":
        return vis, []
    return vis, messages_to_turns(chat_id, messages)


def project(vis: Visibility, projection: tuple[list[dict], str | None, bool] | None) -> tuple[Visibility, list[dict]]:
    hidden = Visibility("none", None, "unchecked_tail")
    if not vis.checked or projection is None or projection[1] is None:
        return hidden, []
    lines, last, cut = projection
    if cut:
        return replace(vis, kind="partial", through_key=last, reason="unchecked_tail", raw=False), lines
    return replace(vis, kind="full", through_key=last, raw=False), lines


__all__ = [
    "project",
    "analysis_readiness",
    "chat_analysis_readiness",
    "chat_message_view",
    "chats_hidden_from",
    "chats_shown_in_full",
    "chat_participant",
    "chat_participations",
    "SENSITIVITY_RESTRICTED",
    "SUPER_ADMIN_REQUIRED",
    "Visibility",
    "actor_reaches_restricted",
    "cut_turns",
    "effective_decision",
    "held_back_threads",
    "listing_visibilities",
    "reads_as_participant",
    "real_actor",
    "sensitivity_label",
    "sensitivity_on",
    "visibility",
    "visible_chat",
    "visible_through_key",
    "visible_turns",
]
