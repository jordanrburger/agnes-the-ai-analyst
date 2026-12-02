"""Google OAuth provider for FastAPI.

Group memberships are sourced via Application Default Credentials in
``app.auth.group_sync.fetch_user_groups`` (no per-user OAuth scope needed for
that path), so the OAuth flow only handles authentication and returns a
session JWT. Membership writes go through ``app.auth.group_sync.apply_user_groups``,
shared with ``POST /auth/refresh-groups`` so the OAuth-only refresh limitation
is no longer a thing — CLI / PAT-driven users can re-sync without a browser
sign-in.
"""

import asyncio
import os
import logging
from urllib.parse import quote

from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from starlette.concurrency import run_in_threadpool

from app.auth.jwt import create_access_token, SESSION_COOKIE_MAX_AGE_SECONDS
from app.auth._common import login_error_url, safe_next_path
from app.auth.provider_registry import require_provider
from app.instance_config import get_allowed_domains


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/auth/google",
    tags=["auth"],
    dependencies=[Depends(require_provider("google"))],
)

oauth = OAuth()

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")

SIGN_IN_SCOPES = ("openid", "email", "profile")
CLIENT_KWARGS = {"scope": " ".join(SIGN_IN_SCOPES), "code_challenge_method": "S256"}

DATA_SCOPE_REQUESTED_KEY = "google_signin_data_scope"
IDENTITY_ONLY_KEY = "google_signin_identity_only"
DATA_SCOPE_REFUSALS = frozenset({"access_denied", "admin_policy_enforced", "consent_required", "invalid_scope"})


def is_available() -> bool:
    return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)


def startup_warnings() -> list[str]:
    """Operator-facing boot messages, emitted from ``app.main``'s lifespan.

    Silence here means "configured and pinned"; an unconfigured instance says
    nothing at all (Google login is opt-in) — mirrors
    ``app.auth.providers.microsoft.startup_warnings``. Unlike Microsoft,
    Google has no tenant to serve as even a partial identity boundary: with
    ``auth.allowed_domain`` unset, ANY Google account can sign in and
    self-provision an Agnes account. That gap had no boot-time signal until
    now (RBAC review on PR #1569).
    """
    if not is_available():
        return []
    if not get_allowed_domains():
        return [
            "Google sign-in is enabled but auth.allowed_domain is unset. There is no "
            "tenant or other boundary behind Google OAuth — any Google account can sign "
            "in and self-provision an account. Pin auth.allowed_domain to the domains "
            "you own."
        ]
    return []


def _setup_oauth():
    if not is_available():
        return
    oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs=dict(CLIENT_KWARGS),
    )


_setup_oauth()


def _bigquery_passthrough() -> bool:
    from src.source_access.modes import any_bigquery_passthrough

    try:
        return any_bigquery_passthrough()
    except Exception as exc:  # noqa: BLE001
        logger.warning("google sign-in: BigQuery enforcement mode unreadable: %s", type(exc).__name__)
        return False


def _authorize_params() -> dict[str, str]:
    if not _bigquery_passthrough():
        return {}
    from app.auth.providers.google_data_oauth import DATA_SCOPE

    return {
        "scope": " ".join((*SIGN_IN_SCOPES, DATA_SCOPE)),
        "access_type": "offline",
    }


@router.get("/login")
async def google_login(request: Request):
    """Redirect to Google OAuth.

    Honors `?next=<path>` by stashing the sanitized value in the session so the
    callback can redirect there instead of the default /dashboard. The session
    is the right stash — OAuth flow is stateful and the `state` param is
    managed by Authlib.
    """
    if not is_available():
        return RedirectResponse(url=login_error_url("google_not_configured", request.query_params.get("next")))
    next_path = safe_next_path(request.query_params.get("next"), default="")
    if next_path:
        request.session["login_next"] = next_path
    else:
        # Clear any stale value from an earlier aborted attempt.
        request.session.pop("login_next", None)
    redirect_uri = str(request.url_for("google_callback"))
    identity_only = bool(request.session.pop(IDENTITY_ONLY_KEY, False))
    params = {} if identity_only else await run_in_threadpool(_authorize_params)
    if params:
        request.session[DATA_SCOPE_REQUESTED_KEY] = True
    else:
        request.session.pop(DATA_SCOPE_REQUESTED_KEY, None)
    return await oauth.google.authorize_redirect(request, redirect_uri, **params)


def _identity_only_retry(request: Request) -> RedirectResponse | None:
    data_scope_requested = bool(request.session.pop(DATA_SCOPE_REQUESTED_KEY, False))
    error = request.query_params.get("error")
    if not data_scope_requested or error not in DATA_SCOPE_REFUSALS:
        return None
    logger.warning("google sign-in: Google refused the BigQuery scope (%s); retrying with sign-in scopes only", error)
    request.session[IDENTITY_ONLY_KEY] = True
    next_path = request.session.get("login_next")
    url = "/auth/google/login" + (f"?next={quote(next_path, safe='')}" if next_path else "")
    return RedirectResponse(url=url, status_code=302)


