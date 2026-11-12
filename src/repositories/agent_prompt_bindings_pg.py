"""Postgres-only repository for agent system-prompt git bindings.

Storage is the SHARED ``instance_templates`` table — the same table the
workspace ``CLAUDE.md`` (``key='claude_md'``), the install prompt
(``key='welcome'``) and the fact-extraction prompt
(``key='facts_extraction'``) already live in — under ``key='agent:<id>'``.
The key column is free-form, so this adds rows, not a schema change: no
Alembic revision, no ``src/db.py`` step, nothing to migrate. Same reasoning
as ``facts_prompt_pg``, one step further: that prompt is a fixed-key
singleton, these keys are dynamic.

Unlike its three siblings this repo stores NO content. ``agents.system_prompt``
remains the editor-mode value and the fallback; a row here is an override
POINTER (``source_mode``/``git_path``/``base_sha``) and nothing else. That is
what keeps one agent's prompt from existing in two places at once.

The binding could not live on ``agents`` itself: that is a frozen pre-A3
DuckDB<->PG pair and the DuckDB ladder is frozen at
``FROZEN_DUCKDB_SCHEMA_VERSION``, so mirroring new columns there is
forbidden.

PG-first ratchet (A3): a repo added after the freeze has no DuckDB sibling.
Reach it only through ``src.repositories.agent_prompt_bindings_repo()``; on
a DuckDB-backed instance that factory raises ``RequiresPostgresBackend``.
The render path (``src.initial_workspace.resolve_agent_prompt``) swallows it
as "this instance has no bindings" and uses the stored prompt; the admin
routes let it surface as a typed 501.
"""

from __future__ import annotations

from src.agents_managed import assert_unmanaged

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: Key prefix for the rows this repository owns. The trailing colon is
#: load-bearing: it is what keeps ``list_bound``'s prefix query off the
#: three fixed-key sibling prompts sharing this table.
_KEY_PREFIX = "agent:"


def _key(agent_id: str) -> str:
    return f"{_KEY_PREFIX}{agent_id}"


def _delete_artifact_row(conn: sa.Connection, agent_id: str) -> None:
    conn.execute(sa.text("DELETE FROM agent_instruction_artifacts WHERE agent_id = :a"), {"a": agent_id})


class AgentPromptBindingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, agent_id: str) -> dict[str, Any]:
        """The binding for ``agent_id``. A missing row is not an error — it is
        the normal state of an unbound agent, reported as ``editor``."""
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT t.source_mode, t.git_path, t.base_sha, t.updated_at, t.updated_by, a.artifact_id "
                    "FROM instance_templates t "
                    "LEFT JOIN agent_instruction_artifacts a ON a.agent_id = :aid "
                    "WHERE t.key = :k"
                ),
                {"k": _key(agent_id), "aid": agent_id},
            ).first()
        if row is None:
            return {
                "source_mode": "editor",
                "git_path": None,
                "base_sha": None,
                "updated_at": None,
                "updated_by": None,
                "artifact_id": None,
            }
        return {
            "source_mode": row[0] or "editor",
            "git_path": row[1],
            "base_sha": row[2],
            "updated_at": row[3],
            "updated_by": row[4],
            "artifact_id": row[5] if row[0] == "artifact" else None,
        }

    def bind(self, agent_id: str, *, git_path: str, base_sha: str | None, updated_by: str) -> None:
        assert_unmanaged(agent_id)
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO instance_templates
                         (key, source_mode, git_path, base_sha, updated_at, updated_by)
                       VALUES (:k, 'git', :gp, :sha, :now, :ub)
                       ON CONFLICT (key) DO UPDATE SET
                         source_mode = 'git',
                         git_path = EXCLUDED.git_path,
                         base_sha = EXCLUDED.base_sha,
                         updated_at = EXCLUDED.updated_at,
                         updated_by = EXCLUDED.updated_by"""
                ),
                {"k": _key(agent_id), "gp": git_path, "sha": base_sha, "now": now, "ub": updated_by},
            )
            _delete_artifact_row(conn, agent_id)

    def bind_artifact(self, agent_id: str, *, artifact_id: str, updated_by: str) -> None:
        assert_unmanaged(agent_id)
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO instance_templates
                         (key, source_mode, git_path, base_sha, updated_at, updated_by)
                       VALUES (:k, 'artifact', NULL, NULL, :now, :ub)
                       ON CONFLICT (key) DO UPDATE SET
                         source_mode = 'artifact',
                         git_path = NULL,
                         base_sha = NULL,
                         updated_at = EXCLUDED.updated_at,
                         updated_by = EXCLUDED.updated_by"""
                ),
                {"k": _key(agent_id), "now": now, "ub": updated_by},
            )
            conn.execute(
                sa.text(
                    """INSERT INTO agent_instruction_artifacts (agent_id, artifact_id, bound_at, bound_by)
                       VALUES (:a, :art, :now, :ub)
                       ON CONFLICT (agent_id) DO UPDATE SET
                         artifact_id = EXCLUDED.artifact_id,
                         bound_at = EXCLUDED.bound_at,
                         bound_by = EXCLUDED.bound_by"""
                ),
                {"a": agent_id, "art": artifact_id, "now": now, "ub": updated_by},
            )

    def unbind(self, agent_id: str, *, updated_by: str) -> None:
        assert_unmanaged(agent_id)
        """Return the agent to editor mode. Idempotent: unbinding an agent that
        was never bound is a no-op, not an error — the delete cascade calls
        this for every agent without first checking."""
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE instance_templates
                         SET source_mode = 'editor',
                             git_path = NULL,
                             base_sha = NULL,
                             updated_at = :now,
                             updated_by = :ub
                       WHERE key = :k"""
                ),
                {"now": now, "ub": updated_by, "k": _key(agent_id)},
            )
            _delete_artifact_row(conn, agent_id)

    def delete(self, agent_id: str) -> None:
        assert_unmanaged(agent_id)
        """Remove the row entirely — for a DELETED agent, where ``unbind``'s
        editor-mode row would be a permanent orphan nothing reaps (the key
        has no foreign key to ``agents``). Distinct from ``unbind``, which
        keeps the row because the agent is still alive and its
        ``updated_at``/``updated_by`` remain an audit breadcrumb."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM instance_templates WHERE key = :k"),
                {"k": _key(agent_id)},
            )
            _delete_artifact_row(conn, agent_id)

    def list_bound(self) -> list[dict[str, Any]]:
        """Every git-bound agent, for the IWT drift probe. Ordered by key so
        the probe's output is stable."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT key, git_path, base_sha FROM instance_templates "
                    "WHERE key LIKE :prefix AND source_mode = 'git' AND git_path IS NOT NULL "
                    "ORDER BY key"
                ),
                {"prefix": f"{_KEY_PREFIX}%"},
            ).fetchall()
        return [{"agent_id": r[0][len(_KEY_PREFIX) :], "git_path": r[1], "base_sha": r[2]} for r in rows]

    def list_artifact_bound(self) -> dict[str, str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.agent_id, a.artifact_id FROM agent_instruction_artifacts a "
                    "JOIN instance_templates t ON t.key = :prefix || a.agent_id "
                    "WHERE t.source_mode = 'artifact'"
                ),
                {"prefix": _KEY_PREFIX},
            ).fetchall()
        return {r[0]: r[1] for r in rows}
