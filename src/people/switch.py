from __future__ import annotations


def people_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("people"))


def help_counts_shown() -> bool:
    from app.instance_config import get_value

    return people_enabled() and get_value("capabilities", "help_counts", default=True) is not False
