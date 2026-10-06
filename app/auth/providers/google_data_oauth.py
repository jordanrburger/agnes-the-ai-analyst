from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
import time
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar
from urllib.parse import urlencode, urlsplit

from authlib.jose import JsonWebKey, JsonWebToken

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
GOOGLE_OIDC_METADATA_URL = "https://accounts.google.com/.well-known/openid-configuration"
GOOGLE_JWKS_HOST = "www.googleapis.com"
GOOGLE_ID_TOKEN_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
DATA_SCOPE = "https://www.googleapis.com/auth/cloud-platform.read-only"
DATA_SCOPES = ("openid", "email", DATA_SCOPE)

logger = logging.getLogger(__name__)

_REVOKE_TIMEOUT_SEC = 10.0
_JWKS_TIMEOUT_SEC = 10.0
_JWKS_TTL_SEC = 300.0
_JWKS_MIN_REFETCH_SEC = 30.0

_id_token_jwt = JsonWebToken(["RS256"])
_jwks_lock = threading.Lock()
_jwks_state: dict[str, Any] = {"doc": None, "fetched_at": 0.0}
_clock = time.monotonic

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


def _is_google_jwks_uri(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == GOOGLE_JWKS_HOST
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
    )


def _fetch_google_jwks() -> dict[str, Any]:
    async def call() -> dict[str, Any]:
        async with build_oauth_http_client(timeout=_JWKS_TIMEOUT_SEC) as client:
            metadata = await client.get(GOOGLE_OIDC_METADATA_URL)
            metadata.raise_for_status()
            jwks_uri = metadata.json().get("jwks_uri")
            if not _is_google_jwks_uri(jwks_uri):
                raise ValueError("Google's OpenID metadata names no https jwks_uri on Google's key host")
            resp = await client.get(jwks_uri)
            resp.raise_for_status()
            doc = resp.json()
        if not isinstance(doc, dict) or not isinstance(doc.get("keys"), list) or not doc["keys"]:
            raise ValueError("Google's JWKS document holds no keys")
        return doc

    return _run_sync(call)


def _refetch_google_jwks() -> dict[str, Any] | None:
    try:
        doc = _fetch_google_jwks()
    except Exception as exc:  # noqa: BLE001
        logger.warning("google jwks fetch failed: %s", type(exc).__name__)
        return _jwks_state["doc"]
    _jwks_state["doc"] = doc
    _jwks_state["fetched_at"] = _clock()
    return doc


def _jwks_kids(doc: dict[str, Any] | None) -> set[str]:
    if doc is None:
        return set()
    return {key["kid"] for key in doc["keys"] if isinstance(key, dict) and isinstance(key.get("kid"), str)}


def _google_jwks_for(kid: str) -> dict[str, Any]:
    with _jwks_lock:
        doc = _jwks_state["doc"]
        refetched = False
        if doc is None or _clock() - _jwks_state["fetched_at"] >= _JWKS_TTL_SEC:
            doc = _refetch_google_jwks()
            refetched = True
        if (
            kid not in _jwks_kids(doc)
            and not refetched
            and _clock() - _jwks_state["fetched_at"] >= _JWKS_MIN_REFETCH_SEC
        ):
            doc = _refetch_google_jwks()
    if kid not in _jwks_kids(doc):
        raise ValueError("Google's identity token is signed by an unknown key")
    assert doc is not None
    return doc


def _google_signing_key(header: dict[str, Any], payload: Any) -> Any:
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise ValueError("Google's identity token names no signing key")
    return JsonWebKey.import_key_set(_google_jwks_for(kid)).find_by_kid(kid)


def _verified_id_token_claims(id_token: str, client_id: str) -> dict[str, Any]:
    claims = _id_token_jwt.decode(
        id_token,
        _google_signing_key,
        claims_options={
            "iss": {"essential": True, "values": list(GOOGLE_ID_TOKEN_ISSUERS)},
            "aud": {"essential": True, "value": client_id},
            "exp": {"essential": True},
            "iat": {"essential": True},
        },
    )
    claims.validate()
    return dict(claims)


def id_token_claims(token_set: TokenSet) -> dict:
    if not token_set.id_token:
        raise SourceAccessRefusal(
            "source_unavailable", hint="Google did not return an identity token. Retry connecting."
        )
    client_id, _ = google_client_credentials()
    try:
        claims: dict[str, Any] = _verified_id_token_claims(token_set.id_token, client_id)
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
