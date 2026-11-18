from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from app.auth.super_admin import SUPER_ADMIN_REQUIRED, is_super_admin_session
from src.repositories import RequiresPostgresBackend, session_classification_repo
from src.session_sensitivity.events import (
    SessionEvent,
    checked_prefix,
    has_store_session,
    served_events,
    session_events,
)

SENSITIVITY_RESTRICTED = "session_restricted"
ANALYST = "analyst"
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


FULL = Visibility("full")
OWNER = Visibility("full", owner=True)
UNRATED_PLACEHOLDER = "[not shown: this part is never checked for sensitive content]"
_LINE_KEYS = (
    "type",
    "uuid",
    "parentUuid",
    "sessionId",
    "timestamp",
    "isSidechain",
    "cwd",
    "gitBranch",
    "version",
    "requestId",
    "promptId",
    "agent",
    "client",
)
_MESSAGE_KEYS = ("id", "role", "model", "usage", "stop_reason")


def actor_reaches_restricted(actor: Any, conn: Any = None) -> bool:
    return is_super_admin_session(actor, conn)


def _config() -> Any:
    from app.instance_config import get_session_sensitivity_config

    return get_session_sensitivity_config()


def sensitivity_on() -> bool:
    return _config() is not None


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
    return Visibility("full", None, reason)


def _known_fully_checked(row: Mapping[str, Any], changed: Any) -> bool:
    seen = row.get("content_seen_at")
    return (
        seen is not None
        and changed is not None
        and changed <= seen
        and row.get("status") == "ok"
        and bool(row.get("checked"))
    )


def _normal(thread_id: str, owner: str | None, row: Mapping[str, Any], verify: bool, changed: Any = None) -> Visibility:
    if not verify:
        checked = row.get("checked") if isinstance(row.get("checked"), list) else []
        if not checked:
            return Visibility("none", None, "unchecked_tail")
        if _known_fully_checked(row, changed):
            return FULL
        return Visibility("partial", str(checked[-1][0]), "unchecked_tail")
    events, _ = session_events(thread_id, owner)
    matched = checked_prefix(events, row.get("checked"))
    if not events or not matched:
        return Visibility("none", None, "unchecked_tail")
    full = matched == len(events)
    return Visibility(
        "full" if full else "partial",
        events[matched - 1].key,
        "ok" if full else "unchecked_tail",
        frozenset((event.key, event.sha256) for event in events[:matched]),
        has_store_session(thread_id, owner),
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
    changed: Any = None,
) -> Visibility:
    owner = str((row or {}).get("user_id") or owner_id or "") or None
    decision = effective_decision(row)
    rated = row is not None and row.get("rated_at") is not None and decision != "pending"
    if source != ANALYST and decision not in HELD and not (row or {}).get("error_mark"):
        return FULL
    if owner and owner == str(actor.get("id") or ""):
        if not (rated and decision in HELD and not config.owner_reads_restricted):
            return OWNER
    if row is not None and row.get("error_mark"):
        return _read_held(actor, source, thread_id, "error", via)
    if source != ANALYST:
        return _read_held(actor, source, thread_id, _held_reason(decision), via)
    if not rated or row is None:
        return Visibility("none", None, "pending")
    if decision in HELD:
        return _read_held(actor, source, thread_id, _held_reason(decision), via)
    return _normal(thread_id, owner, row, verify, changed)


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
        if owner_id and str(owner_id) == str(actor.get("id") or ""):
            return OWNER
        if source != ANALYST:
            return FULL
        return Visibility("none", None, "pending")
    return _decide(actor, source, thread_id, _row(source, thread_id), owner_id, config, via, True)


def analysis_readiness(thread_id: str, owner_id: str | None) -> Literal["ready", "wait", "never"]:
    if _config() is None:
        return "ready"
    row = _row(ANALYST, thread_id)
    decision = effective_decision(row)
    if row is not None and (row.get("error_mark") or (row.get("rated_at") is not None and decision in HELD)):
        return "never"
    if row is None or row.get("rated_at") is None or decision == "pending":
        return "wait"
    owner = str(row.get("user_id") or owner_id or "") or None
    return "ready" if _normal(thread_id, owner, row, True).kind == "full" else "wait"


