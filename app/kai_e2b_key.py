from __future__ import annotations

import re

from src.repositories import system_secrets_repo

SECRET_NAME = "kai/e2b_api_key"
_KEY_SHAPE = re.compile(r"^e2b_[A-Za-z0-9]+$")


class InvalidE2bKey(ValueError):
    pass


def validate(value: str) -> str:
    candidate = (value or "").strip()
    if not _KEY_SHAPE.fullmatch(candidate):
        raise InvalidE2bKey("an E2B API key looks like e2b_ followed by letters and digits")
    return candidate


def read() -> str | None:
    return system_secrets_repo().get(SECRET_NAME)


def has_value() -> bool:
    return system_secrets_repo().has(SECRET_NAME)


def store(value: str) -> None:
    system_secrets_repo().upsert(SECRET_NAME, validate(value))


def clear() -> None:
    system_secrets_repo().delete(SECRET_NAME)
