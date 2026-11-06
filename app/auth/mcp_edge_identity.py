from __future__ import annotations

import base64
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

SECTION = "mcp_edge_identity"
SWITCH = "mcp_edge_identity"
EDGE_CLIENT_ID = "agnes-edge-identity"
DEFAULT_HEADER = "Cf-Access-Jwt-Assertion"
DEFAULT_REQUEST_ID_HEADER = "Cf-Ray"
STATE_KEY = "agnes_edge_identity"
TOKEN_TTL_SECONDS = 300


@dataclass(frozen=True)
class EdgeIdentityConfig:
    header: str
    request_id_header: str
    jwks_url: str
    issuer: str
    audience: str
    allowed_email_domains: tuple[str, ...]
    tool_allowlist: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return bool(self.header and self.jwks_url and self.issuer and self.audience and self.allowed_email_domains)


@dataclass(frozen=True)
class EdgeIdentity:
    subject: str
    email: str
    user_id: str
    request_id: str


def _items(raw: object) -> tuple[str, ...]:
    values = raw.split(",") if isinstance(raw, str) else raw if isinstance(raw, list | tuple) else []
    seen: dict[str, None] = {}
    for value in values:
        text = str(value).strip()
        if text:
            seen.setdefault(text)
    return tuple(seen)


HEADER_NAME_RE = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]{1,64}$")


def header_name(value: str) -> str:
    return value if HEADER_NAME_RE.match(value) else ""


def load() -> EdgeIdentityConfig:
    from app import instance_config

    def text(key: str, default: str = "") -> str:
        return str(instance_config.get_value(SECTION, key, default=default) or default).strip()

    return EdgeIdentityConfig(
        header=header_name(text("header", DEFAULT_HEADER)),
        request_id_header=header_name(text("request_id_header", DEFAULT_REQUEST_ID_HEADER)),
        jwks_url=text("jwks_url"),
        issuer=text("issuer").rstrip("/"),
        audience=text("audience"),
        allowed_email_domains=tuple(
            d.lower().lstrip("@")
            for d in _items(instance_config.get_value(SECTION, "allowed_email_domains", default=[]))
        ),
        tool_allowlist=_items(instance_config.get_value(SECTION, "tool_allowlist", default=[])),
    )


def switched_on() -> bool:
    from app.switches import switch_value

    return switch_value(SWITCH) is True


def active_config() -> EdgeIdentityConfig | None:
    if not switched_on():
        return None
    cfg = load()
    return cfg if cfg.complete else None


def is_edge_client(client_id: object) -> bool:
    return client_id == EDGE_CLIENT_ID


def current_call_is_edge() -> bool:
    from mcp.server.auth.middleware.auth_context import get_access_token

    access = get_access_token()
    return is_edge_client(getattr(access, "client_id", None))


def identity_from_scope(scope: Any) -> EdgeIdentity | None:
    state = scope.get("state") if isinstance(scope, dict) else None
    value = state.get(STATE_KEY) if isinstance(state, dict) else None
    return value if isinstance(value, EdgeIdentity) else None


class EdgeAssertionError(Exception):
    pass


JWKS_TTL_SECONDS = 300.0
JWKS_MIN_REFETCH_SECONDS = 30.0
JWKS_TIMEOUT_SECONDS = 10.0
JWKS_MAX_BYTES = 256 * 1024
JWKS_MAX_AGE_SECONDS = 7 * 24 * 3600.0
MAX_ASSERTION_BYTES = 16 * 1024
FORBIDDEN_JOSE_HEADERS = ("jku", "x5u", "jwk", "x5c")
LEEWAY_SECONDS = 30
TOKEN_REFRESH_MARGIN_SECONDS = 60
TOKEN_CACHE_MAX = 512

_jwks_lock = threading.Lock()
_jwks_cache: dict[str, dict[str, Any]] = {}
_clock = time.monotonic
_token_lock = threading.Lock()
_token_cache: dict[str, tuple[str, int]] = {}


def _audiences(aud: object) -> list[str]:
    if isinstance(aud, str):
        return [aud]
    if isinstance(aud, list):
        return [a for a in aud if isinstance(a, str)]
    return []


def _unverified_audiences(token: str) -> list[str]:
    parts = token.split(".")
    if len(parts) != 3:
        return []
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded))
    except (ValueError, TypeError):
        return []
    return _audiences(payload.get("aud") if isinstance(payload, dict) else None)


def _read_bounded(resp: Any) -> bytes:
    body = bytearray()
    for chunk in resp.iter_bytes():
        body.extend(chunk)
        if len(body) > JWKS_MAX_BYTES:
            raise EdgeAssertionError("jwks_too_large")
    return bytes(body)


def _fetch_jwks(url: str) -> dict[str, Any]:
    from src.net.ssrf_safe_client import build_client

    try:
        with (
            build_client(
                timeout=JWKS_TIMEOUT_SECONDS, https_only=True, private_networks="refuse", follow_redirects=False
            ) as client,
            client.stream("GET", url) as resp,
        ):
            resp.raise_for_status()
            doc = json.loads(_read_bounded(resp))
    except EdgeAssertionError:
        raise
    except Exception as exc:
        raise EdgeAssertionError("jwks_unavailable") from exc
    raw_keys = doc.get("keys") if isinstance(doc, dict) else None
    if not isinstance(raw_keys, list):
        raise EdgeAssertionError("jwks_invalid")
    keys = [
        k
        for k in raw_keys
        if isinstance(k, dict) and k.get("kty") == "RSA" and isinstance(k.get("kid"), str) and k["kid"]
    ]
    if not keys:
        raise EdgeAssertionError("jwks_invalid")
    return {"keys": keys}


