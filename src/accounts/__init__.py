from __future__ import annotations

from app.switches import switch_value


def feature_on() -> bool:
    return bool(switch_value("account_email_change_and_merge"))
