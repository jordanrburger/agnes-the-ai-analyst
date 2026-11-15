from __future__ import annotations

DUPLICATE_EMAIL = "duplicate_email"
AMBIGUOUS = "ambiguous"
EMAIL_TAKEN = "email_taken"
NO_EMAIL = "no_email"
DUPLICATE_EMPLOYEE_ID = "duplicate_employee_id"

REASONS = (DUPLICATE_EMAIL, AMBIGUOUS, EMAIL_TAKEN, NO_EMAIL, DUPLICATE_EMPLOYEE_ID)

IDP_PROVIDERS = ("entra", "okta", "google")
HR_PROVIDERS = ("workday", "personio", "scim")
PROVIDERS = (*IDP_PROVIDERS, *HR_PROVIDERS)

KINDS = ("sync", "idp:entra", "idp:okta", "idp:google", "hris:workday", "hris:personio", "scim")


def checked_reason(reason: str) -> str:
    if reason not in REASONS:
        raise ValueError(f"{reason!r} is not an unmatched reason")
    return reason
