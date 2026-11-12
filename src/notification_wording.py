from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

SEPARATOR = " · "
_EMAIL_LIKE = re.compile(r"\S+@\S+")


def one_line(value: Any) -> str:
    return " ".join(str(value or "").split())


def humanise_local_part(email: str) -> str:
    local = one_line(email).split("@", 1)[0]
    words = [word for word in re.split(r"[._\-+\s]+", local) if word]
    return " ".join(word[:1].upper() + word[1:] for word in words)


def person_name(user: Mapping[str, Any] | None, fallback: str = "Someone") -> str:
    if not user:
        return fallback
    name = one_line(user.get("name"))
    if name and not _EMAIL_LIKE.search(name):
        return name
    return humanise_local_part(str(user.get("email") or "")) or fallback


def thing_name(value: Any, fallback: str) -> str:
    return one_line(value) or fallback


def row_body(event: str, *details: str | None) -> str:
    return SEPARATOR.join([event, *[one_line(detail) for detail in details if one_line(detail)]])


def short_date(value: date | datetime) -> str:
    return f"{value.strftime('%b')} {value.day}"
