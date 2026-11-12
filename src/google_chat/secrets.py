from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

VAULT_KEY = "google_chat/service_account_key"
TOKEN_URI = "https://oauth2.googleapis.com/token"
UNIVERSE_DOMAIN = "googleapis.com"
MAX_KEY_BYTES = 16_384


class InvalidServiceAccountKey(ValueError):
    pass


class UnreadableServiceAccountKey(RuntimeError):
    pass


@dataclass(frozen=True)
class StoredKey:
    info: dict[str, Any]
    fingerprint: str

    @property
    def client_email(self) -> str:
        return str(self.info["client_email"])


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("google_chat_notifications"))


def fingerprint(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def parse_key(raw: str) -> dict[str, Any]:
    if len(raw.encode("utf-8")) > MAX_KEY_BYTES:
        raise InvalidServiceAccountKey("the key is larger than a service account key")
    try:
        info = json.loads(raw)
    except ValueError as exc:
        raise InvalidServiceAccountKey("the key is not JSON") from exc
    if not isinstance(info, dict):
        raise InvalidServiceAccountKey("the key is not a JSON object")
    if info.get("type") != "service_account":
        raise InvalidServiceAccountKey('the key is not a service account key ("type" must be "service_account")')
    for field in ("client_email", "private_key"):
        value = info.get(field)
        if not isinstance(value, str) or not value.strip():
            raise InvalidServiceAccountKey(f"the key has no {field} field")
    _require_rsa_private_key(info["private_key"])
    if info.get("token_uri") != TOKEN_URI:
        raise InvalidServiceAccountKey(f'the key\'s "token_uri" must be {TOKEN_URI}')
    if "universe_domain" in info and info.get("universe_domain") != UNIVERSE_DOMAIN:
        raise InvalidServiceAccountKey(f'the key\'s "universe_domain" must be {UNIVERSE_DOMAIN}')
    return info


def _require_rsa_private_key(pem: str) -> None:
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    try:
        key = load_pem_private_key(pem.encode("utf-8"), password=None)
    except (ValueError, TypeError) as exc:
        raise InvalidServiceAccountKey('the key\'s "private_key" is not an unencrypted PEM private key') from exc
    if not isinstance(key, rsa.RSAPrivateKey):
        raise InvalidServiceAccountKey('the key\'s "private_key" is not an RSA key')


def store_key(raw: str) -> StoredKey:
    from src.repositories import system_secrets_repo

    text = raw.strip()
    info = parse_key(text)
    system_secrets_repo().upsert(VAULT_KEY, text)
    return StoredKey(info=info, fingerprint=fingerprint(text))


def clear_key() -> None:
    from src.repositories import system_secrets_repo

    system_secrets_repo().delete(VAULT_KEY)


def stored_key() -> StoredKey | None:
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    value = repo.get(VAULT_KEY)
    if value is None:
        if repo.has(VAULT_KEY):
            raise UnreadableServiceAccountKey(f"vault row {VAULT_KEY} exists but cannot be decrypted")
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        info = parse_key(text)
    except InvalidServiceAccountKey as exc:
        raise UnreadableServiceAccountKey(f"vault row {VAULT_KEY} is not a usable service account key") from exc
    return StoredKey(info=info, fingerprint=fingerprint(text))


def key_status() -> tuple[bool, bool, str | None, str | None]:
    try:
        key = stored_key()
    except UnreadableServiceAccountKey:
        return True, False, None, None
    except Exception:
        logger.warning("vault lookup for the Google Chat service account key failed", exc_info=True)
        return False, False, None, None
    if key is None:
        return False, False, None, None
    key_id = key.info.get("private_key_id")
    return True, True, key.client_email, str(key_id) if isinstance(key_id, str) and key_id else None
