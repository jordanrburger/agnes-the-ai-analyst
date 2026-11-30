"""The credential failures every Agnes command reports the same way.

Spec §5.2/§5.8: a shared code per state so a client (the desktop, a script)
can branch on `error` instead of parsing prose that differs per command —
and, per task-9 review C-1, shared by *every* CLI command, not just the
three (`auth`, `library`, `chat`) that render it specially.

``AuthError`` subclasses `cli.v2_client.V2ClientError` (rather than a bare
``Exception``) specifically so that every pre-existing ``except
V2ClientError`` handler across the CLI — ``catalog``, ``connectors``,
``my_stack``, ``snapshot``, every MCP tool body in ``cli/mcp/server.py``,
and so on — keeps catching a 401 and rendering *something* readable exactly
as it did before this module existed, with the SAME exit code. The three
migrated commands additionally special-case ``isinstance(exc, AuthError)``
*before* their generic `V2ClientError` handling to render the shared typed
vocabulary (`emit`, below) instead of the generic body-dump renderer.

``classify_401`` is the ONE place a 401 response body becomes one of three
codes — reused by `cli/v2_client.py::_raise_for_status` (which raises the
typed error directly for every 401 any `/api/v2/*` or `/api/*` call makes
through this client). It string-matches against `MISSING_AUTH_HEADER_DETAIL`
and `REAUTH_FIXES_IT_DETAILS`, both imported from `src/auth_error_literals.py`
— the SAME dict (`AUTH_DETAIL_BY_REASON`) `app/auth/dependencies.py` builds
its own responses from, not a second, re-typed copy of its values (task-9
re-review New-2), so the CLI's classification cannot silently drift from
what the server actually sends.
"""

from __future__ import annotations

import json as _json
from typing import Any, NoReturn

import typer

from cli.lib.terminal_text import terminal_plain
from cli.v2_client import V2ClientError
from src.auth_error_literals import AUTH_DETAIL_BY_REASON, MISSING_AUTH_HEADER_DETAIL, REAUTH_FIXES_IT_DETAILS

CODE_NOT_SIGNED_IN = "not_signed_in"
CODE_CREDENTIAL_EXPIRED = "credential_expired"
CODE_CREDENTIAL_REJECTED = "credential_rejected"


class AuthError(V2ClientError):
    """Base for the credential failures every Agnes command reports the
    same way. Always `status_code == 401`.

    Deliberately NOT the dataclass-generated `__init__` — `code` /
    `default_message` are class attributes naming the typed vocabulary, not
    dataclass fields alongside `status_code`/`body`/`message`. `__str__` is
    overridden too: a caller that does `str(exc)` (the fallback path every
    non-migrated command's error rendering already uses) sees the friendly
    `message`, never `V2ClientError`'s structured-body pretty-printer —
    there is no structured detail to print for a bare 401 rejection.
    """

    code = ""
    default_message = ""

    def __init__(self, message: str | None = None, *, body: Any = None) -> None:
        self.status_code = 401
        self.body = body
        self.message = message or self.default_message

    def __str__(self) -> str:
        return self.message


class NotSignedIn(AuthError):
    code = CODE_NOT_SIGNED_IN
    default_message = "Not signed in. Run: agnes auth login"


class CredentialExpired(AuthError):
    code = CODE_CREDENTIAL_EXPIRED
    default_message = "Your credential expired. Run: agnes auth login"


class CredentialRejected(AuthError):
    """A 401 for a reason re-signing in as the SAME credential will not
    fix — a wrong-surface agent PAT (`agent_pat_wrong_surface`), a
    deactivated account, a project/role mismatch on a Keboola-header
    caller, or an unexpected server-side verification failure (see
    `src.auth_error_literals.AUTH_DETAIL_BY_REASON` /
    `app/auth/dependencies.py`'s `_KEBOOLA_HEADER_DETAIL`). The server's own
    `detail` text IS the message passed to the constructor when it reads
    like prose — never the "run agnes auth login" line, which would send
    the analyst on a retry that fails identically.
    """

    code = CODE_CREDENTIAL_REJECTED
    default_message = "This credential was rejected by the server."


