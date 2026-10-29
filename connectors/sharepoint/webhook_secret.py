from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException

from connectors.sharepoint.access.gates import content_managed_drives
from src.repositories import (
    source_connections_repo,
    system_secrets_repo,
)

logger = logging.getLogger(__name__)

_LEGACY_CONFIG_KEY = "webhook_secret"
_skip_logged: set[str] = set()


def vault_name(connection_id: str) -> str:
    return f"sharepoint/{connection_id}/webhook_secret"


def deleted_marker_name(connection_id: str) -> str:
    return f"sharepoint/{connection_id}/webhook_secret_deleted"


def _vault_value(connection_id: str) -> str | None:
    try:
        value = system_secrets_repo().get(vault_name(connection_id))
    except Exception:
        logger.exception("sharepoint webhook secret: vault read failed for connection %s", connection_id)
        return None
    return value if isinstance(value, str) and value else None


def _legacy_value(connection_id: str) -> str | None:
    row = source_connections_repo().get(connection_id)
    value = (row.get("config") or {}).get(_LEGACY_CONFIG_KEY) if row else None
    return value if isinstance(value, str) and value else None


def webhook_secret(connection_id: str) -> str | None:
    return _vault_value(connection_id) or _legacy_value(connection_id)


def has_vault_secret(connection_id: str) -> bool:
    return _vault_value(connection_id) is not None


def _clear_legacy(connection_id: str) -> None:
    source_connections_repo().config_patch(connection_id, {_LEGACY_CONFIG_KEY: None})


def webhook_secret_deleted(connection_id: str) -> bool:
    if webhook_secret(connection_id):
        return False
    return system_secrets_repo().get(deleted_marker_name(connection_id)) is not None


def set_webhook_secret(connection_id: str, value: str) -> None:
    system_secrets_repo().upsert(vault_name(connection_id), value)
    system_secrets_repo().delete(deleted_marker_name(connection_id))
    _clear_legacy(connection_id)


def delete_webhook_secret(connection_id: str) -> None:
    system_secrets_repo().delete(vault_name(connection_id))
    system_secrets_repo().upsert(deleted_marker_name(connection_id), "1")
    _clear_legacy(connection_id)


def move_to_vault(connection_id: str) -> bool:
    if not _is_walked(connection_id):
        return False
    legacy = _legacy_value(connection_id)
    if legacy is None:
        return False
    try:
        system_secrets_repo().insert_if_absent(vault_name(connection_id), legacy)
    except Exception:  # noqa: BLE001
        if connection_id not in _skip_logged:
            _skip_logged.add(connection_id)
            logger.warning(
                "sharepoint webhook secret: connection %s stays on its config secret, the vault is not writable",
                connection_id,
            )
        return False
    _clear_legacy(connection_id)
    return True


def _is_walked(connection_id: str) -> bool:
    return bool(content_managed_drives(connection_id))


def store_rotated_secret(connection_id: str, value: str) -> bool:
    if not (has_vault_secret(connection_id) or _is_walked(connection_id)):
        return False
    try:
        set_webhook_secret(connection_id, value)
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("sharepoint webhook secret: vault write failed for connection %s", connection_id)
        raise HTTPException(status_code=409, detail={"error": "vault_not_writable"}) from exc
    return True


def secret_status(connection_id: str) -> dict[str, Any]:
    in_vault = has_vault_secret(connection_id)
    return {"has_secret": in_vault or _legacy_value(connection_id) is not None, "in_vault": in_vault}
