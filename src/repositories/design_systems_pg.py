"""Design systems + their versions — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY, same posture as :mod:`src.repositories.artifacts_pg`: no DuckDB
sibling, registered ``PG``-only, typed ``501`` on a DuckDB-backed instance.
Schema: migration ``0153_artifacts``; spec
``docs/superpowers/specs/2026-09-15-publications-design.md`` §12.

A design system is a slug-addressed, versioned token/component bundle a
artifact renders against. ``get()`` takes either identifier because both
are in circulation: the id is what ``design_system_ref`` pins, the slug is
what a human types.
"""

from __future__ import annotations

import builtins
import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.artifacts.ids import new_design_system_id


def _row(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    forked = row.get("forked_from")
    if isinstance(forked, str):
        row["forked_from"] = json.loads(forked)
    return row


class DesignSystemsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        """The SQLAlchemy engine, so a caller can own a multi-step transaction."""
        return self._engine

    # -- the design system ----------------------------------------------
    def create(
        self,
        *,
        slug: str,
        name: str,
        description: str | None,
        owner_user_id: str,
        forked_from: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ds_id = new_design_system_id()
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO design_systems (id, slug, name, description, owner_user_id, forked_from)
                    VALUES (:id, :slug, :name, :desc, :owner, CAST(:fork AS jsonb))
                    """
                ),
                {
                    "id": ds_id,
                    "slug": slug,
                    "name": name,
                    "desc": description,
                    "owner": owner_user_id,
                    "fork": json.dumps(forked_from) if forked_from is not None else None,
                },
            )
        return self.get(ds_id)  # type: ignore[return-value]

    def get(self, ref: str) -> dict[str, Any] | None:
        """Resolve by id OR slug — both are user-facing handles."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM design_systems WHERE id = :ref OR slug = :ref"), {"ref": ref})
                .mappings()
                .first()
            )
        return _row(row)

    def list(self, *, owner_user_id: str | None = None, limit: int = 200) -> builtins.list[dict[str, Any]]:
        # NOTE: this method is named ``list`` per the design's interface, which
        # shadows the builtin for every annotation in this class body — hence
        # ``builtins.list[...]`` wherever a real list is meant.
        where = "TRUE"
        params: dict[str, Any] = {}
        if owner_user_id:
            where = "owner_user_id = :owner"
            params["owner"] = owner_user_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM design_systems WHERE {where} ORDER BY updated_at DESC, id LIMIT :limit"),
                    {**params, "limit": max(1, min(int(limit), 1000))},
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]  # type: ignore[misc]

    def list_by_updated_at(
        self, *, after: tuple[datetime, str] | None = None, limit: int = 200
    ) -> builtins.list[dict[str, Any]]:
        where = "TRUE"
        params: dict[str, Any] = {"limit": max(1, min(int(limit), 1000))}
        if after is not None:
            where = "(updated_at < :updated_at OR (updated_at = :updated_at AND id > :id))"
            params.update(updated_at=after[0], id=after[1])
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM design_systems WHERE {where} ORDER BY updated_at DESC, id LIMIT :limit"),
                    params,
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]  # type: ignore[misc]

    def list_by_id(
        self, *, owner_user_id: str | None = None, after: str | None = None, limit: int = 200
    ) -> builtins.list[dict[str, Any]]:
        where = ["id > :after"]
        params: dict[str, Any] = {"after": after or "", "limit": max(1, min(int(limit), 1000))}
        if owner_user_id:
            where.append("owner_user_id = :owner")
            params["owner"] = owner_user_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM design_systems WHERE {' AND '.join(where)} ORDER BY id LIMIT :limit"),
                    params,
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]  # type: ignore[misc]

    def list_all(self, *, owner_user_id: str | None = None) -> builtins.list[dict[str, Any]]:
        where = "TRUE"
        params: dict[str, Any] = {}
        if owner_user_id:
            where = "owner_user_id = :owner"
            params["owner"] = owner_user_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM design_systems WHERE {where} ORDER BY updated_at DESC, id"),
                    params,
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]  # type: ignore[misc]

    def update_meta(self, ds_id: str, *, name: str | None = None, description: str | None = None) -> dict[str, Any]:
        """Partial by design: ``None`` means "leave it", not "clear it"."""
        assignments: list[str] = []
        params: dict[str, Any] = {"id": ds_id}
        if name is not None:
            assignments.append("name = :name")
            params["name"] = name
        if description is not None:
            assignments.append("description = :desc")
            params["desc"] = description
        if assignments:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text(
                        f"UPDATE design_systems SET {', '.join(assignments)}, updated_at = current_timestamp "
                        "WHERE id = :id"
                    ),
                    params,
                )
        return self.get(ds_id)  # type: ignore[return-value]

    def count_for_owner(self, owner_user_id: str) -> int:
        with self._engine.connect() as conn:
            count = conn.execute(
                sa.text("SELECT COUNT(*) FROM design_systems WHERE owner_user_id = :owner"),
                {"owner": owner_user_id},
            ).scalar()
        return int(count or 0)

    def delete(self, ds_id: str) -> builtins.list[str]:
        """Delete a design system and return every bundle key it referenced,
        so the caller can enqueue them on the blob-deletion outbox."""
        with self._engine.begin() as conn:
            keys = list(
                conn.execute(
                    sa.text("SELECT bundle_key FROM design_system_versions WHERE design_system_id = :id"),
                    {"id": ds_id},
                ).scalars()
            )
            conn.execute(sa.text("DELETE FROM design_systems WHERE id = :id"), {"id": ds_id})
        return [k for k in keys if k]

    def delete_if_unversioned(self, ds_id: str) -> bool:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text(
                    "DELETE FROM design_systems WHERE id = :id AND head_version IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM design_system_versions WHERE design_system_id = :id)"
                ),
                {"id": ds_id},
            )
        return deleted.rowcount > 0

    # -- versions ---------------------------------------------------------
    def allocate_version_number(self, conn: Connection, ds_id: str) -> int:
        """Same allocator shape as artifacts: one guarded ``UPDATE …
        RETURNING`` inside the caller's transaction, numbers never reused."""
        n = conn.execute(
            sa.text(
                "UPDATE design_systems SET next_version = next_version + 1, updated_at = current_timestamp "
                "WHERE id = :id RETURNING next_version - 1"
            ),
            {"id": ds_id},
        ).scalar_one()
        return int(n)

    def add_version(
        self,
        conn: Connection,
        ds_id: str,
        number: int,
        *,
        bundle_key: str,
        bundle_sha256: str,
        bundle_bytes: int,
        author_user_id: str,
    ) -> dict[str, Any]:
        """Insert a bundle version and move the head to it.

        Unlike an artifact (where a proposal may sit unpromoted), a design
        system version is only ever written once its bundle validated, so the
        newest version IS the head.
        """
        row = (
            conn.execute(
                sa.text(
                    """
                    INSERT INTO design_system_versions
                      (design_system_id, number, bundle_key, bundle_sha256, bundle_bytes, author_user_id)
                    VALUES (:id, :n, :key, :sha, :bytes, :author)
                    RETURNING *
                    """
                ),
                {
                    "id": ds_id,
                    "n": number,
                    "key": bundle_key,
                    "sha": bundle_sha256,
                    "bytes": bundle_bytes,
                    "author": author_user_id,
                },
            )
            .mappings()
            .one()
        )
        conn.execute(
            sa.text("UPDATE design_systems SET head_version = :n, updated_at = current_timestamp WHERE id = :id"),
            {"n": number, "id": ds_id},
        )
        return dict(row)

    def all_bundle_keys(self) -> set[str]:
        """Every bundle key any design-system version references — the GC
        reconcile pass's keep set. Uncapped on purpose: a key missing here is
        deleted from the bucket as an orphan."""
        with self._engine.connect() as conn:
            return {k for k in conn.execute(sa.text("SELECT bundle_key FROM design_system_versions")).scalars() if k}

    def list_versions(self, ds_id: str) -> builtins.list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM design_system_versions WHERE design_system_id = :id ORDER BY number DESC"),
                    {"id": ds_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def get_version(self, ds_id: str, number: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM design_system_versions WHERE design_system_id = :id AND number = :n"),
                    {"id": ds_id, "n": number},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def delete_version(self, ds_id: str, number: int) -> dict[str, Any]:
        """Delete one version, RETURNING it for its bundle key, and re-seat the
        head onto the highest surviving version (``NULL`` when none is left)."""
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "DELETE FROM design_system_versions WHERE design_system_id = :id AND number = :n RETURNING *"
                    ),
                    {"id": ds_id, "n": number},
                )
                .mappings()
                .first()
            )
            if row is None:
                raise KeyError(f"{ds_id}@v{number}")
            conn.execute(
                sa.text(
                    "UPDATE design_systems SET head_version = "
                    "(SELECT max(number) FROM design_system_versions WHERE design_system_id = :id), "
                    "updated_at = current_timestamp WHERE id = :id"
                ),
                {"id": ds_id},
            )
        return dict(row)
