from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

SECRET_NAMES: tuple[str, ...] = ("app_password",)
VAULT_KEYS: dict[str, str] = {name: f"teams/{name}" for name in SECRET_NAMES}


def read_teams_secret(name: str) -> str | None:
    if name not in SECRET_NAMES:
        raise ValueError(f"{name!r} is not a Teams secret name")
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    value = repo.get(VAULT_KEYS[name])
    if value is None:
        if repo.has(VAULT_KEYS[name]):
            raise RuntimeError(f"vault row {VAULT_KEYS[name]} exists but cannot be decrypted")
        return None
    text = str(value).strip()
    return text or None


def teams_secret_status(name: str) -> tuple[bool, bool]:
    try:
        return read_teams_secret(name) is not None, True
    except RuntimeError:
        return True, False
    except Exception:
        logger.warning("vault lookup for the Teams secret %s failed", name, exc_info=True)
        return False, False


def teams_secret(name: str) -> str | None:
    try:
        return read_teams_secret(name)
    except Exception:
        logger.warning("vault lookup for the Teams secret %s failed; treating it as unset", name, exc_info=True)
        return None
