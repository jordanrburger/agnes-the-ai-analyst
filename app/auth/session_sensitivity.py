from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from app.auth.super_admin import SUPER_ADMIN_REQUIRED, is_super_admin_session
from src.repositories import RequiresPostgresBackend, session_classification_repo
from src.session_sensitivity.events import (
    SessionEvent,
    checked_prefix,
    file_turn_keys,
    has_store_session,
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
    visible: frozenset[str] = frozenset()
    known: frozenset[str] = frozenset()
    store_backed: bool = False


FULL = Visibility("full")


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


def _normal(thread_id: str, owner: str | None, row: Mapping[str, Any], verify: bool) -> Visibility:
    if not verify:
        checked = row.get("checked") if isinstance(row.get("checked"), list) else []
        if not checked:
            return Visibility("none", None, "unchecked_tail")
        return Visibility("partial", str(checked[-1][0]), "unchecked_tail")
    events, _ = session_events(thread_id, owner)
    matched = checked_prefix(events, row.get("checked"))
    if not events or not matched:
        return Visibility("none", None, "unchecked_tail")
    if matched == len(events):
        return FULL
    return Visibility(
        "partial",
        events[matched - 1].key,
        "unchecked_tail",
        frozenset(event.key for event in events[:matched]),
        frozenset(event.key for event in events),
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
) -> Visibility:
    owner = str((row or {}).get("user_id") or owner_id or "") or None
    decision = effective_decision(row)
    rated = row is not None and row.get("rated_at") is not None and decision != "pending"
    if source != ANALYST and decision not in HELD and not (row or {}).get("error_mark"):
        return FULL
    if owner and owner == str(actor.get("id") or ""):
        if not (rated and decision in HELD and not config.owner_reads_restricted):
            return FULL
    if row is not None and row.get("error_mark"):
        return _read_held(actor, source, thread_id, "error", via)
    if source != ANALYST:
        return _read_held(actor, source, thread_id, _held_reason(decision), via)
    if not rated or row is None:
        return Visibility("none", None, "pending")
    if decision in HELD:
        return _read_held(actor, source, thread_id, _held_reason(decision), via)
    return _normal(thread_id, owner, row, verify)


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
        if source != ANALYST or actor_reaches_restricted(actor):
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
        rows = session_classification_repo().rows_for_threads(source, list(owners))
    except RequiresPostgresBackend:
        rows = {}
    return {
        thread_id: (
            sensitivity_label(rows.get(thread_id)),
            _decide(actor, source, thread_id, rows.get(thread_id), owner, config, None, False),
        )
        for thread_id, owner in owners.items()
    }


def cut_turns(turns: list[dict], vis: Visibility, keys_of: Callable[[dict], list[str]]) -> list[dict]:
    if vis.kind == "full":
        return list(turns)
    if vis.kind == "none" or not vis.visible:
        return []
    out: list[dict] = []
    anchored = False
    for turn in turns:
        keys = [key for key in keys_of(turn) if key in vis.known]
        if any(key not in vis.visible for key in keys):
            break
        out.append(turn)
        anchored = anchored or bool(keys)
        if vis.through_key in keys:
            break
    return out if anchored else []


def turn_keys(turns: Sequence[Any], *, store_backed: bool) -> Callable[[dict], list[str]]:
    if not store_backed:
        return file_turn_keys
    from src.session_telemetry.transcript import events_from_transcript

    _, _, events = events_from_transcript(list(turns))
    by_seq: dict[int, list[str]] = {}
    for event in events:
        by_seq.setdefault(event.seq, []).append(event.event_key)
    by_turn = {id(turn): by_seq.get(index, []) for index, turn in enumerate(turns)}
    return lambda turn: by_turn.get(id(turn), [])


def visible_turns(
    actor: dict, turns: list[dict], *, owner_id: str | None = None, via: str | None = None
) -> tuple[Visibility, list[dict]]:
    if not sensitivity_on():
        return FULL, turns
    from services.session_pipeline.lib import thread_id_of

    vis = visibility(actor, ANALYST, thread_id_of(turns), owner_id=owner_id, via=via)
    if vis.kind != "partial":
        return vis, turns if vis.kind == "full" else []
    return vis, cut_turns(turns, vis, turn_keys(turns, store_backed=vis.store_backed))


__all__ = [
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
    "turn_keys",
    "visibility",
    "visible_through_key",
    "visible_turns",
]
