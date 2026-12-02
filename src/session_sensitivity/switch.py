from __future__ import annotations

from datetime import datetime
from typing import Any

SWITCH = "session_sensitivity"


def switch_on_in(config: dict) -> bool:
    from app.instance_config import coerce_flag_value
    from app.switches import get_switch

    switch = get_switch(SWITCH)
    node: Any = config
    for key in switch.config_keys:
        node = node.get(key) if isinstance(node, dict) else None
    return bool(switch.default if node is None else coerce_flag_value(node, switch.default))


def record_switch_save(before: dict, after: dict, *, at: datetime) -> datetime | None:
    if switch_on_in(before) or not switch_on_in(after):
        return None
    from src.repositories import RequiresPostgresBackend, session_classification_repo

    try:
        return session_classification_repo().record_enabled_since(at)
    except RequiresPostgresBackend:
        return None
