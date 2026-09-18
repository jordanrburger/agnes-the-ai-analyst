"""Resolve table_registry rows to a named connection + credentials.

Resolution (spec 2026-06-12 §3.2):
  connection_id -> that connection; NULL -> default for source_type;
  nothing registered -> None (caller falls back to the legacy env path
  during the deprecation window).
Token chain: vault -> token_env -> None.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


def resolve_connection(source_type: str, connection_id: Optional[str]) -> Optional[Dict[str, Any]]:
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    row = repo.get(connection_id) if connection_id else repo.get_default(source_type)
    return _apply_pinned_endpoint(source_type, row)


_warned_pinned_rows: set[str] = set()


def _apply_pinned_endpoint(source_type: str, row: dict[str, Any] | None) -> dict[str, Any] | None:
    """Override a resolved row's endpoint with the deployment's pin (#2515).

    ``src/connection_specs.py`` refuses to STORE a row that contradicts a pin,
    so in the ordinary case this changes nothing. It still has to run: a row
    written before the operator pinned the field would otherwise keep sending
    its credential to the old host, and the settings resolvers are row-first —
    ``resolve_databricks_settings`` reads ``instance.yaml`` only when no row
    exists, so pinning the config leaf alone protected a field nothing read
    (Devin Review on PR #2636).

    Returns a COPY when it overrides, so the pin never mutates a repository's
    cached row, and warns once per row so a stale row is visible to the
    operator instead of being silently corrected forever.
    """
    if not row:
        return row
    from src.orchestrator_security import pinned_connection_endpoint

    pin = pinned_connection_endpoint(source_type)
    if pin is None:
        return row
    field, pinned = pin
    config = row.get("config") or {}
    stored = str(config.get(field) or "").strip().rstrip("/")
    if stored == pinned.strip().rstrip("/"):
        return row
    row_id = str(row.get("id") or "")
    if row_id not in _warned_pinned_rows:
        _warned_pinned_rows.add(row_id)
        logger.warning(
            "%s connection %s stores config.%s=%r but the deployment pins it to %r "
            "(AGNES_CONFIG_ENDPOINT_LOCKS) — resolving with the pinned value. Update or "
            "delete the stale row; it was written before the pin.",
            source_type,
            row_id or "<unnamed>",
            field,
            stored,
            pinned,
        )
    return {**row, "config": {**config, field: pinned}}


def resolve_source_connection(source_type: str) -> Optional[Dict[str, Any]]:
    """The single entry a per-source settings resolver calls with no
    explicit connection: the type's default row, or ``None`` when no row
    is registered yet (the caller falls back to the legacy instance-config
    path). Thin wrapper over :func:`resolve_connection` with
    ``connection_id=None`` — named separately because "give me the default
    connection for this type" is the shape every zero-arg settings resolver
    (Snowflake, Databricks, BigQuery) actually wants; a bare positional
    ``None`` at every call site reads like a mistake.
    """
    return resolve_connection(source_type, None)


def resolve_token(connection: Dict[str, Any]) -> Optional[str]:
    from src.repositories import connection_secrets_repo

    secret = connection_secrets_repo().get(connection["id"])
    if secret:
        return secret
    token_env = connection.get("token_env")
    if token_env:
        return os.environ.get(token_env) or None
    return None
