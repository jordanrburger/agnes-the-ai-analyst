"""Auth commands — agnes login, agnes logout, agnes whoami, agnes auth status,
agnes auth import-token."""

import socket

import httpx
import typer

from cli.auth_errors import AuthError, NotSignedIn, emit
from cli.client import api_post
from cli.config import (
    clear_token,
    get_server_url,
    get_token,
    load_config,
    resolve_server_url,
    save_config,
    save_token,
)
from cli.server_moved import is_redirect, moved_server_message
from src.auth_error_literals import MISSING_AUTH_HEADER_DETAIL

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


def _manual_token_hint() -> None:
    """Print the fallback path when the browser flow can't be used."""
    server = get_server_url().rstrip("/")
    typer.echo(
        "\nManual fallback — create a token in your browser, then import it:\n"
        f"  1. Open {server}/me/profile#tokens\n"
        "  2. Click 'Create token', name it (e.g. 'cli'), copy it\n"
        "  3. agnes auth import-token --token <paste-token>",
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
        save_token(data["access_token"], data["email"])
        typer.echo(f"Logged in as {data['email']}")
        return
    try:
        detail = resp.json().get("detail", resp.text)
    except Exception:
        detail = resp.text
    if resp.status_code == 401 and "external authentication" in str(detail).lower():
        typer.echo(
            "This account has no password — it signs in via Google / magic link. "
            "Run `agnes auth login` (without --password) to use the browser flow.",
            err=True,
        )
    else:
        typer.echo(f"Login failed: {detail}", err=True)
    raise typer.Exit(1)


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
    """
    server_url = _require_server(server)

    if password:
        try:
            _login_with_password()
        except typer.Exit:
            raise
        except Exception as e:
            typer.echo(f"Connection error: {e}", err=True)
            raise typer.Exit(1)
        _persist_server(server, server_url)
        return

    from cli.lib.loopback import capture_code_via_browser

    token_name = f"Agnes CLI ({socket.gethostname()})"[:80]

    if not no_browser:
        # Deliberately NOT echoing a bare `{server_url}/cli/auth/start` here.
        # That form is missing the loopback `port` and `state`, so a user who
        # copied it because no browser appeared would land on a page that
        # cannot hand the code back. `capture_code_via_browser` prints the
        # real, complete URL for every run — that is the one to paste.
        typer.echo("Sign in and approve the request — waiting for it to complete.")

    try:
        code = capture_code_via_browser(server_url, open_browser=not no_browser)
    except TimeoutError as e:
        typer.echo(f"Login timed out: {e}", err=True)
        _manual_token_hint()
        raise typer.Exit(1)
    except Exception as e:
        typer.echo(f"Browser login failed: {e}", err=True)
        _manual_token_hint()
        raise typer.Exit(1)

    try:
        resp = api_post("/cli/auth/exchange", json={"code": code, "name": token_name})
    except Exception as e:
        typer.echo(f"Connection error: {e}", err=True)
        raise typer.Exit(1)

    if resp.status_code == 404:
        typer.echo(
            "This server doesn't support browser login yet (needs a newer Agnes server).",
            err=True,
        )
        _manual_token_hint()
        raise typer.Exit(1)
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
        except Exception:
            detail = resp.text
        typer.echo(f"Login failed: {detail}", err=True)
        raise typer.Exit(1)

    data = resp.json()
    save_token(data["token"], data["email"])
    _persist_server(server, server_url)
    expires = data.get("expires_at") or "never"
    typer.echo(f"Logged in as {data['email']} (token valid until {expires}).")


def _revoke_server_token() -> bool:
    """Best-effort server-side revocation of the CLI's OWN stored token.

    Every token this CLI ever stores (browser loopback login, `--password`
    login, `import-token`) is minted through `app.api.tokens.mint_pat`
    (`app/api/tokens.py`), so its JWT `jti` claim IS the PAT row id
    (`token_id=token_id` — same identifier `DELETE /auth/tokens/{token_id}`
    revokes). Decoding it locally (no signature verification needed — we
    only need the claim, and the signing secret never leaves the server) is
    enough to find "our own" token without listing every token the account
    owns.

    Returns ``True`` only on a confirmed 204 revocation. ``False`` for every
    other outcome — no token, an undecodable token, a 404 (already revoked,
    or predates PATs), or an unreachable server — so `logout` can report
    what actually happened server-side instead of assuming success.
    Clearing the LOCAL token file is `logout`'s job either way: a failed
    server-side revoke must never block the local sign-out.
    """
    token = get_token()
    if not token:
        return False
    try:
        import jwt as pyjwt

        claims = pyjwt.decode(token, options={"verify_signature": False})
        token_id = claims.get("jti")
    except Exception:
        return False
    if not token_id:
        return False
    try:
        from cli.client import api_delete

        resp = api_delete(f"/auth/tokens/{token_id}")
    except Exception:
        return False
    return resp.status_code == 204


@auth_app.command()
def logout(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Clear stored token, and best-effort revoke it on the server.

    The LOCAL token file is always cleared — that is what makes this
    machine "signed out". The server-side revoke (`_revoke_server_token`)
    is best-effort on top of that: it only succeeds when the stored
    credential is a PAT this server still recognizes, so its failure never
    blocks the local sign-out, only changes what is reported.
    """
    revoked = _revoke_server_token()
    clear_token()
    if as_json:
        import json as _json

        typer.echo(_json.dumps({"signed_out": True, "server_token_revoked": revoked}, indent=2))
        return
    typer.echo("Logged out.")
    if revoked:
        typer.echo("Server-side token revoked.")
    else:
        typer.echo(
            "Note: could not confirm server-side token revocation "
            "(no token, unreachable server, or already revoked) — "
            "the token may still work until it expires.",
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
        raise typer.Exit(1)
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
    else:
        typer.echo("Admin: no")


def _classify_401(exc) -> tuple[str, str]:
    """Map a `GET /api/me` 401/403 to one of the two CLI-wide typed codes
    (spec §5.2 vocabulary: `not_signed_in` / `credential_expired`) so a
    caller (the desktop, a script) reacts to one code instead of parsing
    prose. `not_signed_in` only when the server itself says no credential
    arrived at all (`MISSING_AUTH_HEADER_DETAIL` — the SAME constant
    `app/auth/dependencies.py` raises with, imported from
    `src/auth_error_literals.py` so this and the server-side literal cannot
    drift apart); a token WAS sent here (the `get_token()` gate above
    already refused an empty one), so every other rejection — revoked,
    expired, wrong account/instance, unrecognized — is `credential_expired`:
    the caller had a credential and it no longer works, fixed the same way
    either way (sign in again).

    Kept alongside `cli.auth_errors.classify_401` (which `cli/v2_client.py`
    now raises directly for every 401 it sees) for the handful of call
    sites — this whoami() path included — that catch a plain
    `V2ClientError` constructed directly (e.g. in tests) rather than one
    routed through `_raise_for_status`. Both read the exact same literal, so
    the two codepaths cannot classify the same body two different ways.
    """
    detail = exc.body.get("detail") if isinstance(exc.body, dict) else None
    if detail == MISSING_AUTH_HEADER_DETAIL:
        return "not_signed_in", "Not signed in. Run: agnes login"
    return "credential_expired", "Your Agnes credential is no longer valid. Run: agnes login"


def _emit_typed_error(code: str, message: str, *, as_json: bool) -> None:
    if as_json:
        import json as _json

        typer.echo(_json.dumps({"error": code, "message": message}))
    else:
        typer.echo(message, err=True)


@auth_app.command()
def whoami(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")):
    """Show current user info (spec §5.5).

    The CLI's identity answer IS the server's answer: `GET /api/me` is
    consulted first, and a REACHABLE server's refusal (401/403 — a revoked,
    expired, or wrong-instance credential) is reported as-is via the typed
    `not_signed_in` / `credential_expired` codes (spec §5.2) and exits
    non-zero — never papered over with a stale local decode (task-7-review
    C-1). The stored JWT is decoded locally ONLY when the server could not
    be reached at all (a connection error or timeout) — labelled
    "offline (from the cached token)" so nothing mistakes it for a live
    answer, and carrying `"source": "cached_token"` under `--json` where the
    primary path carries `"source": "server"`.
    """
    import os

    import httpx

    from cli.v2_client import V2ClientError

    token = get_token()
    if not token:
        if os.environ.get("AGNES_SESSION_ID"):
            _whoami_sandbox()
            return
        typer.echo("Not logged in. Run: agnes login")
        raise typer.Exit(1)

    body: dict | None = None
    try:
        body = _fetch_me()
    except AuthError as exc:
        # `_fetch_me` (or `cli.v2_client`'s `_raise_for_status`, via
        # `api_get_json`) already classified this — a REACHABLE server's
        # 401, or a locally-detected missing token. Same renderer every
        # typed-error command uses (spec §5.8).
        emit(exc, as_json=as_json)
    except V2ClientError as exc:
        # A REACHABLE server rejected the credential in some OTHER shape
        # (kept for callers that construct `V2ClientError` directly — see
        # `_classify_401`'s docstring) — report its verdict, never the stale
        # local decode below.
        if exc.status_code in (401, 403):
            code, message = _classify_401(exc)
            _emit_typed_error(code, message, as_json=as_json)
            raise typer.Exit(1)
        _emit_typed_error("request_failed", str(exc), as_json=as_json)
        raise typer.Exit(1)
    except httpx.TransportError:
        # Genuinely unreachable (connection refused, DNS failure, timeout) —
        # the only case the offline fallback below is for.
        body = None

    if body is not None:
        from cli.token_status import format_status_line

        payload = dict(body)
        payload["source"] = "server"
        if as_json:
            import json as _json

            typer.echo(_json.dumps(payload, indent=2, default=str))
            return
        typer.echo(f"Name: {body.get('name') or 'unknown'}")
        typer.echo(f"Email: {body.get('email') or 'unknown'}")
        web_url = (body.get("instance") or {}).get("web_url") or get_server_url()
        typer.echo(f"Instance: {web_url}")
        typer.echo(f"Token: {format_status_line(token)}")
        identity = body.get("external_identity")
        if identity is not None:
            if identity.get("linked"):
                typer.echo(f"Linked identity: {identity['subject']} (Entra tenant {identity['tenant_id']})")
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
                    },
                    indent=2,
                    default=str,
                )
            )
            return
        typer.echo("Offline (from the cached token):")
        typer.echo(f"Email: {payload.get('email') or 'unknown'}")
        typer.echo(f"Server: {get_server_url()}")
        typer.echo(f"Token: {format_status_line(token)}")
        if identity is not None:
            if identity.get("linked"):
                typer.echo(f"Linked identity: {identity['subject']} (Entra tenant {identity['tenant_id']})")
            else:
                typer.echo("Linked identity: none")
    except (jwt.exceptions.PyJWTError, ValueError):
        typer.echo("Invalid token. Run: agnes login")
        raise typer.Exit(1)