def _kids(doc: dict[str, Any]) -> set[str]:
    return {k["kid"] for k in doc["keys"] if isinstance(k, dict) and isinstance(k.get("kid"), str)}


def _refetch(url: str, previous: dict[str, Any] | None, now: float) -> dict[str, Any]:
    try:
        return {"doc": _fetch_jwks(url), "fetched_at": now, "good_at": now}
    except EdgeAssertionError:
        if previous is None or now - previous["good_at"] > JWKS_MAX_AGE_SECONDS:
            raise
        return {"doc": previous["doc"], "fetched_at": now, "good_at": previous["good_at"]}


def _jwks_for(url: str, kid: str) -> dict[str, Any]:
    with _jwks_lock:
        entry = _jwks_cache.get(url)
        now = _clock()
        refetched = False
        if entry is None or now - entry["fetched_at"] >= JWKS_TTL_SECONDS:
            entry = _jwks_cache[url] = _refetch(url, entry, now)
            refetched = True
        if kid not in _kids(entry["doc"]) and not refetched and now - entry["fetched_at"] >= JWKS_MIN_REFETCH_SECONDS:
            entry = _jwks_cache[url] = _refetch(url, entry, now)
        doc = entry["doc"]
    if kid not in _kids(doc):
        raise EdgeAssertionError("unknown_signing_key")
    return doc


def _protected_header(token: str) -> dict[str, Any]:
    try:
        segment = token.split(".", 1)[0]
        header = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (ValueError, TypeError):
        raise EdgeAssertionError("invalid_assertion") from None
    if not isinstance(header, dict):
        raise EdgeAssertionError("invalid_assertion")
    return header


def _check_protected_header(token: str) -> None:
    header = _protected_header(token)
    if any(name in header for name in FORBIDDEN_JOSE_HEADERS):
        raise EdgeAssertionError("forbidden_header")
    if header.get("alg") != "RS256":
        raise EdgeAssertionError("invalid_assertion")


def verify_assertion(token: str, cfg: EdgeIdentityConfig) -> dict[str, Any] | None:
    if cfg.audience not in _unverified_audiences(token):
        return None
    _check_protected_header(token)
    from authlib.jose import JsonWebKey, JsonWebToken

    def signing_key(header: dict[str, Any], payload: Any) -> Any:
        kid = header.get("kid")
        if not isinstance(kid, str) or not kid:
            raise EdgeAssertionError("no_signing_key")
        return JsonWebKey.import_key_set(_jwks_for(cfg.jwks_url, kid)).find_by_kid(kid)

    try:
        claims = JsonWebToken(["RS256"]).decode(
            token,
            signing_key,
            claims_options={"exp": {"essential": True}, "iat": {"essential": True}},
        )
        claims.validate(leeway=LEEWAY_SECONDS)
    except EdgeAssertionError:
        raise
    except Exception as exc:
        raise EdgeAssertionError("invalid_assertion") from exc
    data = dict(claims)
    if str(data.get("iss") or "").rstrip("/") != cfg.issuer:
        raise EdgeAssertionError("issuer_mismatch")
    if cfg.audience not in _audiences(data.get("aud")):
        raise EdgeAssertionError("audience_mismatch")
    for key in ("email", "sub"):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise EdgeAssertionError(f"missing_{key}")
    return data


def user_for_claims(claims: dict[str, Any], cfg: EdgeIdentityConfig) -> dict[str, Any] | None:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    email = str(claims.get("email") or "").strip().lower()
    if "@" not in email:
        return None
    if email.rsplit("@", 1)[1] not in cfg.allowed_email_domains:
        return None
    user = users_repo().get_by_email_ci(email)
    if not user or not bool(user.get("active", True)) or not is_person(user):
        return None
    return user


def mint_edge_token(user: dict[str, Any]) -> str:
    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM
    from app.auth.public_url import mcp_issuer_url
    from src.repositories import oauth_clients_repo

    now = int(time.time())
    user_id = user["id"]
    with _token_lock:
        cached = _token_cache.get(user_id)
        if (
            cached
            and cached[1] - TOKEN_REFRESH_MARGIN_SECONDS > now
            and oauth_clients_repo().get_access_token(cached[0]) is not None
        ):
            return cached[0]
        for stale in [k for k, (_, exp) in _token_cache.items() if exp <= now]:
            _token_cache.pop(stale, None)
        while len(_token_cache) >= TOKEN_CACHE_MAX:
            _token_cache.pop(next(iter(_token_cache)))
        expires_at = now + TOKEN_TTL_SECONDS
        token = create_access_token(
            user_id=user_id,
            email=user["email"],
            expires_delta=timedelta(seconds=TOKEN_TTL_SECONDS),
            token_id=uuid.uuid4().hex,
            typ="session",
            extra_claims={"scope": "mcp-oauth", ADMIN_GATE_CLOSED_CLAIM: True},
        )
        oauth_clients_repo().save_access_token(
            token=token,
            client_id=EDGE_CLIENT_ID,
            scopes=["read"],
            expires_at=expires_at,
            subject=user_id,
            resource=mcp_issuer_url(),
        )
        _token_cache[user_id] = (token, expires_at)
        return token
