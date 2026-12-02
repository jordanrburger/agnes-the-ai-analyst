from __future__ import annotations

from app.switches import switch_value


def sso_email_follow_on() -> bool:
    return bool(switch_value("sso_email_follow"))
