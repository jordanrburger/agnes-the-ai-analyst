from __future__ import annotations

import json
import re
from typing import Any

import httpx

from src.artifacts.errors import ArtifactError

NAME_MAX = 64
VALUE_MAX = 4096
ENVELOPE_VERSION = 1

PURPOSE_WEBHOOK = "artifact_webhook"
PURPOSE_CHANNEL = "artifact_watch_channel"
_OWNER_KEY = {PURPOSE_WEBHOOK: "artifact_id", PURPOSE_CHANNEL: "user_id"}

_NAME_RE = re.compile(r"authorization|x-[a-z0-9-]+", re.ASCII | re.IGNORECASE)
_VALUE_RE = re.compile(r"[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?", re.ASCII)

RESERVED_NAMES = frozenset(
    {
        "host",
        "content-length",
        "content-type",
        "cookie",
        "transfer-encoding",
        "connection",
        "x-real-ip",
        "x-original-url",
        "x-rewrite-url",
        "x-agnes",
        "x-forwarded",
    }
)
RESERVED_PREFIXES = ("x-agnes-", "x-forwarded-", "proxy-")

_INVALID_MESSAGE = "the auth header is not allowed"
_INVALID_HINT = (
    f"use Authorization or an X-<Name> header (name up to {NAME_MAX} characters), and a visible-ASCII value "
    f"of 1 to {VALUE_MAX} characters without line breaks or leading or trailing spaces"
)


class InvalidAuthHeader(ArtifactError):
    def __init__(self, message: str = _INVALID_MESSAGE) -> None:
        super().__init__("invalid_auth_header", 422, message, _INVALID_HINT)


class AuthHeaderUnreadable(Exception):
    pass


def is_reserved(name: str) -> bool:
    lowered = str(name).strip().lower()
    return lowered in RESERVED_NAMES or lowered.startswith(RESERVED_PREFIXES)


def normalize_name(name: str) -> str:
    return name.lower()


def check_header(name: Any, value: Any) -> tuple[str, str]:
    if not isinstance(name, str) or not isinstance(value, str):
        raise InvalidAuthHeader("an auth header needs both a name and a value")
    if not name or len(name) > NAME_MAX or not _NAME_RE.fullmatch(name) or is_reserved(name):
        raise InvalidAuthHeader()
    if len(value) > VALUE_MAX or not _VALUE_RE.fullmatch(value):
        raise InvalidAuthHeader()
    return name, value


def parse_request(auth_header: Any) -> tuple[str, str]:
    if not isinstance(auth_header, dict):
        raise InvalidAuthHeader("an auth header needs both a name and a value")
    return check_header(auth_header.get("name"), auth_header.get("value"))


def require_vault() -> None:
    from app.secrets_vault import VaultKeyState, vault_key_state

    state = vault_key_state()
    if state is VaultKeyState.ABSENT:
        raise ArtifactError(
            "vault_key_not_configured",
            409,
            "an admin must configure the server's vault key before an auth header can be stored",
        )
    if state is VaultKeyState.INVALID:
        raise ArtifactError(
            "vault_key_invalid",
            409,
            "the server's vault key is not valid, so an auth header cannot be stored",
        )


def _envelope(purpose: str, row_id: str, owner_id: str, url: str, name: str, value: str) -> str:
    return json.dumps(
        {
            "v": ENVELOPE_VERSION,
            "purpose": purpose,
            "id": row_id,
            "owner": owner_id,
            "url": url,
            "name": normalize_name(name),
            "value": value,
        },
        separators=(",", ":"),
    )


def seal(purpose: str, *, row_id: str, owner_id: str, url: str, name: str, value: str) -> bytes:
    from app.secrets_vault import encrypt_secret

    require_vault()
    try:
        return encrypt_secret(_envelope(purpose, row_id, owner_id, url, name, value))
    except RuntimeError:
        raise ArtifactError(
            "vault_key_invalid", 409, "the server's vault key is not valid, so an auth header cannot be stored"
        ) from None


def has_header(row: dict) -> bool:
    return row.get("auth_header_name") is not None or row.get("auth_header_value_enc") is not None


def headers_for_send(purpose: str, row: dict) -> dict[str, str] | None:
    if not has_header(row):
        return None
    from app.secrets_vault import decrypt_optional

    name = row.get("auth_header_name")
    plaintext = decrypt_optional(row.get("auth_header_value_enc"), context=f"{purpose}.auth_header_value_enc")
    if not name or plaintext is None:
        raise AuthHeaderUnreadable()
    try:
        env = json.loads(plaintext)
    except ValueError:
        raise AuthHeaderUnreadable() from None
    if (
        not isinstance(env, dict)
        or env.get("v") != ENVELOPE_VERSION
        or env.get("purpose") != purpose
        or env.get("id") != row.get("id")
        or env.get("owner") != row.get(_OWNER_KEY[purpose])
        or env.get("url") != row.get("url")
        or env.get("name") != normalize_name(name)
        or not isinstance(env.get("value"), str)
        or is_reserved(name)
    ):
        raise AuthHeaderUnreadable()
    return {name: env["value"]}


def public_fields(row: dict) -> dict[str, Any]:
    return {
        "auth_header_name": row.get("auth_header_name"),
        "auth_header_set": bool(row.get("auth_header_set")) or has_header(row),
    }


UNREADABLE_MESSAGE = "auth header could not be decrypted"


def describe_send_error(exc: BaseException, *, refused: str, secrets: tuple[str, ...] = ()) -> str:
    if isinstance(exc, ValueError):
        reason = str(exc)
        if reason and not any(secret and secret in reason for secret in secrets):
            return f"{refused}: {reason}"
        return refused
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timed out"
    if isinstance(exc, (httpx.TransportError, OSError)):
        return "connection failed"
    return "delivery failed"
