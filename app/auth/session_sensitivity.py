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
    session_events,
)
from src.session_sensitivity.projection import project_turns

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
    read_bytes: int = 0


FULL = Visibility("full")
OWNER = Visibility("full", owner=True)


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


def _stored_pairs(row: Mapping[str, Any] | None) -> frozenset[tuple[str, str]]:
    checked = (row or {}).get("checked")
    pairs = checked if isinstance(checked, list) else []
    return frozenset(
        (str(pair[0]), str(pair[1])) for pair in pairs if isinstance(pair, (list, tuple)) and len(pair) == 2
    )


def _read_held(
    actor: Any,
    source: str,
    thread_id: str,
    reason: str,
    via: str | None,
    row: Mapping[str, Any] | None = None,
    owner: str | None = None,
) -> Visibility:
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
    store_backed = source == ANALYST and has_store_session(thread_id, owner)
    return Visibility("full", None, reason, _stored_pairs(row), store_backed)


def _normal(thread_id: str, owner: str | None, row: Mapping[str, Any], verify: bool) -> Visibility:
    if not verify:
        checked = row.get("checked") if isinstance(row.get("checked"), list) else []
        if not checked:
            return Visibility("none", None, "unchecked_tail")
        return Visibility("partial", str(checked[-1][0]), "unchecked_tail")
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
        has_store_session(thread_id, owner),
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
        return _read_held(actor, source, thread_id, "error", via, row, owner)
    if source != ANALYST:
        return _read_held(actor, source, thread_id, _held_reason(decision), via, row, owner)
    if not rated or row is None:
        return Visibility("none", None, "pending")
    if decision in HELD:
        return _read_held(actor, source, thread_id, _held_reason(decision), via, row, owner)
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

    vis = visibility(actor, ANALYST, thread_id_of(turns), owner_id=owner_id, via=via)
    if vis.kind == "none":
        return vis, []
    if vis.owner:
        return vis, turns
    return project(vis, project_turns(turns, vis.checked, store_backed=vis.store_backed, name=name))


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
