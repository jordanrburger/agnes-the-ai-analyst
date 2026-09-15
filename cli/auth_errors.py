"""The two credential failures every Agnes command reports the same way.

Spec §5.8: one code per state so a client (the desktop) can map both to the
single "Sign in to Agnes" screen instead of guessing from prose that differs
per command.

``classify_401`` is the ONE place that turns a 401 response body into one of
these two codes — reused by `cli/v2_client.py::_raise_for_status` (which
raises the typed error directly for every 401 any `/api/v2/*` or `/api/*`
call makes through this client) and by `cli/commands/auth.py::_classify_401`
(kept for the handful of call sites that already caught a plain
`V2ClientError` before this module existed). It string-matches against
`MISSING_AUTH_HEADER_DETAIL` — the SAME constant `app/auth/dependencies.py`
raises with, imported from `src/auth_error_literals.py` rather than
duplicated as a second literal, so the two sides cannot drift apart
silently (see `tests/test_cli_auth_status.py`'s pinning test).
"""

from __future__ import annotations

import json as _json
from typing import Any

import typer

from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

CODE_NOT_SIGNED_IN = "not_signed_in"
CODE_CREDENTIAL_EXPIRED = "credential_expired"


class AuthError(Exception):
    code = ""
    message = ""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.message)
        if message:
            self.message = message


class NotSignedIn(AuthError):
    code = CODE_NOT_SIGNED_IN
    message = "Not signed in. Run: agnes auth login"


class CredentialExpired(AuthError):
    code = CODE_CREDENTIAL_EXPIRED
    message = "Your credential expired. Run: agnes auth login"


def _detail_of(body: Any) -> Any:
    """The literal ``detail`` string out of a parsed 401 error body — the
    plain shape FastAPI serializes an ``HTTPException(401, detail=...)``
    into, and what `cli/v2_client.py`'s ``_parse_error_body`` hands back."""
    return body.get("detail") if isinstance(body, dict) else None


def classify_401(body: Any) -> AuthError:
    """Map a 401 response body to one of the two typed codes.

    `not_signed_in` only when the server itself says no credential arrived
    at all (`MISSING_AUTH_HEADER_DETAIL` — `app/auth/dependencies.py`); a
    token WAS sent for every other rejection (revoked, expired, wrong
    account/instance, unrecognized), so those all map to
    `credential_expired`: a credential existed and no longer works, fixed
    the same way either way (sign in again).
    """
    if _detail_of(body) == MISSING_AUTH_HEADER_DETAIL:
        return NotSignedIn()
    return CredentialExpired()


def emit(exc: AuthError, *, as_json: bool) -> None:
    """Render one auth failure and exit 1 — the only renderer, so the wording
    and the code cannot drift between commands."""
    if as_json:
        typer.echo(_json.dumps({"error": exc.code, "message": exc.message}, indent=2))
    else:
        typer.echo(exc.message, err=True)
    raise typer.Exit(1)