def listing_visibilities(
    actor: dict, source: str, owners: Mapping[str, str | None]
) -> dict[str, tuple[str, Visibility]]:
    config = _config()
    if config is None or not owners:
        return {}
    try:
        repo = session_classification_repo()
        rows = repo.rows_for_threads(source, list(owners))
        changed = repo.content_changed_at(list(owners)) if source == ANALYST else {}
    except RequiresPostgresBackend:
        rows, changed = {}, {}
    return {
        thread_id: (
            sensitivity_label(rows.get(thread_id)),
            _decide(actor, source, thread_id, rows.get(thread_id), owner, config, None, False, changed.get(thread_id)),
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


def _placeholder() -> dict:
    return {"type": "text", "text": UNRATED_PLACEHOLDER}


def _rated_block(block: Any) -> Any:
    if isinstance(block, str):
        return block
    if not isinstance(block, dict):
        return _placeholder()
    kind = block.get("type")
    if kind == "text" and isinstance(block.get("text"), str):
        return {"type": "text", "text": block["text"]}
    if kind == "thinking" and isinstance(block.get("thinking"), str):
        return {"type": "thinking", "thinking": block["thinking"]}
    if kind == "tool_use":
        return {key: block[key] for key in ("type", "id", "name", "input") if key in block}
    if kind == "tool_result":
        out = {key: block[key] for key in ("type", "tool_use_id", "is_error") if key in block}
        content = block.get("content")
        if isinstance(content, list):
            out["content"] = [
                {"type": "text", "text": item["text"]}
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
                else _placeholder()
                for item in content
            ]
        elif content is None or isinstance(content, str):
            out["content"] = content
        else:
            out["content"] = UNRATED_PLACEHOLDER
        return out
    return _placeholder()


def rated_only(turns: Sequence[Any]) -> list[dict]:
    out: list[dict] = []
    for turn in turns:
        if not isinstance(turn, dict) or turn.get("type") not in ("user", "assistant"):
            continue
        line = {key: turn[key] for key in _LINE_KEYS if key in turn}
        message = turn.get("message")
        if isinstance(message, dict):
            kept = {key: message[key] for key in _MESSAGE_KEYS if key in message}
            content = message.get("content")
            if isinstance(content, list):
                kept["content"] = [_rated_block(block) for block in content]
            elif isinstance(content, str):
                kept["content"] = content
            line["message"] = kept
        elif isinstance(turn.get("content"), str):
            line["content"] = turn["content"]
        out.append(line)
    return out


def shown_to(vis: Visibility, turns: list[dict]) -> tuple[Visibility, list[dict]]:
    if vis.owner or vis.kind == "none" or not sensitivity_on():
        return vis, turns
    return replace(vis, raw=False), rated_only(turns)


def visible_turns(
    actor: dict, turns: list[dict], *, owner_id: str | None = None, via: str | None = None, name: str = ""
) -> tuple[Visibility, list[dict]]:
    if not sensitivity_on():
        return FULL, turns
    from services.session_pipeline.lib import thread_id_of

    vis = visibility(actor, ANALYST, thread_id_of(turns), owner_id=owner_id, via=via)
    if vis.kind == "none":
        return vis, []
    if not vis.checked:
        return shown_to(vis, turns)
    served = served_events(turns, store_backed=vis.store_backed, name=name)
    hidden = Visibility("none", None, "unchecked_tail")
    if not served:
        return hidden, []
    by_turn: dict[int, list[tuple[str, str]]] = {}
    for index, event in served:
        by_turn.setdefault(index, []).append((event.key, event.sha256))
    ids = {id(turn): index for index, turn in enumerate(turns)}
    shown = cut_turns(turns, vis, lambda turn: by_turn.get(ids[id(turn)], []))
    shown_events = [event for index, event in served if index < len(shown)]
    if not shown_events:
        return hidden, []
    kind = "full" if len(shown) == len(turns) else "partial"
    reason = "ok" if kind == "full" else "unchecked_tail"
    return shown_to(Visibility(kind, shown_events[-1].key, reason, vis.checked, vis.store_backed), shown)


__all__ = [
    "rated_only",
    "shown_to",
    "analysis_readiness",
    "SENSITIVITY_RESTRICTED",
    "SUPER_ADMIN_REQUIRED",
    "Visibility",
    "actor_reaches_restricted",
    "cut_turns",
    "effective_decision",
    "held_back_threads",
    "listing_visibilities",
    "sensitivity_label",
    "sensitivity_on",
    "visibility",
    "visible_through_key",
    "visible_turns",
]
