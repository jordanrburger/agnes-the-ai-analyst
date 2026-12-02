import json
import socket

import httpx
import typer

from cli.auth_errors import AuthError, NotSignedIn, emit
from cli.client import RedirectHardStop, api_get, api_patch, api_post, error_detail, error_detail_object
from cli.config import (
    clear_token,
    get_server_url,
    get_token,
    load_config,
    resolve_server_url,
    save_config,
    save_token,
)
from cli.elevation import DEFAULT_ELEVATION_MINUTES, MAX_ELEVATION_MINUTES, MIN_ELEVATION_MINUTES
from cli.error_render import credential_refusal_text, refusal_sentence, super_admin_refusal_text
from cli.lib.loopback import DEFAULT_LOGIN_TIMEOUT, MAX_LOGIN_TIMEOUT, MIN_LOGIN_TIMEOUT
from cli.server_moved import classify_redirect, is_redirect, moved_server_message

auth_app = typer.Typer(help="Authentication commands")

# Server-side PAT verification (import-token) hits a live endpoint, so the
# timeout is generous and operator-tunable via AGNES_VERIFY_TIMEOUT (seconds)
# for slow links or a transiently-loaded server.
_VERIFY_TIMEOUT_DEFAULT = 15.0


def _resolve_verify_timeout(raw: str | None) -> float:
    """Verification HTTP timeout in seconds, overridable via AGNES_VERIFY_TIMEOUT.

    Falls back to the default on an unset, non-numeric, or non-positive value so
    a typo can never disable the timeout entirely.
    """
    if not raw:
        return _VERIFY_TIMEOUT_DEFAULT
    try:
        val = float(raw)
    except ValueError:
        return _VERIFY_TIMEOUT_DEFAULT
    return val if val > 0 else _VERIFY_TIMEOUT_DEFAULT


def _warn_verify_unavailable(server_url: str, reason: str) -> None:
    """Warn that server-side PAT verification could not complete, then proceed.

    The token has already been decoded locally and was not rejected (no 401), so
    a transient inability to verify — a read timeout, or a 5xx from an
    overloaded endpoint — must not fail an otherwise-valid credential.
    """
    typer.echo(
        f"Warning: could not verify token against {server_url} ({reason}). "
        "The token decoded locally and was not rejected, so it will be saved. "
        "If a later command reports it invalid, re-run "
        "'agnes auth import-token' once the server is healthy.",
        err=True,
    )


def _manual_token_hint(server_url: str) -> None:
    """Print the fallback path when the browser flow can't be used."""
    from cli.profile import resolve

    server = server_url.rstrip("/")
    resolution = resolve()
    profile = f"--profile {resolution.name} " if resolution.reason == "flag" else ""
    typer.echo(
        "\nManual fallback — create a token in your browser, then import it:\n"
        f"  1. Open {server}/settings/api\n"
        "  2. Click 'Create token', name it (e.g. 'cli'), copy it\n"
        f"  3. agnes {profile}auth import-token --server {server}  (paste the token when asked)",
        err=True,
    )


def _require_server(explicit: str | None) -> str:
    """Resolve the server to sign in against, or exit 1 naming the fix.

    Both login paths (browser loopback and ``--password``) run through here
    BEFORE anything else, so neither can fall back to `get_server_url()`'s
    ``http://localhost:8000`` default and send the user to a server that
    isn't there. Exporting ``AGNES_SERVER`` keeps the rest of this process —
    including the manual-fallback hint on failure — on the resolved host;
    writing it to the config is `_persist_server`'s job, once the sign-in has
    actually worked.
    """
    import os

    resolved = resolve_server_url(explicit)
    if not resolved:
        typer.echo(
            "No server configured. Pass --server https://<your-agnes-host>, or set "
            "AGNES_SERVER.\n"
            "  Running an instance on this machine? --server http://localhost:8000",
            err=True,
        )
        raise typer.Exit(1)
    os.environ["AGNES_SERVER"] = resolved
    return resolved


def _persist_server(explicit: str | None, resolved: str) -> None:
    """Save an explicitly-passed ``--server`` — only after a successful login.

    Without this the URL lived in ``AGNES_SERVER`` for one process only, so
    the next command (and `agnes pull`, and `whoami`) resolved back to the
    localhost default until `agnes init` seeded the config. Deliberately
    AFTER the token lands, unlike `agnes auth import-token`: a typo'd host
    that failed to sign in must not become the persisted default.
    """
    if explicit:
        save_config({"server": resolved})


_PASSWORD_LOGIN_TOKEN_DAYS = 30