_REAUTH_MESSAGE_BY_DETAIL: dict[str, str] = {
    AUTH_DETAIL_BY_REASON["pat_revoked"]: "Your token was revoked. Run: agnes auth login",
    AUTH_DETAIL_BY_REASON["pat_unknown"]: "The server does not recognize your token. Run: agnes auth login",
    AUTH_DETAIL_BY_REASON["pat_mismatch"]: "The server does not recognize your token. Run: agnes auth login",
    AUTH_DETAIL_BY_REASON["invalid_token"]: "Your credential is invalid or expired. Run: agnes auth login",
    AUTH_DETAIL_BY_REASON["session_revoked"]: "Your session was revoked. Run: agnes auth login",
}


_LOGIN_SUFFIX = " Run: agnes auth login"


def _sent_token(request: Any) -> str | None:
    try:
        header = request.headers.get("authorization")
    except Exception:
        return None
    if isinstance(header, str) and header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return None


def response_request(r: Any) -> Any:
    try:
        return r.request
    except RuntimeError:
        return None


def _reauth_message(message: str, request: Any = None) -> str:
    from cli.config import get_token
    from cli.token_status import service_account_renewal_hint, service_account_slug

    try:
        token = _sent_token(request) if request is not None else get_token()
        slug = service_account_slug(token)
    except Exception:
        slug = None
    if slug and message.endswith(_LOGIN_SUFFIX):
        hint = service_account_renewal_hint(slug)
        return f"{message[: -len(_LOGIN_SUFFIX)]} Please {hint}."
    return message


def _detail_of(body: Any) -> Any:
    """The literal ``detail`` string out of a parsed 401 error body — the
    plain shape FastAPI serializes an ``HTTPException(401, detail=...)``
    into, and what `cli/v2_client.py`'s ``_parse_error_body`` hands back."""
    return body.get("detail") if isinstance(body, dict) else None


def _looks_like_prose(detail: str) -> bool:
    """A human-readable sentence has at least one space; a bare machine
    code (`git_scope_token_not_allowed`, a broker/runner reason like
    `bad_runner_token` or `ticket_scope_mismatch`, ...) does not (task-9
    re-review Minor-3). A code is never the analyst's WHOLE error message —
    `classify_401` falls back to `CredentialRejected`'s canned prose instead
    of surfacing the identifier verbatim."""
    return " " in detail


def classify_401(body: Any, *, request: Any = None) -> AuthError:
    """Map a 401 response body to one of the three typed classes.

    - `NotSignedIn` only when the server itself says no credential arrived
      at all (`MISSING_AUTH_HEADER_DETAIL`).
    - `CredentialExpired` when a token WAS sent and the server's reason is
      one where signing in again fixes it (revoked, expired, unrecognized,
      mismatched, or a revoked session — `REAUTH_FIXES_IT_DETAILS`).
    - `CredentialRejected` for every other 401 detail that reads like prose
      — passed through verbatim as the message, since re-running
      `agnes auth login` would fail again in exactly the same way. A detail
      that is a bare machine code (no spaces — `_looks_like_prose` says no)
      falls back to `CredentialRejected`'s own canned message instead of
      showing the raw code as the whole explanation.
    """
    detail = _detail_of(body)
    if detail == MISSING_AUTH_HEADER_DETAIL:
        return NotSignedIn(body=body)
    if isinstance(detail, str) and detail:
        if detail in REAUTH_FIXES_IT_DETAILS:
            mapped = _REAUTH_MESSAGE_BY_DETAIL.get(detail)
            return CredentialExpired(_reauth_message(mapped or CredentialExpired.default_message, request), body=body)
        if _looks_like_prose(detail):
            return CredentialRejected(detail, body=body)
        return CredentialRejected(body=body)
    return CredentialExpired(
        _reauth_message("The server refused your credential. Run: agnes auth login", request), body=body
    )


def emit(exc: AuthError, *, as_json: bool) -> NoReturn:
    """Render one auth failure and exit 1 — the only renderer, so the wording
    and the code cannot drift between commands."""
    if as_json:
        typer.echo(_json.dumps({"error": exc.code, "message": exc.message}, indent=2))
    else:
        typer.echo(terminal_plain(exc.message), err=True)
    raise typer.Exit(1)
