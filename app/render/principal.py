from __future__ import annotations

import dataclasses
import hashlib
from typing import Any

_TUPLE_FIELDS = frozenset({"member_user_ids"})


def _principal_classes() -> dict[str, type]:
    from app.auth.session_principal import PRINCIPAL_TYPES

    return {cls.__name__: cls for cls in PRINCIPAL_TYPES}


def snapshot(user: Any) -> dict[str, Any] | None:
    from app.auth.session_principal import PRINCIPAL_TYPES

    if not isinstance(user, PRINCIPAL_TYPES):
        return None
    fields: dict[str, Any] = {}
    for item in dataclasses.fields(user):  # type: ignore[arg-type]
        value = getattr(user, item.name)
        if item.name == "intersection":
            value = {str(k): sorted(str(x) for x in v) for k, v in (value or {}).items()}
        elif isinstance(value, (tuple, list, frozenset, set)):
            value = [str(x) for x in value]
        fields[item.name] = value
    return {"type": type(user).__name__, "fields": fields}


def restore(data: Any) -> Any:
    if not isinstance(data, dict):
        return None
    cls = _principal_classes().get(str(data.get("type") or ""))
    raw = data.get("fields")
    if cls is None or not isinstance(raw, dict):
        return None
    kwargs: dict[str, Any] = {}
    for item in dataclasses.fields(cls):
        if item.name not in raw:
            continue
        value = raw[item.name]
        if item.name == "intersection":
            value = {str(k): frozenset(str(x) for x in v) for k, v in (value or {}).items()}
        elif item.name in _TUPLE_FIELDS and isinstance(value, list):
            value = tuple(value)
        kwargs[item.name] = value
    try:
        return cls(**kwargs)
    except TypeError:
        return None


def caller_key(user: Any) -> str:
    from app.artifacts.access import human_id

    snap = snapshot(user)
    if snap is None:
        return f"user:{human_id(user)}"
    fields = snap["fields"]
    identity = {k: fields[k] for k in sorted(fields) if k != "intersection" and k != "action_mode"}
    digest = hashlib.sha256(repr(sorted(identity.items())).encode("utf-8")).hexdigest()[:24]
    return f"{snap['type']}:{human_id(user)}:{digest}"


def supported(user: Any) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal, SessionPrincipal

    return not isinstance(user, PRINCIPAL_TYPES) or isinstance(user, (AgentPrincipal, SessionPrincipal))


def _current_intersection(original: Any) -> dict[str, frozenset[str]] | None:
    from app.auth.session_principal import AgentPrincipal, SessionPrincipal

    if isinstance(original, AgentPrincipal):
        from src.agent_scope_intersection import resolve_caller_authority
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(original.agent_id, include_managed=True)
        if agent is None or agent.get("deleted_at") is not None:
            return None
        return dict(resolve_caller_authority(original.agent_id, original.caller_user_id or original.owner_user_id))
    if isinstance(original, SessionPrincipal):
        from src.grant_intersection import compute_grant_intersection
        from src.repositories import chat_session_participants_repo

        live = [
            p
            for p in chat_session_participants_repo().get_session_participants(original.session_id)
            if getattr(p, "left_at", None) is None
        ]
        if not live or {p.user_id for p in live} != set(original.participant_user_ids):
            return None
        return compute_grant_intersection([p.user_email for p in live])
    return None


def current(data: Any) -> Any:
    original = restore(data)
    if original is None:
        return None
    try:
        live = _current_intersection(original)
    except Exception:  # noqa: BLE001
        return None
    if live is None:
        return None
    narrowed = {
        key: frozenset(scope) & frozenset(live.get(key, frozenset())) for key, scope in original.intersection.items()
    }
    return dataclasses.replace(original, intersection=narrowed)
