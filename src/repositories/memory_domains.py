"""Repository for ``memory_domains`` (v49).

Admin can create non-canonical domains beyond the six legacy
``VALID_DOMAINS`` (finance, engineering, …) that the v49 migration seeded
with deterministic IDs (``md_<slug>``).

The repo's ``create`` uses ``md_<uuid>`` for admin-authored rows; the seed
IDs are stable so migrations + tests can rely on ``md_finance`` etc.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from uuid import uuid4

import duckdb


class MemoryDomainsRepository:
    def __init__(self, conn: duckdb.DuckDBPyConnection):
        self.conn = conn

    # -- CRUD --------------------------------------------------------------

    # v51: column list — keep in sync after schema additions. Mirrors the
    # DataPackagesRepository pattern.
    _COLS = [
        "id",
        "slug",
        "name",
        "description",
        "icon",
        "color",
        "cover_image_url",
        "status",
        "created_by",
        "created_at",
        "updated_at",
    ]
    _SELECT = ", ".join(_COLS)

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

        Raises ``duckdb.ConstraintException`` if ``slug`` collides — UNIQUE
        on the column is the source of truth.
        """
        domain_id = "md_" + uuid4().hex[:12]
        self.conn.execute(
            "INSERT INTO memory_domains"
            "(id, slug, name, description, icon, color, cover_image_url, "
            " status, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [domain_id, slug, name, description, icon, color, cover_image_url, status or "prod", created_by],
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

        Startup-seed counterpart of ``create`` (which generates random
        ``md_<uuid12>`` ids): the app lifespan uses this to guarantee the
        canonical ``md_<slug>`` rows exist on the active backend. Never
        modifies an existing row — a matching id or slug (including a
        soft-deleted row, which still holds its slug) makes this a no-op,
        so admin edits and deletions survive reboots. Returns True iff a
        new row was inserted.
        """
        before = self.conn.execute(
            "SELECT 1 FROM memory_domains WHERE id = ? OR slug = ?",
            [domain_id, slug],
        ).fetchone()
        if before:
            return False
        self.conn.execute(
            "INSERT INTO memory_domains (id, slug, name, icon, color, status, created_by) "
            "VALUES (?, ?, ?, ?, ?, 'prod', 'system:seed') "
            "ON CONFLICT (slug) DO NOTHING",
            [domain_id, slug, name, icon, color],
        )
        return True

    def get(self, domain_id: str, *, include_deleted: bool = False) -> Optional[Dict[str, Any]]:
        # v54: hide soft-deleted rows by default; include_deleted=True is
        # the escape hatch the /restore endpoint uses.
        guard = "" if include_deleted else " AND deleted_at IS NULL"
        row = self.conn.execute(
            f"SELECT {self._SELECT} FROM memory_domains WHERE id = ?{guard}",
            [domain_id],
        ).fetchone()
        if not row:
            return None
        return dict(zip(self._COLS, row))

    def get_by_slug(self, slug: str) -> Optional[Dict[str, Any]]:
        # v54: filter soft-deleted rows so a recreate with the same slug
        # doesn't confuse the lookup.
        row = self.conn.execute(
            "SELECT id FROM memory_domains WHERE slug = ? AND deleted_at IS NULL",
            [slug],
        ).fetchone()
        return self.get(row[0]) if row else None

    def exists_by_slug(self, slug: str) -> bool:
        """Cheap predicate for slug validation in the API layer.

        Replaces the pre-v49 ``if domain not in VALID_DOMAINS`` hardcoded
        list check in ``app/api/memory.py``.
        """
        row = self.conn.execute(
            "SELECT 1 FROM memory_domains WHERE slug = ? AND deleted_at IS NULL",
            [slug],
        ).fetchone()
        return row is not None

    def list(
        self,
        *,
        search: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        # v54: filter soft-deleted rows.
        query = f"SELECT {self._SELECT} FROM memory_domains WHERE deleted_at IS NULL"
        params: List[Any] = []
        if search:
            query += " AND name ILIKE ?"
            params.append(f"%{search}%")
        query += " ORDER BY name LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(query, params).fetchall()
        return [dict(zip(self._COLS, r)) for r in rows]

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
        """Partial update. ``cover_image_url`` follows the same Optional-is-no-op
        contract as the rest; pass ``clear_cover_image=True`` to actively NULL
        the column."""
        fields: List[str] = []
        params: List[Any] = []
        if name is not None:
            fields.append("name = ?")
            params.append(name)
        if description is not None:
            fields.append("description = ?")
            params.append(description)
        if icon is not None:
            fields.append("icon = ?")
            params.append(icon)
        if color is not None:
            fields.append("color = ?")
            params.append(color)
        if clear_cover_image:
            fields.append("cover_image_url = NULL")
        elif cover_image_url is not None:
            fields.append("cover_image_url = ?")
            params.append(cover_image_url)
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        if not fields:
            return
        fields.append("updated_at = current_timestamp")
        params.append(domain_id)
        self.conn.execute(
            f"UPDATE memory_domains SET {', '.join(fields)} WHERE id = ?",
            params,
        )

    def delete(self, domain_id: str) -> None:
        """v54 soft delete — sets ``deleted_at`` to now; junction rows
        + resource_grants survive untouched so the undo flow can restore
        the domain whole. ``hard_delete`` does the destructive cascade."""
        self.conn.execute(
            "UPDATE memory_domains SET deleted_at = current_timestamp WHERE id = ?",
            [domain_id],
        )

    def restore(self, domain_id: str) -> None:
        """Reverse a soft delete. Idempotent."""
        self.conn.execute(
            "UPDATE memory_domains SET deleted_at = NULL WHERE id = ?",
            [domain_id],
        )

    def hard_delete(self, domain_id: str) -> None:
        """Permanent delete of the row. Used to undo a domain this same request created when the
        step after it failed (`app/api/authoring_suggestions.py`): the soft
        delete leaves the slug taking its unique constraint, so a retry would
        still collide. Otherwise reserved for admin cleanup workflows."""
        self.conn.execute("DELETE FROM memory_domains WHERE id = ?", [domain_id])