def _auth_status_payload() -> dict:
    """The local + server view of this machine's sign-in state (spec §5.8).

    No token at all: `signed_in: False`, everything else `None` — a purely
    local read, no HTTP call.

    A token exists: `signed_in: True` (a stored token IS this machine's
    sign-in state, even before we know whether the server still honors it —
    matching the desktop's "Sign in to Agnes" screen, which distinguishes
    "no credential" from "credential rejected" via the SEPARATE typed-error
    codes any other command surfaces, not via this field). `credential` /
    `account_id` / `instance_id` come from `GET /api/me` when it succeeds;
    `expires_at` is always the LOCAL JWT `exp` claim (`cli.token_status`,
    the same decode-without-verify `whoami`'s offline fallback and the
    proactive-renewal nudge already use — the server has no separate
    "expires_at" field on `/api/me` to prefer). A server that cannot be
    reached (`_fetch_me` raising anything other than a definitive rejection)
    still yields `signed_in: True` — a locally-present token is not
    downgraded to "signed out" by a network problem — but `credential` /
    `account_id` / `instance_id` stay `None` rather than a guess.
    """
    from cli.token_status import decode_expiry

    token = get_token()
    if not token:
        return {
            "signed_in": False,
            "credential": None,
            "account_id": None,
            "instance_id": None,
            "expires_at": None,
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
        }

    return {
        "signed_in": True,
        "credential": body.get("credential"),
        "account_id": body.get("account_id"),
        "instance_id": (body.get("instance") or {}).get("id"),
        "expires_at": expires_at_iso,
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
    payload = _auth_status_payload()
    if as_json:
        import json as _json

        typer.echo(_json.dumps(payload, indent=2, default=str))
        return
    if not payload["signed_in"]:
        typer.echo("Signed in: no   (run: agnes auth login)")
        return
    typer.echo(f"Signed in : yes ({payload['credential'] or 'unknown'})")
    typer.echo(f"Account   : {payload['account_id'] or 'unknown'}")
    typer.echo(f"Instance  : {payload['instance_id'] or 'unknown'}")
    typer.echo(f"Expires   : {payload['expires_at'] or 'never'}")


@auth_app.command("import-token")
def import_token(
    token: str = typer.Option(..., "--token", help="JWT / Personal Access Token to import"),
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
    """Import a personal access token non-interactively.

    Decodes the JWT locally to extract the email claim, verifies it
    against the server, and writes it to ~/.config/agnes/token.json using the
    canonical format so subsequent `agnes auth whoami` / `agnes pull` calls
    authenticate cleanly.

    Example:

        agnes auth import-token --token "$AGNES_PAT"
        agnes auth import-token --token "$AGNES_PAT" --server https://agnes.example.com
    """
    import os

    import jwt as pyjwt

    # 1) Seed server URL so the verify call below uses the right base URL.
    if server:
        save_config({"server": server})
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

    # 2) Decode JWT without signature verification — we only need the claims.
    resolved_email = email
    try:
        payload = pyjwt.decode(token, options={"verify_signature": False})
        resolved_email = resolved_email or payload.get("email")
    except Exception as e:
        typer.echo(f"Could not decode token as JWT: {e}", err=True)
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
    verify_url = get_server_url()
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
            raise typer.Exit(1)
        except httpx.TransportError as e:
            # Reachable but the call didn't complete (e.g. read timeout).
            _warn_verify_unavailable(verify_url, f"request failed: {e}")
        except Exception as e:
            typer.echo(f"Could not reach server {verify_url}: {e}", err=True)
            raise typer.Exit(1)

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
    save_token(token, resolved_email)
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
        typer.echo("Not logged in. Run: agnes login", err=True)
        raise typer.Exit(1)

    server = get_server_url().rstrip("/")
    try:
        with httpx.Client(
            base_url=server,
            headers={"Authorization": f"Bearer {token}"},
            timeout=30.0,
        ) as client:
            resp = client.post("/auth/refresh-groups")
    except Exception as e:
        typer.echo(f"Could not reach server {server}: {e}", err=True)
        raise typer.Exit(1)

    if is_redirect(resp.status_code):
        typer.echo(moved_server_message(resp.status_code, resp.headers.get("Location", ""), server), err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        detail = resp.text
        try:
            detail = resp.json().get("detail", detail)
        except Exception:
            pass
        typer.echo(
            f"Refresh failed (HTTP {resp.status_code}): {detail}",
            err=True,
        )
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
