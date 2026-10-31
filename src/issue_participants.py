from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SWITCH = "issue_participants"
MAX_PARTICIPANTS = 20

EVENT_ADDED = "added"
EVENT_REMOVED = "removed"
EVENT_LEFT = "left"
EVENT_SKIPPED = "skipped"
EVENT_NOT_ON_TICKET = "not_on_ticket"


def participants_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def may_see(report: Mapping[str, Any], user_id: str) -> bool:
    from src.issue_privacy import issue_right

    right = issue_right(report)
    if right is None:
        return True
    from app.auth.super_admin import holds_right
    from app.resource_types import ResourceType

    return bool(holds_right(user_id, ResourceType(right)))
