from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar
from urllib.parse import urlencode

from connectors.mcp.oauth_client import (
    TokenSet,
    build_oauth_http_client,
    exchange_code_for_token,
    refresh_access_token,
)
from src.source_access.refusals import SourceAccessRefusal

GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
DATA_SCOPE = "https://www.googleapis.com/auth/cloud-platform.read-only"
DATA_SCOPES = ("openid", "email", DATA_SCOPE)

logger = logging.getLogger(__name__)

_REVOKE_TIMEOUT_SEC = 10.0

_T = TypeVar("_T")


def google_client_credentials() -> tuple[str, str]:
    client_id = (os.environ.get("GOOGLE_CLIENT_ID") or "").strip()
    client_secret = (os.environ.get("GOOGLE_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret:
        raise SourceAccessRefusal("source_unavailable", hint="Google sign-in is not configured on this instance")
    return client_id, client_secret


def consent_url(*, state: str, redirect_uri: str, code_challenge: str, login_hint: str | None) -> str:
    client_id, _ = google_client_credentials()
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": " ".join(DATA_SCOPES),
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        params["login_hint"] = login_hint
    return f"{GOOGLE_AUTH_ENDPOINT}?{urlencode(params)}"


def _run_sync(factory: Callable[[], Coroutine[Any, Any, _T]]) -> _T:  # noqa: UP047
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(lambda: asyncio.run(factory())).result()


def exchange_code(*, code: str, redirect_uri: str, code_verifier: str) -> TokenSet:
    client_id, client_secret = google_client_credentials()

    async def call() -> TokenSet:
        async with build_oauth_http_client() as client:
            return await exchange_code_for_token(
                token_endpoint=GOOGLE_TOKEN_ENDPOINT,
                client_id=client_id,
                client_secret=client_secret,
                code=code,
                redirect_uri=redirect_uri,
                code_verifier=code_verifier,
                client=client,
            )

    return _run_sync(call)


def refresh(refresh_token: str) -> TokenSet:
    client_id, client_secret = google_client_credentials()

    async def call() -> TokenSet:
        async with build_oauth_http_client() as client:
            return await refresh_access_token(
                token_endpoint=GOOGLE_TOKEN_ENDPOINT,
                client_id=client_id,
                client_secret=client_secret,
                refresh_token=refresh_token,
                client=client,
            )

    return _run_sync(call)


def revoke(token: str) -> bool:

    async def call() -> bool:
        async with build_oauth_http_client(timeout=_REVOKE_TIMEOUT_SEC) as client:
            resp = await client.post(
                GOOGLE_REVOKE_ENDPOINT,
                data={"token": token},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            return resp.status_code == 200

    try:
        ok = _run_sync(call)
    except Exception as exc:  # noqa: BLE001
        logger.warning("google token revoke failed: %s", type(exc).__name__)
        return False
    if not ok:
        logger.warning("google token revoke was not accepted")
    return ok


def id_token_claims(token_set: TokenSet) -> dict:
    if not token_set.id_token:
        raise SourceAccessRefusal(
            "source_unavailable", hint="Google did not return an identity token. Retry connecting."
        )
    client_id, _ = google_client_credentials()
    from google.auth.transport.requests import Request
    from google.oauth2 import id_token as google_id_token

    try:
        claims: dict[str, Any] = google_id_token.verify_oauth2_token(token_set.id_token, Request(), audience=client_id)
    except Exception as exc:
        raise SourceAccessRefusal(
            "source_unavailable", hint="Google's identity token could not be verified. Retry connecting."
        ) from exc
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub:
        raise SourceAccessRefusal(
            "source_unavailable", hint="Google's identity token names no account. Retry connecting."
        )
    email = claims.get("email")
    return {
        "sub": sub,
        "email": email if isinstance(email, str) else None,
        "email_verified": claims.get("email_verified") is True,
    }
