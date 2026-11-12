from __future__ import annotations

SWITCH = "issue_awaiting_reporter"


def awaiting_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))
