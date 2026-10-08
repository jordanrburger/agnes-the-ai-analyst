from __future__ import annotations

from typing import Any

from app.instance_config import get_value

AUTHORIZATION_CEILING_KEY = "authorization_validity_seconds"
AUTHORIZATION_CEILING_DEFAULT_SECONDS = 900
AUTHORIZATION_CEILING_ERROR = "wallet.authorization_validity_seconds must be a whole number of seconds above 0"


class AuthorizationCeilingInvalid(ValueError):
    def __init__(self) -> None:
        super().__init__(AUTHORIZATION_CEILING_ERROR)


def valid_authorization_ceiling(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def authorization_ceiling_seconds() -> int:
    value = get_value("wallet", AUTHORIZATION_CEILING_KEY, default=AUTHORIZATION_CEILING_DEFAULT_SECONDS)
    if value is None:
        return AUTHORIZATION_CEILING_DEFAULT_SECONDS
    if not valid_authorization_ceiling(value):
        raise AuthorizationCeilingInvalid()
    return int(value)


def authorization_ceiling_view() -> dict[str, int | str | None]:
    try:
        seconds = authorization_ceiling_seconds()
    except AuthorizationCeilingInvalid as exc:
        return {"authorization_ceiling_seconds": None, "authorization_ceiling_error": str(exc)}
    return {"authorization_ceiling_seconds": seconds, "authorization_ceiling_error": None}
