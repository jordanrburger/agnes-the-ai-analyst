from __future__ import annotations

import importlib
from typing import Any, Literal, TypedDict
from urllib.parse import quote

from app.auth.provider_registry import provider_allowed


class LoginButton(TypedDict):
    name: str
    label: str
    url: str
    variant: Literal["primary", "secondary"]


def _probe(module: str, attr: str) -> Any:
    try:
        return getattr(importlib.import_module(f"app.auth.providers.{module}"), attr)()
    except Exception:  # noqa: BLE001
        return None


def _with_next(url: str, next_path: str) -> str:
    return f"{url}?next={quote(next_path, safe='')}" if next_path else url


def _button(name: str, label: str, url: str, variant: Literal["primary", "secondary"], next_path: str) -> LoginButton:
    return {"name": name, "label": label, "url": _with_next(url, next_path), "variant": variant}


def google_offered() -> bool:
    return provider_allowed("google") and bool(_probe("google", "is_available"))


def email_offered() -> bool:
    return provider_allowed("email") and bool(_probe("email", "is_available"))


def login_buttons(next_path: str) -> list[LoginButton]:
    buttons: list[LoginButton] = []
    if google_offered():
        buttons.append(_button("google", "Sign in with Google", "/auth/google/login", "primary", next_path))
    if provider_allowed("password"):
        buttons.append(_button("password", "Sign in with Email & Password", "/login/password", "secondary", next_path))
    if email_offered():
        buttons.append(_button("email", "Sign in with Email Link", "/login/email", "secondary", next_path))
    if provider_allowed("keboola") and _probe("keboola", "is_available"):
        buttons.append(_button("keboola", "Sign in with Keboola", "/auth/keboola/login", "primary", next_path))
    if provider_allowed("microsoft") and _probe("microsoft", "is_available"):
        buttons.append(_button("microsoft", "Sign in with Microsoft", "/auth/microsoft/login", "primary", next_path))
    if provider_allowed("sso"):
        sso_label = _probe("sso", "login_offering")
        if sso_label:
            buttons.append(_button("sso", f"Sign in with {sso_label}", "/auth/sso/login", "primary", next_path))
    return buttons


def _expected_keboola_project() -> str:
    try:
        from app.auth.providers import keboola_verify

        return keboola_verify.configured_project_id() or ""
    except Exception:  # noqa: BLE001
        return ""


def login_error_message(code: str, brand: str) -> str | None:
    brand = brand or "Agnes"
    if code == "keboola_project_mismatch":
        project = _expected_keboola_project() or "configured for this instance"
        return (
            "Your Keboola session belongs to a different project than this instance. "
            f"Retry and pick project {project} on the Keboola sign-in screen."
        )
    messages = {
        "not_in_allowed_group": (
            f"Your Google account isn’t a member of any group permitted to use this {brand} instance. "
            f"Ask your {brand} administrator to grant you access."
        ),
        "group_check_unavailable": (
            "We couldn’t verify your group membership with Google right now. Please try signing in again in a moment."
        ),
        "microsoft_group_check_unavailable": (
            "We couldn’t verify your group membership with Microsoft right now. "
            "Please try signing in again in a moment."
        ),
        "google_email_unverified": (
            "Google reports this account’s email address as unverified. Verify it with Google, then try again."
        ),
        "deactivated": (
            f"This account has been deactivated. Contact your {brand} administrator if you believe this is in error."
        ),
        "invalid": "Incorrect email or password. Check them and try again.",
        "session_expired": "This sign-in page expired. Enter your details and sign in again.",
        "auth_internal": "Sign-in failed because of a server error. Please try again in a moment.",
        "oauth_failed": "Google sign-in failed. Please try again.",
        "no_email": "Google didn’t return an email for this account.",
        "domain_not_allowed": f"This email’s domain is not permitted to sign in to this {brand} instance.",
        "google_not_configured": "Google sign-in is not configured on this server.",
        "keboola_oauth_failed": "Keboola sign-in failed. Please try again.",
        "keboola_not_configured": "Keboola sign-in is not configured on this server.",
        "microsoft_oauth_failed": "Microsoft sign-in failed. Please try again.",
        "microsoft_no_email": "Microsoft didn’t return an email for this account.",
        "microsoft_not_configured": "Microsoft sign-in is not configured on this server.",
        "microsoft_not_in_allowed_group": (
            f"Your Microsoft account isn’t a member of any Entra ID group permitted to use this {brand} instance. "
            f"Ask your {brand} administrator to grant you access."
        ),
        "keboola_not_permitted": (
            f"Your Keboola token or project role is not permitted to sign in here. Contact your {brand} administrator."
        ),
        "keboola_oauth_not_master": (
            "Keboola sign-in was refused: the session Keboola issued did not verify as a master token, "
            f"which is unexpected for an interactive login. Please report this to your {brand} administrator."
        ),
        "email_not_configured": "Email link sign-in is not available on this server (no mail delivery configured).",
        "email_send_failed": (
            f"We couldn’t send the sign-in email. Please try again later or contact your {brand} administrator."
        ),
        "sso_not_configured": "External SSO sign-in is not configured on this server.",
        "sso_oauth_failed": "External SSO sign-in failed. Please try again.",
        "sso_no_email": (
            "Your identity provider didn’t return a usable email for this account. "
            "Ask your administrator to check the account’s email attribute."
        ),
        "sso_no_subject": (
            "Your identity provider didn’t return the expected account identifier. Contact your administrator."
        ),
        "sso_wrong_tenant": (
            "This account belongs to a different organization than the one configured for SSO sign-in here."
        ),
        "sso_wrong_issuer": (
            "This sign-in came from a different identity provider than the one configured for SSO sign-in here."
        ),
        "sso_wrong_audience": (
            "Your identity provider issued this sign-in for a different application. Contact your administrator."
        ),
        "sso_email_unverified": (
            "Your identity provider reports this account’s email as unverified. Verify it there, then try again."
        ),
        "sso_identity_conflict": (
            "This email address is already associated with a different external identity. "
            f"Contact your {brand} administrator to resolve the conflict."
        ),
    }
    return messages.get(code)