@router.get("/callback")
async def google_callback(request: Request):
    """Handle Google OAuth callback."""
    if not is_available():
        return RedirectResponse(url=login_error_url("google_not_configured", request.session.get("login_next")))

    retry = _identity_only_retry(request)
    if retry is not None:
        return retry

    try:
        try:
            token = await oauth.google.authorize_access_token(request)
        except Exception as exc:
            logger.error("Google OAuth token exchange failed: %s", type(exc).__name__)
            return RedirectResponse(url=login_error_url("oauth_failed", request.session.get("login_next")))
        user_info = token.get("userinfo", {})
        email = user_info.get("email", "")
        name = user_info.get("name", "")

        if not email:
            return RedirectResponse(url=login_error_url("no_email", request.session.get("login_next")))

        if user_info.get("email_verified") is not True:
            return RedirectResponse(url=login_error_url("google_email_unverified", request.session.get("login_next")))

        # Domain check
        allowed = get_allowed_domains()
        if allowed:
            # Both sides folded: the allowlist is lower-cased by
            # get_allowed_domains(), and the claim is whatever the IdP sent.
            domain = email.split("@")[-1].lower()
            if domain not in allowed:
                return RedirectResponse(url=login_error_url("domain_not_allowed", request.session.get("login_next")))
            if str(user_info.get("hd") or "").lower() not in allowed:
                return RedirectResponse(url=login_error_url("domain_not_allowed", request.session.get("login_next")))

        # Find or create user, sync Workspace group memberships into
        # user_group_members.
        from src.db import get_system_db
        from src.repositories import use_pg, users_repo
        from app.auth.group_sync import apply_user_groups, fetch_group_answer, sign_in_refusal

        answer = await run_in_threadpool(fetch_group_answer, email)
        if users_repo().get_by_email_ci(email.strip()) is None:
            refusal = sign_in_refusal(answer, None)
            if refusal:
                return RedirectResponse(url=login_error_url(refusal, request.session.get("login_next")))

        # On Postgres the system state lives in PG; opening the system DuckDB
        # here would create a stale ``state/system.duckdb`` (and is a hard error
        # once the invariant is enforced). ``apply_user_groups`` and the repo
        # calls below all route through the factory under ``use_pg()`` and
        # ignore ``conn``, so ``None`` is safe on PG.
        conn = None if use_pg() else get_system_db()
        try:
            from app.auth.provisioning import UserDeactivatedError, ensure_user

            try:
                user = ensure_user(email, name, source="auth.google:first-signin")
            except UserDeactivatedError:
                return RedirectResponse(url=login_error_url("deactivated", request.session.get("login_next")))

            # Sync Workspace groups → user_group_members (source='google_sync').
            # Shared write path with /auth/refresh-groups so post-OAuth-callback
            # refreshes use the same logic. Fail-soft: ``apply_user_groups``
            # never raises; on transient API failure it returns
            # ``soft_failed=True`` and preserves the previous snapshot.
            apply_user_groups(user["id"], email, conn, google_sign_in=True, answer=answer)
            refusal = sign_in_refusal(answer, user["id"])
            if refusal:
                return RedirectResponse(url=login_error_url(refusal, request.session.get("login_next")))
        finally:
            if conn is not None:
                conn.close()

        # Issue JWT — identity-only, authorization derives from
        # user_group_members at request time (see app.auth.access).
        jwt_token = create_access_token(user["id"], user["email"])
        from app.auth.login_audit import audit_login_success

        audit_login_success(user["id"], provider="google", request=request)

        from app.api.source_credentials import capture_sign_in_credential

        await run_in_threadpool(capture_sign_in_credential, user, token)

        # Redirect to the post-login target. Prefer the value stashed by
        # google_login() — re-sanitize defensively in case of session tampering.
        # default=None → safe_next_path resolves to the operator-configured
        # home route (AGNES_HOME_ROUTE / instance.home_route / /dashboard).
        target = await asyncio.to_thread(safe_next_path, request.session.pop("login_next", None), user_id=user["id"])

        # Redirect to target with token in cookie. Secure whenever served over
        # HTTPS (proxy-aware via request scheme + resolved public origin), not
        # only when DOMAIN is set — see app.auth.public_url.cookie_secure.
        from app.auth.public_url import cookie_secure

        use_secure = cookie_secure(request)
        response = RedirectResponse(url=target, status_code=302)
        from app.instance_config import session_cookie_domain

        response.set_cookie(
            key="access_token",
            value=jwt_token,
            httponly=True,
            max_age=SESSION_COOKIE_MAX_AGE_SECONDS,
            samesite="lax",
            secure=use_secure,
            domain=session_cookie_domain(),
        )
        return response

    except Exception:
        logger.exception("Google OAuth callback failed")
        return RedirectResponse(url=login_error_url("oauth_failed", request.session.get("login_next")))
