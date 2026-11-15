from __future__ import annotations

from typing import Literal, get_args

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


def checked_reason(reason: str) -> str:
    if reason not in REASONS:
        raise ValueError(f"{reason!r} is not an unmatched reason")
    return reason
