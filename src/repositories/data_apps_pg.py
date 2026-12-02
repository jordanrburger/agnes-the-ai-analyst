"""Postgres-backed repository for ``data_apps``.

Mirrors ``src/repositories/data_apps.py`` (the DuckDB impl) on the
``DataAppsRepository`` public surface. Cross-engine parity is covered by
``tests/db_pg/test_data_apps_contract.py``.

Implementation differences vs. DuckDB:

- ``list_idle``'s idle-window predicate uses ``make_interval(secs => ...)``
  in place of DuckDB's ``? * INTERVAL 1 SECOND`` arithmetic — same
  semantics, PG flavor.
- Slug uniqueness surfaces as ``sqlalchemy.exc.IntegrityError`` (UNIQUE
  constraint violation) rather than ``duckdb.ConstraintException``; the
  contract test asserts on the per-backend exception type.
- ``update``/``delete`` use ``rowcount`` to report success rather than a
  pre-SELECT existence check, following the ``memory_domains_pg`` idiom.
"""

from __future__ import annotations

import builtins
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_UPDATABLE = {
    "name",
    "description",
    "repo_url",
    "repo_branch",
    "runtime_tag",
    "secrets_enc",
    "env",
    "cpu_limit",
    "mem_limit",
    "idle_timeout_s",
    "sleep_mode",
    "service_token_id",
}


