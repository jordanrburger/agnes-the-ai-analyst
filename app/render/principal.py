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
