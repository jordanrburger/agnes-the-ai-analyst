"""Postgres repository for ``agent_credentials`` — secrets an agent holds itself.

§A of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
PG-ONLY (A3 PG-first ratchet): no DuckDB sibling; the factory raises
``RequiresPostgresBackend`` on a DuckDB-backed instance.

**Row binding.** Fernet carries no associated data, so a ciphertext lifted
from one row and written onto another would decrypt fine and lend one
agent's token to another agent (or to another target). The plaintext is
therefore an envelope::

    {"v": 1, "agent": <agent_id>, "kind": <kind>, "ref": <ref>, "secret": <value>}

and :meth:`get_secret` returns the value only when the envelope names the
row it was read from. A mismatch is logged at ERROR (never the value) and
reads as *no credential*.

The value leaves this module through :meth:`get_secret` only; every other
read returns metadata.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from app.secrets_vault import decrypt_optional, encrypt_secret
from src.agent_credentials import BINDING_KINDS

logger = logging.getLogger(__name__)

_ENVELOPE_VERSION = 1

_META_COLUMNS = "id, agent_id, binding_kind, binding_ref, config_json, created_by, updated_by, created_at, updated_at"


def _envelope(agent_id: str, kind: str, ref: str, value: str) -> str:
    return json.dumps(
        {"v": _ENVELOPE_VERSION, "agent": agent_id, "kind": kind, "ref": ref, "secret": value},
        separators=(",", ":"),
    )


def _open_envelope(token: object, agent_id: str, kind: str, ref: str) -> str | None:
    plaintext = decrypt_optional(
        token,
        context=f"agent_credentials.secret_value_enc[{agent_id}/{kind}/{ref}]",
        hint="Treating as no agent credential.",
    )
    if plaintext is None:
        return None
    try:
        env = json.loads(plaintext)
    except (TypeError, ValueError):
        env = None
    if (
        not isinstance(env, dict)
        or env.get("v") != _ENVELOPE_VERSION
        or env.get("agent") != agent_id
        or env.get("kind") != kind
        or env.get("ref") != ref
        or not isinstance(env.get("secret"), str)
    ):
        logger.error(
            "agent_credentials row %s/%s/%s holds a ciphertext bound to a different row "
            "(copied between rows?) — treating as no credential",
            agent_id,
            kind,
            ref,
        )
        return None
    return env["secret"] or None


def _row_to_meta(row: Any) -> dict[str, Any]:
    m = row._mapping
    try:
        config = json.loads(m["config_json"] or "{}")
    except (TypeError, ValueError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    return {
        "id": m["id"],
        "agent_id": m["agent_id"],
        "kind": m["binding_kind"],
        "ref": m["binding_ref"],
        "config": config,
        "created_by": m["created_by"],
        "updated_by": m["updated_by"],
        "created_at": m["created_at"],
        "updated_at": m["updated_at"],
    }


class AgentCredentialsPgRepository:
    """One encrypted secret per ``(agent_id, binding_kind, binding_ref)``."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def begin(self) -> AbstractContextManager[Connection]:
        return self._engine.begin()

    def upsert(
        self,
        agent_id: str,
        kind: str,
        ref: str,
        value: str,
        *,
        config: dict[str, Any] | None = None,
        actor_id: str,
        accept_source: Callable[[dict[str, Any] | None], None] | None = None,
    ) -> None:
        """Store or rotate the credential for one binding.

        Raises ``ValueError`` for an unknown ``kind`` or an empty value, and
        lets ``VaultKeyNotConfiguredError`` from the cipher propagate (the
        route maps it to ``409 vault_key_not_configured``).
        """
        if kind not in BINDING_KINDS:
            raise ValueError(f"unknown binding kind {kind!r}")
        if not value:
            raise ValueError("credential value must not be empty")
        if not ref:
            raise ValueError("binding ref must not be empty")
        token = encrypt_secret(_envelope(agent_id, kind, ref, value))
        with self._engine.begin() as conn:
            if accept_source is not None:
                source = (
                    conn.execute(
                        sa.text("SELECT id, transport, url, auth_method FROM mcp_sources WHERE id = :ref FOR SHARE"),
                        {"ref": ref},
                    )
                    .mappings()
                    .first()
                )
                accept_source(dict(source) if source else None)
            conn.execute(
                sa.text(
                    """INSERT INTO agent_credentials
                           (id, agent_id, binding_kind, binding_ref, secret_value_enc,
                            config_json, created_by, updated_by, created_at, updated_at)
                       VALUES (:id, :agent_id, :kind, :ref, :token,
                               :config, :actor, :actor, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                       ON CONFLICT (agent_id, binding_kind, binding_ref) DO UPDATE SET
                           secret_value_enc = EXCLUDED.secret_value_enc,
                           config_json      = EXCLUDED.config_json,
                           updated_by       = EXCLUDED.updated_by,
                           updated_at       = EXCLUDED.updated_at"""
                ),
                {
                    "id": uuid.uuid4().hex,
                    "agent_id": agent_id,
                    "kind": kind,
                    "ref": ref,
                    "token": token,
                    "config": json.dumps(config or {}, sort_keys=True),
                    "actor": actor_id,
                },
            )

    def get_secret(self, agent_id: str, kind: str, ref: str) -> str | None:
        """The decrypted value, or ``None`` when absent, undecryptable, or
        bound to a different row than the one it was read from."""
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT secret_value_enc FROM agent_credentials "
                    "WHERE agent_id = :agent_id AND binding_kind = :kind AND binding_ref = :ref"
                ),
                {"agent_id": agent_id, "kind": kind, "ref": ref},
            ).fetchone()
        if row is None:
            return None
        return _open_envelope(row[0], agent_id, kind, ref)

    def move_agent_on(self, conn: Connection, *, from_agent_id: str, into_agent_id: str) -> int:
        rows = conn.execute(
            sa.text(
                "SELECT t.id, t.binding_kind, t.binding_ref, t.secret_value_enc FROM agent_credentials AS t "
                "WHERE t.agent_id = :from AND NOT EXISTS (SELECT 1 FROM agent_credentials o "
                "WHERE o.agent_id = :into AND o.binding_kind = t.binding_kind AND o.binding_ref = t.binding_ref) "
                "ORDER BY t.id FOR UPDATE OF t"
            ),
            {"from": from_agent_id, "into": into_agent_id},
        ).all()
        moved = 0
        for row_id, kind, ref, token in rows:
            secret = _open_envelope(token, from_agent_id, str(kind), str(ref))
            if secret is None:
                continue
            conn.execute(
                sa.text(
                    "UPDATE agent_credentials SET agent_id = :into, secret_value_enc = :token, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {
                    "into": into_agent_id,
                    "token": encrypt_secret(_envelope(into_agent_id, kind, ref, secret)),
                    "id": row_id,
                },
            )
            moved += 1
        return moved

    def get(self, agent_id: str, kind: str, ref: str) -> dict[str, Any] | None:
        """Metadata + config for one binding — never the value."""
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT {_META_COLUMNS} FROM agent_credentials "
                    "WHERE agent_id = :agent_id AND binding_kind = :kind AND binding_ref = :ref"
                ),
                {"agent_id": agent_id, "kind": kind, "ref": ref},
            ).fetchone()
        return _row_to_meta(row) if row is not None else None

    def list_for_agent(self, agent_id: str) -> list[dict[str, Any]]:
        """Every binding the agent holds, metadata only, stable order."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_META_COLUMNS} FROM agent_credentials "
                    "WHERE agent_id = :agent_id ORDER BY binding_kind, binding_ref"
                ),
                {"agent_id": agent_id},
            ).fetchall()
        return [_row_to_meta(r) for r in rows]

    def delete(self, agent_id: str, kind: str, ref: str) -> bool:
        """Drop one binding; ``True`` iff a row existed."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM agent_credentials "
                    "WHERE agent_id = :agent_id AND binding_kind = :kind AND binding_ref = :ref"
                ),
                {"agent_id": agent_id, "kind": kind, "ref": ref},
            )
        return (result.rowcount or 0) > 0

    def delete_for_agent(self, agent_id: str) -> int:
        """Drop every binding of ``agent_id`` (agent-delete cascade); the count."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM agent_credentials WHERE agent_id = :agent_id"),
                {"agent_id": agent_id},
            )
        return result.rowcount or 0

    def delete_for_binding(self, kind: str, ref: str, *, conn: Connection | None = None) -> int:
        statement = sa.text("DELETE FROM agent_credentials WHERE binding_kind = :kind AND binding_ref = :ref")
        params = {"kind": kind, "ref": ref}
        if conn is not None:
            return conn.execute(statement, params).rowcount or 0
        with self._engine.begin() as own:
            return own.execute(statement, params).rowcount or 0