class DataAppsPgRepository:
    """Postgres twin of ``DataAppsRepository``."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def create(
        self,
        *,
        slug: str,
        name: str,
        owner_user_id: str,
        description: str = "",
        repo_mode: str = "internal",
        repo_url: str = "",
        repo_branch: str = "main",
        idle_timeout_s: int = 1800,
        sleep_mode: str = "recreate",
        env: str = "{}",
    ) -> str:
        """Insert a new data app; returns the generated id (``app_<uuid12>``).

        Raises ``sqlalchemy.exc.IntegrityError`` if ``slug`` collides — the
        UNIQUE constraint on ``data_apps.slug`` is the source of truth.
        """
        app_id = "app_" + uuid4().hex[:12]
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO data_apps
                      (id, slug, name, description, owner_user_id, repo_mode,
                       repo_url, repo_branch, idle_timeout_s, sleep_mode, env)
                    VALUES
                      (:id, :slug, :name, :description, :owner_user_id, :repo_mode,
                       :repo_url, :repo_branch, :idle_timeout_s, :sleep_mode, :env)
                    """
                ),
                {
                    "id": app_id,
                    "slug": slug,
                    "name": name,
                    "description": description,
                    "owner_user_id": owner_user_id,
                    "repo_mode": repo_mode,
                    "repo_url": repo_url,
                    "repo_branch": repo_branch,
                    "idle_timeout_s": idle_timeout_s,
                    "sleep_mode": sleep_mode,
                    "env": env,
                },
            )
        return app_id

    def get(self, app_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM data_apps WHERE id = :id"),
                    {"id": app_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_by_slug(self, slug: str, *, include_trashed: bool = False) -> dict[str, Any] | None:
        trashed = "" if include_trashed else " AND trashed_at IS NULL"
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT * FROM data_apps WHERE slug = :slug{trashed}"),
                    {"slug": slug},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list(
        self,
        *,
        owner_user_id: str | None = None,
        owner_user_ids: builtins.list[str] | None = None,
        state: str | None = None,
        include_drafts: bool = True,
        ids: builtins.list[str] | None = None,
        include_trashed: bool = False,
        trashed_only: bool = False,
        limit: int = 1000,
        offset: int = 0,
    ) -> builtins.list[dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if trashed_only:
            clauses.append("trashed_at IS NOT NULL")
        elif not include_trashed:
            clauses.append("trashed_at IS NULL")
        if ids is not None:
            clauses.append("id = ANY(:ids)")
            params["ids"] = builtins.list(ids)
        if owner_user_id is not None:
            clauses.append("owner_user_id = :owner_user_id")
            params["owner_user_id"] = owner_user_id
        if owner_user_ids is not None:
            clauses.append("owner_user_id = ANY(:owner_user_ids)")
            params["owner_user_ids"] = builtins.list(owner_user_ids)
        if state is not None:
            clauses.append("state = :state")
            params["state"] = state
        if not include_drafts:
            clauses.append("is_draft = false")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT * FROM data_apps {where} ORDER BY created_at DESC, id LIMIT :limit OFFSET :offset"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def create_draft(
        self,
        *,
        parent_app_id: str,
        slug: str,
        branch: str,
        owner_user_id: str,
        idle_timeout_s: int = 1800,
        sleep_mode: str = "recreate",
    ) -> str:
        """Insert a draft copy of ``parent_app_id``; returns the new app id.

        Mirrors ``DataAppsRepository.create_draft``.
        """
        app_id = "app_" + uuid4().hex[:12]
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO data_apps
                      (id, slug, name, owner_user_id, repo_mode, parent_app_id, is_draft,
                       draft_branch, idle_timeout_s, sleep_mode)
                    VALUES
                      (:id, :slug, :name, :owner_user_id, 'internal', :parent_app_id, true,
                       :draft_branch, :idle_timeout_s, :sleep_mode)
                    """
                ),
                {
                    "id": app_id,
                    "slug": slug,
                    "name": f"{slug} (draft)",
                    "owner_user_id": owner_user_id,
                    "parent_app_id": parent_app_id,
                    "draft_branch": branch,
                    "idle_timeout_s": idle_timeout_s,
                    "sleep_mode": sleep_mode,
                },
            )
        return app_id

    def list_drafts(self, parent_app_id: str) -> builtins.list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM data_apps WHERE parent_app_id = :parent_app_id "
                        "AND is_draft = true ORDER BY created_at DESC"
                    ),
                    {"parent_app_id": parent_app_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def update(self, app_id: str, **fields: Any) -> bool:
        bad = set(fields) - _UPDATABLE
        if bad:
            raise ValueError(f"non-updatable fields: {sorted(bad)}")
        if not fields:
            return False
        sets = ", ".join(f"{k} = :{k}" for k in fields)
        params = {**fields, "id": app_id}
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(f"UPDATE data_apps SET {sets}, updated_at = now() WHERE id = :id"),
                params,
            )
            return (result.rowcount or 0) > 0

    def transfer_owner(self, app_id: str, new_owner_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE data_apps SET owner_user_id = :owner, updated_at = now() "
                    "WHERE id = :id OR parent_app_id = :id"
                ),
                {"owner": new_owner_id, "id": app_id},
            )
            return int(result.rowcount or 0)

    def set_state(self, app_id: str, state: str, detail: str = "") -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE data_apps SET state = :state, state_detail = :detail, updated_at = now(), "
                    "asleep_since = CASE WHEN NOT :asleep THEN NULL "
                    "WHEN state = 'sleeping' THEN asleep_since ELSE now() END WHERE id = :id"
                ),
                {"state": state, "detail": detail, "id": app_id, "asleep": state == "sleeping"},
            )

    def clear_error(self, app_id: str, detail: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE data_apps SET state = 'running', state_detail = '', updated_at = now() "
                    "WHERE id = :id AND state = 'error' AND state_detail = :detail"
                ),
                {"detail": detail, "id": app_id},
            )
            return bool(result.rowcount)

    def record_deploy(self, app_id: str, sha: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE data_apps SET deployed_sha = :sha, last_deploy_at = now(), "
                    "updated_at = now() WHERE id = :id"
                ),
                {"sha": sha, "id": app_id},
            )

    def touch_last_request(self, app_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE data_apps SET last_request_at = now() WHERE id = :id"),
                {"id": app_id},
            )

    def list_idle(self, older_than_s: int) -> builtins.list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM data_apps WHERE state = 'running' "
                        "AND last_request_at IS NOT NULL "
                        "AND last_request_at < now() - make_interval(secs => :older)"
                    ),
                    {"older": older_than_s},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def trash(self, app_id: str, trashed_by: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE data_apps SET trashed_at = now(), trashed_by = :by, updated_at = now() "
                    "WHERE id = :id AND trashed_at IS NULL"
                ),
                {"id": app_id, "by": trashed_by},
            )
            return (result.rowcount or 0) > 0

    def restore(self, app_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE data_apps SET trashed_at = NULL, trashed_by = NULL, updated_at = now() "
                    "WHERE id = :id AND trashed_at IS NOT NULL"
                ),
                {"id": app_id},
            )
            return (result.rowcount or 0) > 0

    def delete(self, app_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM data_apps WHERE id = :id"),
                {"id": app_id},
            )
            return (result.rowcount or 0) > 0

    # ── linked (externally-hosted) apps — v108 ─────────────────────────────

    @staticmethod
    def effective_description(row: dict[str, Any]) -> str:
        """The description a reader sees — see
        ``src/data_apps/description.py`` for the rule (an empty override is a
        deliberate clear, ``None`` means no override). Kept as a staticmethod
        on both repositories so existing callers are unaffected; the rule has
        one definition."""
        from src.data_apps.description import effective_description

        return effective_description(row)

    def get_by_source_ref(self, source_ref: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM data_apps WHERE source_ref = :sr"),
                    {"sr": source_ref},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def create_linked(
        self,
        *,
        slug: str,
        name: str,
        external_url: str,
        source_ref: str | None,
        description: str = "",
        owner_user_id: str = "system",
        managed: bool = True,
    ) -> str:
        """Insert a ``repo_mode='linked'`` row (no git repo / runtime).

        Mirrors ``DataAppsRepository.create_linked``, including the
        ``managed=False`` / ``source_ref=None`` shape an operator-linked app
        (#2345) carries.
        """
        app_id = "app_" + uuid4().hex[:12]
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO data_apps
                      (id, slug, name, description, owner_user_id, repo_mode, state,
                       managed, external_url, source_ref)
                    VALUES
                      (:id, :slug, :name, :description, :owner_user_id, 'linked', 'linked',
                       :managed, :external_url, :source_ref)
                    """
                ),
                {
                    "id": app_id,
                    "slug": slug,
                    "name": name,
                    "description": description,
                    "owner_user_id": owner_user_id,
                    "managed": managed,
                    "external_url": external_url,
                    "source_ref": source_ref,
                },
            )
        return app_id

    def upsert_linked(
        self,
        *,
        slug: str,
        source_ref: str,
        name: str,
        external_url: str,
        description: str = "",
        owner_user_id: str = "system",
    ) -> dict[str, Any]:
        """Insert-or-update a linked app keyed by ``source_ref``. Mirrors
        ``DataAppsRepository.upsert_linked`` (never touches
        ``description_override``)."""
        if self.get_by_source_ref(source_ref) is not None:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text(
                        "UPDATE data_apps SET name = :name, description = :description, "
                        "external_url = :external_url, state = 'linked', updated_at = now() "
                        "WHERE source_ref = :sr"
                    ),
                    {
                        "name": name,
                        "description": description,
                        "external_url": external_url,
                        "sr": source_ref,
                    },
                )
        else:
            self.create_linked(
                slug=slug,
                name=name,
                description=description,
                external_url=external_url,
                source_ref=source_ref,
                owner_user_id=owner_user_id,
            )
        row = self.get_by_source_ref(source_ref)
        assert row is not None  # just upserted
        return row

    def list_linked(
        self,
        *,
        source_ref_prefix: str | None = None,
        include_hidden: bool = False,
        include_trashed: bool = False,
        limit: int = 1000,
    ) -> builtins.list[dict[str, Any]]:
        clauses = ["repo_mode = 'linked'"]
        params: dict[str, Any] = {"limit": limit}
        if not include_trashed:
            clauses.append("trashed_at IS NULL")
        if not include_hidden:
            clauses.append("state = 'linked'")
        if source_ref_prefix is not None:
            clauses.append("source_ref LIKE :prefix")
            params["prefix"] = source_ref_prefix + "%"
        where = "WHERE " + " AND ".join(clauses)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT * FROM data_apps {where} ORDER BY created_at DESC LIMIT :limit"),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def soft_delete_missing_linked(self, *, source_ref_prefix: str, keep_source_refs: builtins.list[str]) -> int:
        """Hide active linked rows for one connection whose ``source_ref`` is not
        kept. Mirrors ``DataAppsRepository.soft_delete_missing_linked``,
        ``managed`` scope included — an operator-linked row (#2345) is never
        swept."""
        with self._engine.connect() as conn:
            active = (
                conn.execute(
                    sa.text(
                        "SELECT source_ref FROM data_apps WHERE repo_mode = 'linked' "
                        "AND state = 'linked' AND managed = true AND trashed_at IS NULL "
                        "AND source_ref LIKE :prefix"
                    ),
                    {"prefix": source_ref_prefix + "%"},
                )
                .scalars()
                .all()
            )
        keep = set(keep_source_refs)
        to_hide = [sr for sr in active if sr not in keep]
        if to_hide:
            with self._engine.begin() as conn:
                for sr in to_hide:
                    conn.execute(
                        sa.text(
                            "UPDATE data_apps SET state = 'linked_hidden', updated_at = now() "
                            "WHERE managed = true AND source_ref = :sr"
                        ),
                        {"sr": sr},
                    )
        return len(to_hide)

    def set_description_override(self, slug: str, text: str | None) -> bool:
        """Set (or clear) the admin description override on a managed row.
        Returns False if the slug does not exist."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE data_apps SET description_override = :t, updated_at = now() WHERE slug = :slug"),
                {"t": text, "slug": slug},
            )
            return (result.rowcount or 0) > 0

    def set_data_package_ids(self, slug: str, ids: builtins.list[str]) -> bool:
        """Set the declarative ``data_package_ids`` list on a row —
        Postgres-only column (revision 0123); the DuckDB sibling raises
        ``RequiresPostgresBackend``. Returns False if the slug does not
        exist. ``ValueError`` if ``ids`` is not a list of strings — same
        shape rule ``src.data_apps.packages.declared_package_ids_of``
        enforces on read."""
        import json

        if not isinstance(ids, list) or not all(isinstance(v, str) for v in ids):
            raise ValueError("data_package_ids must be a list of strings")
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE data_apps SET data_package_ids = CAST(:v AS JSONB), updated_at = now() WHERE slug = :slug"
                ),
                {"v": json.dumps(ids), "slug": slug},
            )
            return (result.rowcount or 0) > 0

    def set_size(self, slug: str, value: str | None) -> bool:
        """Set (or clear, with ``None``) the ``size`` class on a row —
        Postgres-only column (revision 0193); the DuckDB sibling raises
        ``RequiresPostgresBackend``. Returns False if the slug does not
        exist. ``ValueError`` on a name outside ``src.data_apps.sizes``."""
        from src.data_apps import sizes

        if value is not None and not sizes.is_valid(value):
            raise ValueError(f"size must be one of {list(sizes.SIZES)} or None, got {value!r}")
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE data_apps SET size = :v, updated_at = now() WHERE slug = :slug"),
                {"v": value, "slug": slug},
            )
            return (result.rowcount or 0) > 0

    def set_usage_tracking(self, slug: str, enabled: bool) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE data_apps SET usage_tracking = :v, updated_at = now() WHERE slug = :slug"),
                {"v": bool(enabled), "slug": slug},
            )
            return (result.rowcount or 0) > 0

    def set_data_identity(self, slug: str, value: str) -> bool:
        """Set ``data_identity`` (``'owner'`` | ``'viewer'`` | ``'service_account:<id>'``) on a row —
        Postgres-only column (revision 0113); the DuckDB sibling raises
        ``RequiresPostgresBackend``. Returns False if the slug does not
        exist. ``ValueError`` on any other value: the column has no CHECK
        constraint, so this is where the vocabulary is enforced."""
        from src.data_apps.identity import is_data_identity

        if not is_data_identity(value):
            raise ValueError(f"data_identity must be owner, viewer or service_account:<id>, got {value!r}")
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE data_apps SET data_identity = :v, updated_at = now() WHERE slug = :slug"),
                {"v": value, "slug": slug},
            )
            return (result.rowcount or 0) > 0

    def list_for_service_account(self, account_id: str) -> builtins.list[dict[str, Any]]:
        from src.data_apps.identity import service_account_identity

        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM data_apps WHERE data_identity = :v ORDER BY name, slug"),
                    {"v": service_account_identity(account_id)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def set_criticality(self, slug: str, value: int) -> bool:
        if value not in (1, 2, 3):
            raise ValueError(f"criticality must be 1, 2 or 3, got {value!r}")
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE data_apps SET criticality = :v, updated_at = now() WHERE slug = :slug"),
                {"v": value, "slug": slug},
            )
            return (result.rowcount or 0) > 0

    def set_files_cache_ttl_s(self, slug: str, value: int) -> bool:
        """Set ``files_cache_ttl_s`` on a row — Postgres-only column
        (revision 0336); the DuckDB sibling raises ``RequiresPostgresBackend``.
        Returns False if the slug does not exist."""
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE data_apps SET files_cache_ttl_s = :v, updated_at = now() WHERE slug = :slug"),
                {"v": value, "slug": slug},
            )
            return (result.rowcount or 0) > 0

    def set_stop_paused_after_s(self, slug: str, value: int | None) -> bool:
        if value is not None and value < 0:
            raise ValueError(f"stop_paused_after_s must be null or >= 0, got {value!r}")
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE data_apps SET stop_paused_after_s = :v WHERE slug = :slug"),
                {"v": value, "slug": slug},
            )
            return (result.rowcount or 0) > 0
