from __future__ import annotations

from typing import Any

VERSION_COLUMNS = ("version", "channel", "image_tag", "build_tag", "config_hash", "deployed_at")
HEALTH_COLUMNS = ("status", "db_schema", "vault_key_configured")


def _typed(payload: dict[str, Any], names: tuple[str, ...]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    row = {name: payload.get(name) for name in names}
    columns = [{"name": name, "type": "boolean" if isinstance(row[name], bool) else "text"} for name in names]
    return columns, [row]


def read_instance_table(table: str) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    from app.api.health import health_summary, version_payload

    if table == "instance_version":
        return _typed(version_payload(), VERSION_COLUMNS)
    if table == "instance_health":
        return _typed(health_summary(), HEALTH_COLUMNS)
    raise ValueError("not an instance table")
