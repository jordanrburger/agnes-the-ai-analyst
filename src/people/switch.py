from __future__ import annotations


def people_enabled() -> bool:
    from app.switches import switch_value
    from src.directory.resolve import directory_enabled

    return bool(switch_value("people")) and directory_enabled()


def capabilities_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("capabilities")) and people_enabled()


def help_counts_shown() -> bool:
    from app.instance_config import get_value

    return capabilities_enabled() and get_value("capabilities", "help_counts", default=True) is not False
