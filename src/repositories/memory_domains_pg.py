"""Postgres-backed repository for ``memory_domains``.

Mirrors ``src/repositories/memory_domains.py`` (the DuckDB impl) on the
``MemoryDomainsRepository`` public surface; cross-engine parity is covered
by ``tests/db_pg/test_memory_domains_contract.py``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class MemoryDomainsPgRepository:
    """Postgres twin of ``MemoryDomainsRepository``."""

    def __init__(self, engine: Engine):
        self._engine = engine

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def create(
        self,
        *,
        name: str,
        slug: str,
        description: Optional[str],
        icon: Optional[str],
        color: Optional[str],
        created_by: str,
        cover_image_url: Optional[str] = None,
        status: str = "prod",
    ) -> str:
        """Insert a new domain; returns the generated id (``md_<uuid12>``).

        Raises an ``IntegrityError`` if ``slug`` collides — the UNIQUE
        constraint on ``memory_domains.slug`` is the source of truth.
        """
        domain_id = "md_" + uuid4().hex[:12]
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO memory_domains
                      (id, slug, name, description, icon, color,
                       cover_image_url, status, created_by)
                    VALUES
                      (:id, :slug, :name, :description, :icon, :color,
                       :cover_image_url, :status, :created_by)
                    """
                ),
                {
                    "id": domain_id,
                    "slug": slug,
                    "name": name,
                    "description": description,
                    "icon": icon,
                    "color": color,
                    "cover_image_url": cover_image_url,
                    "status": status or "prod",
                    "created_by": created_by,
                },
            )
        return domain_id

    def ensure_seed(
        self,
        *,
        domain_id: str,
        slug: str,
        name: str,
        icon: Optional[str] = None,
        color: Optional[str] = None,
    ) -> bool:
        """Idempotently insert a canonical domain under its deterministic id.

        Mirrors the DuckDB sibling: never modifies an existing row — a
        matching id or slug (including a soft-deleted row, which still
        holds its slug) makes this a no-op via ``ON CONFLICT DO NOTHING``,
        so admin edits and deletions survive reboots. Returns True iff a
        new row was inserted.
        """
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    """
                    INSERT INTO memory_domains
                      (id, slug, name, icon, color, status, created_by)
                    VALUES
                      (:id, :slug, :name, :icon, :color, 'prod', 'system:seed')
                    ON CONFLICT DO NOTHING
                    """
                ),
                {
                    "id": domain_id,
                    "slug": slug,
                    "name": name,
                    "icon": icon,
                    "color": color,
                },
            )
        return bool(res.rowcount)

    def get(self, domain_id: str, *, include_deleted: bool = False) -> Optional[Dict[str, Any]]:
        """Fetch a single domain. Soft-deleted rows are hidden by default
        — pass ``include_deleted=True`` (used by /restore)."""
        guard = "" if include_deleted else " AND deleted_at IS NULL"
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT * FROM memory_domains WHERE id = :id{guard}"),
                    {"id": domain_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        """Slug → row lookup. Filters soft-deleted rows so a recreate
        with the same slug doesn't resurrect the wrong row."""
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT id FROM memory_domains WHERE slug = :slug AND deleted_at IS NULL"),
                {"slug": slug},
            ).first()
        return self.get(row[0]) if row else None

    def exists_by_slug(self, slug: str) -> bool:
        """Cheap predicate for slug validation in the API layer.

        Replaces the pre-v49 hardcoded ``VALID_DOMAINS`` list check.
        """
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT 1 FROM memory_domains WHERE slug = :slug AND deleted_at IS NULL"),
                {"slug": slug},
            ).first()
        return row is not None

    def list(
        self,
        *,
        search: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        """List live domains, name-ordered, with optional name search."""
        query = "SELECT * FROM memory_domains WHERE deleted_at IS NULL"
        params: Dict[str, Any] = {}
        if search:
            query += " AND name ILIKE :search"
            params["search"] = f"%{search}%"
        query += " ORDER BY name LIMIT :limit"
        params["limit"] = limit
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(query), params).mappings().all()
        return [dict(r) for r in rows]

    def update(
        self,
        domain_id: str,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        icon: Optional[str] = None,
        color: Optional[str] = None,
        cover_image_url: Optional[str] = None,
        clear_cover_image: bool = False,
        status: Optional[str] = None,
    ) -> None:
        """Partial update. Matches the DuckDB sibling's Optional-is-no-op
        contract; ``clear_cover_image`` is the explicit NULL-clearing
        escape hatch for ``cover_image_url``."""
        plain_candidates = {
            "name": name,
            "description": description,
            "icon": icon,
            "color": color,
            "status": status,
        }

        fields: List[str] = []
        params: Dict[str, Any] = {}

        for col, val in plain_candidates.items():
            if val is not None:
                fields.append(f"{col} = :{col}")
                params[col] = val

        if clear_cover_image:
            fields.append("cover_image_url = NULL")
        elif cover_image_url is not None:
            fields.append("cover_image_url = :cover_image_url")
            params["cover_image_url"] = cover_image_url

        if not fields:
            return

        fields.append("updated_at = CURRENT_TIMESTAMP")
        params["domain_id"] = domain_id
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(f"UPDATE memory_domains SET {', '.join(fields)} WHERE id = :domain_id"),
                params,
            )

    def delete(self, domain_id: str) -> None:
        """Soft-delete: sets ``deleted_at`` to now. Junction rows and any
        ``resource_grants`` referencing this domain are preserved so the
        undo flow can restore the domain whole."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE memory_domains SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id"),
                {"id": domain_id},
            )

    def restore(self, domain_id: str) -> None:
        """Reverse a soft delete. Idempotent."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE memory_domains SET deleted_at = NULL WHERE id = :id"),
                {"id": domain_id},
            )

    def hard_delete(self, domain_id: str) -> None:
        """Permanent delete of the row."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM memory_domains WHERE id = :id"),
                {"id": domain_id},
            )
