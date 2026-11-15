from __future__ import annotations

from typing import Literal, get_args

from src.directory.sync import SYNC_PREFIX

DUPLICATE_EMAIL = "duplicate_email"
AMBIGUOUS = "ambiguous"
EMAIL_TAKEN = "email_taken"
NO_EMAIL = "no_email"
DUPLICATE_EMPLOYEE_ID = "duplicate_employee_id"

Reason = Literal["duplicate_email", "ambiguous", "email_taken", "no_email", "duplicate_employee_id"]
Provider = Literal["entra", "okta", "google", "workday", "personio", "scim"]
Kind = Literal["sync", "idp:entra", "idp:okta", "idp:google", "hris:workday", "hris:personio", "scim"]

REASONS: tuple[str, ...] = get_args(Reason)
PROVIDERS: tuple[str, ...] = get_args(Provider)
KINDS: tuple[str, ...] = get_args(Kind)

HR_PROVIDER_OF_KIND: dict[str, str] = {"hris:workday": "workday", "hris:personio": "personio", "scim": "scim"}


def words(values: tuple[str, ...]) -> str:
    quoted = [f"``{value}``" for value in values]
    return ", ".join(quoted[:-1]) + f" or {quoted[-1]}" if len(quoted) > 1 else "".join(quoted)


def provider_for(kind: str | None, source: str) -> str:
    if kind in HR_PROVIDER_OF_KIND:
        return HR_PROVIDER_OF_KIND[kind]
    return source.removeprefix(SYNC_PREFIX)


def checked_listing(kind: str | None, source: str) -> None:
    if kind is None:
        return
    if kind not in KINDS or provider_for(kind, source) not in PROVIDERS:
        raise ValueError(f"the source {source!r} of kind {kind!r} cannot hold unmatched records")


def checked_reason(reason: str) -> str:
    if reason not in REASONS:
        raise ValueError(f"{reason!r} is not an unmatched reason")
    return reason