def _store_personal_token(session_token: str, email: str) -> None:
    resp = api_post(
        "/auth/tokens",
        json={
            "name": f"Agnes CLI ({''.join(ch for ch in socket.gethostname() if ch.isprintable())})"[:80],
            "expires_in_days": _PASSWORD_LOGIN_TOKEN_DAYS,
            "surface": "stack",
        },
        headers={"Authorization": f"Bearer {session_token}"},
    )
    if resp.status_code != 201:
        typer.echo(f"Login failed: could not create a personal access token: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    save_token(resp.json()["token"], email)


def _login_with_password() -> None:
    """Terminal-only email+password login (no browser).

    The server is already resolved and exported by `_require_server`.
    """
    email = typer.prompt("Email")
    password = typer.prompt("Password", hide_input=True)
    body = {"email": email, "password": password}
    resp = api_post("/auth/token", json=body)
    if resp.status_code == 200:
        data = resp.json()
        _store_personal_token(data["access_token"], data["email"])
        typer.echo(f"Logged in as {data['email']}")
        return
    try:
        detail = resp.json().get("detail", resp.text)
    except Exception:
        detail = resp.text
    if resp.status_code == 401 and detail == "Invalid email or password":
        typer.echo(
            "Login failed: invalid email or password. "
            "If this account signs in via Google, SSO or magic link, it has no password: "
            "run `agnes auth login` (without --password) to use the browser flow.",
            err=True,
        )
    elif resp.status_code == 403 and detail == "password_change_required":
        typer.echo(
            "An administrator set this password, so you must choose your own first. "
            "Sign in once in the browser to set it, then run `agnes auth login --password` again.",
            err=True,
        )
    else:
        typer.echo(f"Login failed: {detail}", err=True)
    raise typer.Exit(1)


class ExchangeCodeError(Exception):
    """Raised by `exchange_cli_auth_code` when a code can't be traded for a PAT.

    ``status_code`` is ``None`` for a connection-level failure (network
    error, DNS, refused) and the HTTP status otherwise — ``404`` means the
    server predates the endpoint, anything else means the code itself was
    rejected (expired / already used / never existed; the server response is
    deliberately the same for all three). Callers decide how to phrase that
    for their own flow (`login`'s browser wording differs from
    `agnes onboard --setup-code`'s), which is why this carries the code
    rather than a pre-rendered message.
    """

    def __init__(self, message: str, *, status_code: int | None):
        super().__init__(message)
        self.status_code = status_code


def _post_exchange(server_url: str, body: dict) -> httpx.Response:
    from cli import client as _client

    with _client.get_unauthenticated_client(server_url) as http:
        return http.post("/cli/auth/exchange", json=body)


def exchange_cli_auth_code(
    code: str,
    *,
    server_url: str,
    token_name: str,
    code_verifier: str | None = None,
) -> dict:
    import os

    os.environ["AGNES_SERVER"] = server_url.rstrip("/")
    body = {"code": code, "name": token_name}
    if code_verifier is not None:
        body["code_verifier"] = code_verifier
    try:
        resp = _post_exchange(server_url, body)
    except (RedirectHardStop, Exception) as e:
        raise ExchangeCodeError(str(e), status_code=None) from e

    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        raise ExchangeCodeError(str(detail), status_code=resp.status_code)

    data = resp.json()
    save_token(data["token"], data["email"])
    return data


def browser_login(
    server_url: str,
    *,
    no_browser: bool = False,
    token_name: str | None = None,
    login_timeout: float = DEFAULT_LOGIN_TIMEOUT,
) -> dict:
    """Capture a browser-loopback code and exchange it for a PAT.

    The interactive half of ``agnes auth login``'s default (non-``--password``)
    flow, factored out so ``agnes onboard`` can fall back to the exact same
    pairing when no other credential is available (no ``--setup-code``, no
    bootstrap token file, no saved token). ``server_url`` must already be
    resolved (see `_require_server`) — this does not invent one.

    Raises `typer.Exit(1)` on any failure — timeout, browser launch failure,
    an old server without the endpoint, or a rejected exchange — printing the
    same messages `agnes auth login` has always shown, including the manual
    ``import-token`` fallback hint.
    """
    from cli.lib.loopback import capture_code_via_browser

    name = token_name or f"Agnes CLI ({socket.gethostname()})"[:80]

    if not no_browser:
        # Deliberately NOT echoing a bare `{server_url}/cli/auth/start` here.
        # That form is missing the loopback `port` and `state`, so a user who
        # copied it because no browser appeared would land on a page that
        # cannot hand the code back. `capture_code_via_browser` prints the
        # real, complete URL for every run — that is the one to paste.
        typer.echo("Sign in and approve the request — waiting for it to complete.")

    try:
        captured = capture_code_via_browser(server_url, open_browser=not no_browser, timeout=login_timeout)
    except TimeoutError as e:
        typer.echo(f"Login timed out: {e}", err=True)
        _manual_token_hint(server_url)
        raise typer.Exit(1) from e
    except Exception as e:
        typer.echo(f"Browser login failed: {e}", err=True)
        _manual_token_hint(server_url)
        raise typer.Exit(1) from e

    try:
        return exchange_cli_auth_code(
            captured.code,
            server_url=server_url,
            token_name=name,
            code_verifier=captured.code_verifier,
        )
    except ExchangeCodeError as e:
        if e.status_code == 404:
            typer.echo(
                "This server doesn't support browser login yet (needs a newer Agnes server).",
                err=True,
            )
            _manual_token_hint(server_url)
        elif e.status_code is None:
            typer.echo(f"Connection error: {e}", err=True)
        else:
            typer.echo(f"Login failed: {e}", err=True)
        raise typer.Exit(1) from e


@auth_app.command()
def login(
    server: str = typer.Option(
        None,
        help="Server URL. Required unless AGNES_SERVER or a saved config already "
        "names one; persisted for later commands when passed.",
    ),
    password: bool = typer.Option(
        False,
        "--password",
        help="Sign in with email + password in the terminal instead of the browser.",
    ),
    no_browser: bool = typer.Option(
        False,
        "--no-browser",
        help="Print the sign-in URL instead of auto-opening a browser (headless hosts).",
    ),
    login_timeout: int = typer.Option(
        DEFAULT_LOGIN_TIMEOUT,
        "--login-timeout",
        min=MIN_LOGIN_TIMEOUT,
        max=MAX_LOGIN_TIMEOUT,
        help="Seconds to wait for the browser sign-in to finish (30 to 3600).",
    ),
    replace: bool = typer.Option(
        False,
        "--replace",
        help="Point the active CLI profile at --server even when it already signs in "
        "to another server. Without it the CLI asks on a terminal, or stops and "
        "prints the 'agnes --profile <name> auth login' command.",
    ),
):
    """Sign in via your browser and store a personal access token.

    Opens your default browser to {server}/cli/auth/start, where you sign in
    with whatever provider your account uses (Google, magic link, or
    password). On approval the server hands a 90-day token straight back to
    the CLI — no copy/paste, no plaintext password in the terminal.

    Use --password for a terminal-only email+password login (rare; only for
    password accounts on a host with no browser), or --no-browser to print the
    URL when no browser can be auto-launched.

    The server comes from --server, then AGNES_SERVER, then the saved config;
    with none of the three this refuses instead of guessing a local instance.

    One CLI profile signs in to one server. When the active profile already
    signs in to another server, --server does not re-point it silently: on a
    terminal you choose a new profile, replace, or cancel; elsewhere the
    command stops and prints the 'agnes --profile <name>' command. Pass
    --replace to re-point the active profile.
    """
    from contextlib import nullcontext

    from cli.lib.login_profile import choose_login_profile, print_profile_usage
    from cli.profile import activated

    if server:
        from cli.lib.server_origin import validate_login_server

        try:
            server = validate_login_server(server)
        except ValueError as e:
            typer.echo(f"Invalid --server: {e}", err=True)
            raise typer.Exit(1) from e

    switched_to = choose_login_profile(server, replace)
    with activated(switched_to) if switched_to else nullcontext():
        _login(server, password=password, no_browser=no_browser, login_timeout=login_timeout)
    print_profile_usage(switched_to)


def _login(server: str | None, *, password: bool, no_browser: bool, login_timeout: int) -> None:
    from cli.lib.server_origin import validate_login_server

    server_url = _require_server(server)
    try:
        validate_login_server(server_url)
    except ValueError as e:
        typer.echo(f"Refusing to sign in to {server_url}: {e}", err=True)
        raise typer.Exit(1) from e

    if password:
        try:
            _login_with_password()
        except typer.Exit:
            raise
        except Exception as e:
            typer.echo(f"Connection error: {e}", err=True)
            raise typer.Exit(1) from e
        _persist_server(server, server_url)
        return

    data = browser_login(server_url, no_browser=no_browser, login_timeout=login_timeout)
    _persist_server(server, server_url)
    expires = data.get("expires_at") or "never"
    typer.echo(f"Logged in as {data['email']} (token valid until {expires}).")


def _revoke_server_token(token: str | None = None) -> bool:
    """Best-effort server-side revocation of a CLI token.

    ``token`` defaults to whatever is currently stored — pass the value
    explicitly (as `logout` does, task-9 review I-4) when the local file has
    already been cleared by the time this runs, since `get_token()` would
    otherwise see nothing.

    Every token this CLI ever stores (browser loopback login, `--password`
    login, `import-token`) is minted through `app.api.tokens.mint_pat`
    (`app/api/tokens.py`), so its JWT `jti` claim IS the PAT row id
    (`token_id=token_id` — same identifier `DELETE /auth/tokens/{token_id}`
    revokes). Decoding it locally (no signature verification needed — we
    only need the claim, and the signing secret never leaves the server) is
    enough to find "our own" token without listing every token the account
    owns.

    Uses the shared `BEST_EFFORT_TIMEOUT` (5s), not `cli.client.api_delete`'s
    30s default — this is exactly the kind of best-effort read that timeout
    exists for (task-9 review I-4): `logout` must not hang on a slow/offline
    server for a call whose failure changes only what gets reported, never
    whether the local sign-out happened.

    Returns ``True`` only on a confirmed 204 revocation. ``False`` for every
    other outcome — no token, an undecodable token, a 404 (already revoked,
    or predates PATs), or an unreachable server — so `logout` can report
    what actually happened server-side instead of assuming success.
    """
    from cli.client import revoke_token

    return revoke_token(token if token is not None else get_token())


def _drop_telemetry_token(cli_token: str | None) -> str:
    from cli.lib import telemetry_token

    record = telemetry_token.load()
    if record is None:
        return "none"
    stored = str(record.get("server") or "").rstrip("/")
    if stored != (resolve_server_url() or "").rstrip("/"):
        typer.echo(
            f"The stored telemetry token belongs to {stored or 'another server'}, so it was not revoked and "
            f"stays valid there. Sign in to {stored or 'that server'} and run `agnes telemetry disable` "
            "to revoke it.",
            err=True,
        )
        return "kept_other_server"
    revoked = False
    if cli_token:
        try:
            from cli.client import api_delete

            resp = api_delete(
                f"/auth/tokens/{record['token_id']}",
                timeout=BEST_EFFORT_TIMEOUT,
                headers={"Authorization": f"Bearer {cli_token}"},
            )
            revoked = resp.status_code in (200, 204, 404)
        except Exception:
            revoked = False
    if revoked:
        telemetry_token.clear()
        return "revoked"
    typer.echo(
        "The telemetry token could not be revoked on the server, so it is still stored and valid. "
        "Sign in and run `agnes telemetry disable` to revoke it.",
        err=True,
    )
    return "kept_unrevoked"


@auth_app.command()
def logout(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Clear stored token, and best-effort revoke it on the server.

    Local-first (task-9 review I-4): the token is read once, the LOCAL file
    is cleared IMMEDIATELY — that alone is what makes this machine "signed
    out" — and only THEN does the best-effort server-side revoke
    (`_revoke_server_token`) run, with a 5s timeout. A Ctrl-C at any point
    during that network call still leaves the credential removed from disk;
    the old order (revoke first, clear second, with a 30s default timeout)
    could leave an analyst who interrupted a slow/offline revoke still
    signed in locally.
    """
    from cli.client import revoke_token
    from cli.config import _read_token_file, _token_server, base_token, elevation_token
    from cli.lib.open_items import clear_cache

    token = base_token(get_token())
    elevated = elevation_token()
    elevated_server = _token_server(_read_token_file() or {})
    clear_token()
    clear_cache()
    telemetry_token_state = _drop_telemetry_token(token)
    if elevated:
        revoke_token(elevated, server=elevated_server)
    revoked = _revoke_server_token(token)
    if as_json:
        import json as _json

        typer.echo(
            _json.dumps(
                {"signed_out": True, "server_token_revoked": revoked, "telemetry_token": telemetry_token_state},
                indent=2,
            )
        )
        return
    typer.echo("Logged out.")
    if revoked:
        typer.echo("Server-side token revoked.")
    else:
        typer.echo(
            "Server-side revocation not confirmed (offline, already revoked, "
            "or this credential predates personal access tokens) — it will "
            "still stop working once it expires.",
            err=True,
        )


def _fetch_external_identity():
    """The caller's linked external identity from the server, or ``None``
    when it cannot be answered (offline, DuckDB-backed instance's typed 501,
    older server). whoami stays useful offline, so this is best-effort."""
    try:
        from cli.client import api_get

        resp = api_get("/api/me/external-identity", timeout=5.0)
        if resp.status_code == 200:
            return resp.json()
    except Exception:
        pass
    return None


def _identity_realm(identity: dict) -> str:
    label = "Entra tenant" if identity.get("provider_type") == "entra_oidc" else "issuer"
    return f"{label} {identity.get('tenant_id')}"


#: Shared short timeout for the best-effort local reads in this module
#: (`agnes whoami`, `agnes status --json`'s `_identity_for_status`,
#: `agnes auth status`) — a command that is otherwise pure local inspection
#: must not block on a hung/overloaded server for the library default of
#: 30s (task-7-review I-4). Mirrors `_fetch_external_identity`'s own 5.0
#: below.
BEST_EFFORT_TIMEOUT = 5.0


def _fetch_me() -> dict:
    """The caller's identity + this instance's offering, from ``GET /api/me``
    (spec §5.5). Raises ``cli.auth_errors.NotSignedIn`` when no local token
    exists at all, or a typed error (``NotSignedIn`` / ``CredentialExpired``
    from ``cli.v2_client``'s ``_raise_for_status``, or plain
    ``V2ClientError`` for any other non-2xx status) on the HTTP call itself
    — unlike ``_fetch_external_identity``, whoami's primary body is not
    optional, so a failed fetch must surface as a failure rather than
    silently degrading."""
    if not get_token():
        raise NotSignedIn()
    from cli.v2_client import api_get_json

    return api_get_json("/api/me", timeout=BEST_EFFORT_TIMEOUT)


def _whoami_sandbox() -> None:
    """`agnes auth whoami` inside a chat sandbox (AGNES_SESSION_ID set, no token).

    The sandbox deliberately holds no credential — the loopback relay attaches
    a broker ticket per request and the server replays the call under the
    session user's identity (see app/chat/relay.py + app/api/broker.py). So
    "no local token" is the HEALTHY state here, and the old "Not logged in"
    answer misled the in-sandbox agent into thinking auth was broken. Verify
    the brokered identity with a live self-service call instead.
    """
    import os

    from cli.client import api_get

    email = os.environ.get("AGNES_USER_EMAIL", "unknown")
    try:
        resp = api_get("/api/me/effective-access")
    except Exception as exc:
        typer.echo(f"Email: {email} (from sandbox environment, unverified)")
        typer.echo(f"Server: {get_server_url()}")
        typer.echo("Auth: brokered session identity (chat sandbox) — no local token by design")
        typer.echo(f"Warning: could not verify with the server: {exc}", err=True)
        raise typer.Exit(1) from exc
    if resp.status_code != 200:
        typer.echo(f"Email: {email} (from sandbox environment, unverified)")
        typer.echo(f"Server: {get_server_url()}")
        typer.echo("Auth: brokered session identity (chat sandbox) — no local token by design")
        typer.echo(f"Warning: server verification returned HTTP {resp.status_code}", err=True)
        raise typer.Exit(1)
    payload = resp.json()
    # Still the environment's value: /api/me/effective-access answers is_admin
    # + grants, not an identity, so nothing here confirmed the ADDRESS. Say so
    # — this command exists because the sandbox was misinforming the agent
    # about its own identity, and an unqualified line would be the same fault
    # one level down.
    typer.echo(f"Email: {email} (from sandbox environment)")
    typer.echo(f"Server: {get_server_url()}")
    typer.echo("Auth: brokered session identity (chat sandbox) — per-request credential, no local token")
    if payload.get("is_admin"):
        typer.echo("Admin: yes — read-only admin commands work here; admin mutations need the /admin web UI")
    elif _sandbox_person_is_admin():
        typer.echo(
            "Admin: you are an admin, but this chat acts without your admin rights; "
            "make admin changes yourself in the web app"
        )
    else:
        typer.echo("Admin: no")


def _sandbox_person_is_admin() -> bool:
    from cli.client import api_get

    try:
        resp = api_get("/api/me")
    except Exception:
        return False
    return resp.status_code == 200 and bool(resp.json().get("person_is_admin"))


def _refusal(detail: object) -> tuple[str, str | None]:
    readable = credential_refusal_text(detail) or super_admin_refusal_text(detail)
    if not isinstance(detail, dict):
        return "request_failed", readable
    code = next((v for v in (detail.get("error"), detail.get("code")) if isinstance(v, str) and v), "request_failed")
    message = detail.get("message")
    if readable is None and isinstance(message, str) and message.strip():
        readable = message
    return code, readable or refusal_sentence(code) or (code if code != "request_failed" else None)


def _emit_typed_error(code: str, message: str, *, as_json: bool) -> None:
    """Render a non-auth typed error (the one remaining case: `whoami`'s
    "request_failed" fallback for a non-401 `V2ClientError`, e.g. a 5xx).
    Every CREDENTIAL failure goes through `cli.auth_errors.emit` instead —
    task-9 review I-3: one message set, not two."""
    if as_json:
        import json as _json

        typer.echo(_json.dumps({"error": code, "message": message}))
    else:
        typer.echo(message, err=True)


def super_admins(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show who the super admins are: whom to ask when something needs a super admin."""
    resp = api_get("/api/me/super-admins")
    if resp.status_code != 200:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if body.get("mode") != "on":
        typer.echo("Super admin mode is off on this instance; an admin can do everything.")
        return
    rows = body.get("super_admins") or []
    if not rows:
        typer.echo("No super admins are set up.")
    for row in rows:
        typer.echo(f"{row['name']} <{row['email']}>" if row.get("name") else row["email"])


@auth_app.command()
def whoami(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show current user info (spec §5.5).

    The CLI's identity answer IS the server's answer: `GET /api/me` is
    consulted first, and a REACHABLE server's refusal (a missing, expired,
    revoked, or structurally-rejected credential) is reported as-is via the
    typed `not_signed_in` / `credential_expired` / `credential_rejected`
    codes (spec §5.2, task-9 review I-1) and exits non-zero — never papered
    over with a stale local decode (task-7-review C-1). The stored JWT is
    decoded locally ONLY when the server could not be reached at all (a
    connection error or timeout) — labelled "offline (from the cached
    token)" so nothing mistakes it for a live answer, and carrying
    `"source": "cached_token"` under `--json` where the primary path
    carries `"source": "server"`.
    """
    import os

    import httpx

    from cli.v2_client import V2ClientError

    if not get_token() and os.environ.get("AGNES_SESSION_ID"):
        _whoami_sandbox()
        return

    from cli.config import base_token

    token = base_token(get_token())
    body: dict | None = None
    try:
        body = _fetch_me()
    except AuthError as exc:
        # `_fetch_me` raises `NotSignedIn` directly when there is no local
        # token, and `cli.v2_client`'s `_raise_for_status` raises the typed
        # class for every 401 a REACHABLE server sends back — the SAME
        # renderer every typed-error command uses (spec §5.8, one message
        # set per task-9 review I-3).
        emit(exc, as_json=as_json)
    except V2ClientError as exc:
        # Some OTHER non-2xx status (a 5xx, a non-auth 4xx) — report its
        # verdict, never the stale local decode below.
        _emit_typed_error("request_failed", str(exc), as_json=as_json)
        raise typer.Exit(1) from exc
    except httpx.TransportError:
        # Genuinely unreachable (connection refused, DNS failure, timeout) —
        # the only case the offline fallback below is for.
        body = None

    from cli.profile import active_profile

    profile_name = active_profile()
    if body is not None:
        from cli.token_status import format_status_line

        payload = dict(body)
        payload["source"] = "server"
        payload["profile"] = profile_name
        if as_json:
            import json as _json

            typer.echo(_json.dumps(payload, indent=2, default=str))
            return
        typer.echo(f"Name: {body.get('name') or 'unknown'}")
        typer.echo(f"Email: {body.get('email') or 'unknown'}")
        web_url = (body.get("instance") or {}).get("web_url") or get_server_url()
        typer.echo(f"Instance: {web_url}")
        typer.echo(f"Profile: {profile_name}")
        typer.echo(f"Token: {format_status_line(token)}")
        identity = body.get("external_identity")
        if identity is not None:
            if identity.get("linked"):
                typer.echo(f"Linked identity: {identity['subject']} ({_identity_realm(identity)})")
            else:
                typer.echo("Linked identity: none")
        return

    # Offline fallback: decode the stored JWT locally so `whoami` stays
    # useful without a live connection, clearly labelled as such.
    import jwt

    try:
        payload = jwt.decode(token, options={"verify_signature": False})
        from cli.token_status import format_status_line

        identity = _fetch_external_identity()
        if as_json:
            import json as _json

            typer.echo(
                _json.dumps(
                    {
                        "email": payload.get("email"),
                        "server": get_server_url(),
                        "token": format_status_line(token),
                        "external_identity": identity,
                        "source": "cached_token",
                        "profile": profile_name,
                    },
                    indent=2,
                    default=str,
                )
            )
            return
        typer.echo("Offline (from the cached token):")
        typer.echo(f"Email: {payload.get('email') or 'unknown'}")
        typer.echo(f"Server: {get_server_url()}")
        typer.echo(f"Profile: {profile_name}")
        typer.echo(f"Token: {format_status_line(token)}")
        if identity is not None:
            if identity.get("linked"):
                typer.echo(f"Linked identity: {identity['subject']} ({_identity_realm(identity)})")
            else:
                typer.echo("Linked identity: none")
    except (jwt.exceptions.PyJWTError, ValueError) as err:
        typer.echo("Invalid token. Run: agnes auth login")
        raise typer.Exit(1) from err


def _auth_status_payload() -> dict:
    """The local + server view of this machine's sign-in state (spec §5.8).

    No token at all: `signed_in: False`, everything else `None` — a purely
    local read, no HTTP call.

    A token exists: whether it answers `signed_in: True` depends on what a
    live server says, when one is reachable. A REACHABLE server's 401
    (`_fetch_me` raising `cli.auth_errors.AuthError`) means the credential
    itself no longer works, so this reports `signed_in: False` — a rejected
    token is not usefully "signed in" — while still surfacing the local
    `expires_at` (it may explain WHY the server rejected it). An
    UNREACHABLE server (timeout, DNS failure, connection refused — anything
    else `_fetch_me` can raise) leaves `signed_in: True`: a locally-present
    token is not downgraded to "signed out" by a network problem alone, but
    `credential` / `account_id` / `instance_id` stay `None` rather than a
    guess. `credential` / `account_id` / `instance_id` come from
    `GET /api/me` when it succeeds; `expires_at` is always the LOCAL JWT
    `exp` claim (`cli.token_status`, the same decode-without-verify
    `whoami`'s offline fallback and the proactive-renewal nudge already
    use — the server has no separate "expires_at" field on `/api/me` to
    prefer).
    """
    from cli.config import base_token
    from cli.token_status import decode_expiry

    token = base_token(get_token())
    if not token:
        return {
            "signed_in": False,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": None,
            "verified": None,
        }

    expires_at = decode_expiry(token)
    expires_at_iso = expires_at.isoformat() if expires_at else None

    try:
        body = _fetch_me()
    except AuthError:
        # The server reached a verdict: this credential no longer works.
        return {
            "signed_in": False,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": expires_at_iso,
            "verified": False,
        }
    except Exception:
        # Unreachable (timeout, DNS failure, connection refused) or some
        # other non-auth failure — a locally-present token still counts as
        # "signed in"; never guess the fields we could not confirm.
        return {
            "signed_in": True,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": expires_at_iso,
            "verified": None,
        }

    return {
        "signed_in": True,
        "credential": body.get("credential"),
        "account_id": body.get("account_id"),
        "instance_id": (body.get("instance") or {}).get("id"),
        "expires_at": expires_at_iso,
        "conversations": body.get("conversations"),
        "verified": True,
    }


@auth_app.command("status")
def auth_status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Whether this machine is signed in, as which account, until when.

    Unlike `whoami`, a server that cannot be reached or rejects the stored
    credential is NOT an error here — `status` reports the state, including
    "signed out", with exit code 0 either way (spec §5.8). Reach for
    `whoami` when you need the full identity payload (name, features,
    journey) or want a non-zero exit on a rejected credential.
    """
    from cli.profile import active_profile

    from cli.config import elevation_status

    payload = {
        **_auth_status_payload(),
        "profile": active_profile(),
        "server": resolve_server_url(None),
        "elevation": elevation_status(),
    }
    if as_json:
        import json as _json

        typer.echo(_json.dumps(payload, indent=2, default=str))
        return
    typer.echo(f"Profile   : {payload['profile']} ({get_server_url()})")
    if not payload["signed_in"]:
        from cli.token_status import service_account_renewal_hint, service_account_slug

        try:
            sa_slug = service_account_slug(get_token())
        except Exception:
            sa_slug = None
        if sa_slug:
            typer.echo(f"Signed in: no   ({service_account_renewal_hint(sa_slug)})")
        else:
            typer.echo("Signed in: no   (run: agnes auth login)")
        return
    if payload.get("verified") is None:
        typer.echo("Signed in : yes (stored token, not verified: the server could not be reached)")
    else:
        typer.echo(f"Signed in : yes ({payload['credential'] or 'unknown'})")
    typer.echo(f"Account   : {payload['account_id'] or 'unknown'}")
    typer.echo(f"Instance  : {payload['instance_id'] or 'unknown'}")
    typer.echo(f"Expires   : {payload['expires_at'] or 'never'}")
    elevation = payload.get("elevation")
    if elevation and elevation.get("active"):
        typer.echo(f"Elevated  : until {_local_time(elevation['expires_at'])} (agnes auth elevate --drop ends it)")


def _local_time(iso: str) -> str:
    from datetime import datetime

    try:
        moment = datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return iso
    if moment.date() == datetime.now().astimezone().date():
        return moment.strftime("%H:%M %Z").strip()
    return moment.strftime("%Y-%m-%d %H:%M %Z").strip()


def _end_elevation() -> bool:
    from cli.client import revoke_token
    from cli.config import _read_token_file, _token_server, clear_elevation

    server = _token_server(_read_token_file() or {})
    record = clear_elevation()
    token = (record or {}).get("token")
    if token:
        revoke_token(str(token), server=server)
    return record is not None


def _refusal_code(resp) -> str | None:
    detail = error_detail_object(resp)
    code = detail.get("code") if isinstance(detail, dict) else None
    return code if isinstance(code, str) and code.startswith("elevation_") else None


def _confirm_elevation_in_browser(minutes: int, *, no_browser: bool, as_json: bool) -> dict:
    import contextlib
    import sys

    from cli.lib.loopback import capture_code_via_browser

    try:
        with contextlib.redirect_stdout(sys.stderr):
            print(f"Approve {minutes} minutes of full admin access in your browser.")
            captured = capture_code_via_browser(
                get_server_url(), open_browser=not no_browser, extra_params={"elevate": minutes}
            )
    except Exception as exc:
        _emit_typed_error("elevation_not_confirmed", f"Elevation not approved: {exc}", as_json=as_json)
        raise typer.Exit(1) from exc
    return {"code": captured.code, "code_verifier": captured.code_verifier}


def _elevation_too_long(expires_at: str, minutes: int) -> bool:
    from datetime import UTC, datetime, timedelta

    try:
        expiry = datetime.fromisoformat(expires_at)
    except ValueError:
        return True
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    return expiry > datetime.now(UTC) + timedelta(minutes=minutes + 2)


@auth_app.command("elevate")
def elevate(
    minutes: int = typer.Option(
        DEFAULT_ELEVATION_MINUTES,
        "--minutes",
        min=MIN_ELEVATION_MINUTES,
        max=MAX_ELEVATION_MINUTES,
        help="How long the elevation lasts, 5 to 1440 minutes.",
    ),
    drop: bool = typer.Option(False, "--drop", help="End the elevation now and revoke its token."),
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Print the approval link instead of opening a browser."
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Use your full admin access from the CLI for a limited time.

    For admins. The sign-in that agnes auth login stores reads data like an
    analyst, so an admin-only action, such as exporting someone else's
    artifact, is refused with 403. This adds a short-lived token with your
    full access, one hour by default, and the CLI uses it until it expires,
    then goes back to your normal sign-in on its own. Most servers ask you to
    approve it in the browser first: the command opens the page, prints its
    link, and waits. The server checks that you are an admin and records
    every elevation in the audit log. A chat or agent sandbox and a Claude
    connector cannot elevate. --drop ends it early.
    """
    import json as _json
    import os

    from cli.client import revoke_token
    from cli.config import _with_token_override, elevation_token, save_elevation, signed_in_token

    if drop:
        ended = _end_elevation()
        if as_json:
            typer.echo(_json.dumps({"elevated": False, "ended": ended}))
        else:
            typer.echo("Elevation ended." if ended else "Not elevated.")
        return
    if os.environ.get("AGNES_SESSION_ID"):
        _emit_typed_error(
            "sandbox_credential_not_allowed",
            "A chat or agent sandbox cannot elevate. Ask the person to do it in the web UI.",
            as_json=as_json,
        )
        raise typer.Exit(1)
    base = signed_in_token()
    if not base:
        _emit_typed_error("not_signed_in", "Not signed in. Run: agnes auth login", as_json=as_json)
        raise typer.Exit(1)
    with _with_token_override(base):
        resp = api_post("/cli/auth/rescope-surface", json={"ttl_minutes": minutes})
        if resp.status_code == 403 and _refusal_code(resp) == "elevation_needs_browser":
            confirmation = _confirm_elevation_in_browser(minutes, no_browser=no_browser, as_json=as_json)
            resp = api_post("/cli/auth/rescope-surface", json={"ttl_minutes": minutes, **confirmation})
    if resp.status_code != 200:
        refusal = _refusal_code(resp)
        if refusal:
            message = f"Elevation refused: {error_detail(resp)}"
            code = refusal
        elif resp.status_code == 403:
            message = f"Elevation refused: only an admin can elevate ({error_detail(resp)})."
            code = "elevation_refused"
        else:
            message = f"Elevation failed: {error_detail(resp)}"
            code = "request_failed"
        _emit_typed_error(code, message, as_json=as_json)
        raise typer.Exit(1)
    body = resp.json()
    expires_at = str(body.get("expires_at") or "")
    if not body.get("token_id") or _elevation_too_long(expires_at, minutes):
        revoked = revoke_token(body["token"])
        _emit_typed_error(
            "elevation_unsupported",
            "Elevation refused: this server does not support a time-limited elevation and issued a longer "
            f"token (until {_local_time(expires_at) or 'never'}), which was "
            + ("revoked." if revoked else "not revoked: revoke it on your profile page.")
            + " Use a browser session for admin work on this server.",
            as_json=as_json,
        )
        raise typer.Exit(1)
    previous = elevation_token()
    if not save_elevation(body["token"], expires_at, body.get("token_id"), for_sign_in=base):
        revoke_token(body["token"])
        _emit_typed_error(
            "sign_in_changed",
            "Elevation not saved: the CLI sign-in changed while you were approving it, so the new elevation was "
            "revoked. Run agnes auth elevate again.",
            as_json=as_json,
        )
        raise typer.Exit(1)
    if previous and previous != body["token"]:
        revoke_token(previous)
    if as_json:
        typer.echo(_json.dumps({"elevated": True, "expires_at": body.get("expires_at")}))
        return
    until = _local_time(expires_at)
    typer.echo(f"Elevated: full admin access until {until}.")
    typer.echo("After that the CLI uses your normal sign-in again. End it early: agnes auth elevate --drop")


@auth_app.command("set-name")
def set_name(
    name: str = typer.Argument(..., help="New display name (up to 120 characters)."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Change your own display name.

    The display name is what other people see next to your work. Your email
    address does not change. Signing in again does not undo it.
    """
    resp = api_patch("/api/me/display-name", json={"name": name})
    if resp.status_code != 200:
        _emit_typed_error("request_failed", f"Failed: {error_detail(resp)}", as_json=as_json)
        raise typer.Exit(1)
    saved = resp.json().get("name") or name.strip()
    if as_json:
        import json as _json

        typer.echo(_json.dumps({"name": saved}))
    else:
        typer.echo(f"Display name set to: {saved}")


@auth_app.command("sharepoint-refresh")
def sharepoint_refresh(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Refresh which SharePoint documents you can read, now.

    Your access to SharePoint documents follows your groups in Microsoft Entra ID.
    After you are added to or removed from a group, run this instead of waiting for
    the next scheduled update. Works once a minute.
    """
    resp = api_post("/api/me/sharepoint-access/membership-refresh")
    if resp.status_code != 202:
        detail = error_detail_object(resp)
        code, server_message = _refusal(detail)
        if resp.status_code == 429 and isinstance(detail, dict):
            message = f"Refreshed a moment ago. Try again in {detail.get('retry_after_seconds')} s."
        elif code == "no_linked_entra_identity":
            message = "Your account has no linked Microsoft Entra ID sign-in, so there is nothing to refresh."
        elif code == "document_read_model_off":
            message = "SharePoint documents on this instance are not filtered per person; nothing to refresh."
        elif code == "no_sharepoint_connection_for_tenant":
            message = (
                "No SharePoint connection on this instance covers your Microsoft Entra ID tenant; nothing to refresh."
            )
        else:
            message = server_message or f"Failed: {error_detail(resp)}"
        _emit_typed_error(code, message, as_json=as_json)
        raise typer.Exit(1)
    if as_json:
        import json as _json

        typer.echo(_json.dumps(resp.json()))
    else:
        typer.echo("Refresh started. Your SharePoint documents follow your groups within a minute.")


@auth_app.command("import-token")
def import_token(
    token: str = typer.Option(
        None,
        "--token",
        help="JWT / Personal Access Token to import; asked for without echo when omitted",
    ),
    server: str = typer.Option(
        None,
        "--server",
        help="Server URL (defaults to ~/.config/agnes/config.yaml or $AGNES_SERVER)",
    ),
    email: str = typer.Option(
        None,
        "--email",
        help="Override email (used only if the JWT lacks an 'email' claim)",
    ),
    skip_verify: bool = typer.Option(
        False,
        "--skip-verify",
        help="Skip the server-side verification step (offline import)",
    ),
):
    """Import a personal access token.

    Decodes the JWT locally to extract the email claim, verifies it
    against the server, and writes it to ~/.config/agnes/token.json using the
    canonical format so subsequent `agnes auth whoami` / `agnes pull` calls
    authenticate cleanly. Without --token the token is asked for and not
    echoed, which keeps it out of the shell history.

    Example:

        agnes auth import-token --server https://agnes.example.com
    """
    import os

    import jwt as pyjwt

    if os.environ.get("AGNES_SESSION_ID"):
        _emit_typed_error(
            "sandbox_credential_not_allowed",
            "agnes auth import-token is not used in a chat sandbox: the chat signs the CLI in for you, "
            "and no token is needed.",
            as_json=False,
        )
        raise typer.Exit(1)

    if not token:
        token = typer.prompt("Token", hide_input=True).strip()
    if not token:
        typer.echo("No token given.", err=True)
        raise typer.Exit(1)

    resolved_email = email
    try:
        payload = pyjwt.decode(token, options={"verify_signature": False})
        resolved_email = resolved_email or payload.get("email")
    except Exception as e:
        typer.echo(f"Could not decode token as JWT: {e}", err=True)
        raise typer.Exit(1) from e

    if server:
        os.environ["AGNES_SERVER"] = server
    else:
        cfg = load_config()
        if not os.environ.get("AGNES_SERVER") and not cfg.get("server"):
            typer.echo(
                "No server configured. Pass --server https://<host> or set "
                "AGNES_SERVER, or seed ~/.config/agnes/config.yaml first.",
                err=True,
            )
            raise typer.Exit(1)

    # 3) Server-side verification. The server has no dedicated /auth/me — we
    #    use /api/catalog/tables which is the lightest endpoint that every
    #    authenticated user can call and also exercises the PAT validation
    #    path (revocation, expiry, token_hash match).
    #
    #    Only a definitive rejection (401) aborts. A transient inability to
    #    verify — the server unreachably slow (read timeout) or returning a 5xx
    #    from an overloaded endpoint — must NOT fail a token that already decoded
    #    locally: that turned a slow verify into a failed install. Those cases
    #    warn and proceed, exactly as --skip-verify would.
    verify_url = server or get_server_url()
    if not skip_verify:
        headers = {"Authorization": f"Bearer {token}"}
        resp = None
        try:
            timeout_s = _resolve_verify_timeout(os.environ.get("AGNES_VERIFY_TIMEOUT"))
            with httpx.Client(base_url=verify_url, headers=headers, timeout=timeout_s) as client:
                resp = client.get("/api/catalog/tables")
        except httpx.ConnectError as e:
            # Genuinely unreachable (bad URL / server down) — it can't be used.
            typer.echo(f"Could not reach server {verify_url}: {e}", err=True)
            raise typer.Exit(1) from e
        except httpx.TransportError as e:
            # Reachable but the call didn't complete (e.g. read timeout).
            _warn_verify_unavailable(verify_url, f"request failed: {e}")
        except Exception as e:
            typer.echo(f"Could not reach server {verify_url}: {e}", err=True)
            raise typer.Exit(1) from e

        if resp is not None:
            # A moved server answers 3xx here; `httpx.Client` without
            # `follow_redirects` returns it verbatim, and the checks below
            # read it as neither a rejection nor a fault, so login "verified"
            # against a server it never reached. (Devin Review on #1266.)
            if is_redirect(resp.status_code):
                typer.echo(
                    moved_server_message(resp.status_code, resp.headers.get("Location", ""), verify_url), err=True
                )
                raise typer.Exit(1)
            if resp.status_code == 401:
                detail = "unauthorized"
                try:
                    detail = resp.json().get("detail", detail)
                except Exception:
                    pass
                typer.echo(f"Token rejected by server ({verify_url}): {detail}", err=True)
                raise typer.Exit(1)
            if resp.status_code >= 500:
                # Transient server fault (e.g. 503 from an overloaded endpoint) —
                # not a token problem, and the token was not rejected.
                _warn_verify_unavailable(verify_url, f"HTTP {resp.status_code}")
        # 4) Fallback claim lookup via a response the server might include.
        #    /api/catalog/tables doesn't return user info, but other JWT
        #    issuers might later gain an /auth/me. For now, we rely on JWT
        #    claims + the CLI overrides.

    # 5) Refuse to write a partial record if the email claim is missing.
    if not resolved_email:
        typer.echo(
            "Token is missing the 'email' claim. Re-issue the token or pass --email explicitly.",
            err=True,
        )
        raise typer.Exit(1)

    # 6) Persist in the canonical on-disk format used by cli/config.py.
    save_token(token, resolved_email, server=server)
    typer.echo(f"Imported token for {resolved_email}.")


@auth_app.command("refresh-groups")
def refresh_groups(
    json_out: bool = typer.Option(False, "--json", help="Print raw JSON."),
):
    """Re-sync your Google Workspace group memberships with the server.

    The Agnes server's snapshot of your Workspace group membership refreshes
    automatically on browser sign-in. If you've been added to a new group
    since your last dashboard login and you're working entirely via the CLI,
    your access (RBAC, marketplace plugin visibility, table grants) won't
    reflect that new group until the snapshot refreshes. This command
    triggers that refresh against the live Admin SDK without requiring a
    browser round-trip.

    Use it when a teammate added you to a group / granted you access and
    you don't see the new plugins / tables yet — instead of signing out and
    back in on the dashboard.
    """
    token = get_token()
    if not token:
        emit(NotSignedIn(), as_json=json_out)

    server = get_server_url().rstrip("/")
    try:
        with httpx.Client(
            base_url=server,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30.0,
        ) as client:
            resp = client.post("/auth/refresh-groups")
    except Exception as e:
        _emit_typed_error("server_unreachable", f"Could not reach server {server}: {e}", as_json=json_out)
        raise typer.Exit(1) from e

    if is_redirect(resp.status_code):
        location = resp.headers.get("Location", "")
        moved_code, _ = classify_redirect(location, server)
        _emit_typed_error(moved_code, moved_server_message(resp.status_code, location, server), as_json=json_out)
        raise typer.Exit(1)
    if resp.status_code != 200:
        code, server_message = _refusal(error_detail_object(resp))
        message = server_message or error_detail(resp)
        if json_out:
            _emit_typed_error(code, message, as_json=True)
        else:
            typer.echo(f"Refresh failed (HTTP {resp.status_code}): {message}", err=True)
        raise typer.Exit(1)

    data = resp.json()

    if json_out:
        import json

        typer.echo(json.dumps(data, indent=2))
        return

    if data.get("denied"):
        typer.echo(
            "Refresh denied: your Workspace groups don't match the "
            "configured group prefix on this Agnes instance — no access "
            "applied. Ask your Agnes admin if you should be a member of an "
            "allow-listed group.",
            err=True,
        )
        raise typer.Exit(2)
    if data.get("soft_failed"):
        typer.echo(
            "Refresh soft-failed: the server could not fetch your "
            "Workspace groups (transient Admin SDK error or empty result). "
            "Your previous group snapshot is unchanged."
        )
        return

    added = data.get("added") or []
    removed = data.get("removed") or []
    current = data.get("current") or []

    if not added and not removed:
        typer.echo(f"Groups already up to date — currently in {len(current)} group(s):")
    else:
        if added:
            typer.echo(f"Added {len(added)} group(s):")
            for g in added:
                typer.echo(f"  + {g}")
        if removed:
            typer.echo(f"Removed {len(removed)} group(s):")
            for g in removed:
                typer.echo(f"  - {g}")
        typer.echo(f"\nNow in {len(current)} group(s):")
    for g in current:
        typer.echo(f"  • {g}")


from cli.commands.tokens import token_app

auth_app.add_typer(token_app, name="token")
