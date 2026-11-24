from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.artifacts.working_copy_turns import MD_EDIT_CAP

_COLUMNS = (
    "id, owner_user_id, artifact_id, page_id, parent_working_copy_id, position, planned_page_id, "
    "title, markdown, mode, revision, base_version, "
    "published_revision, published_version, created_at, updated_at"
)
_LIST_COLUMNS = (
    "id, owner_user_id, artifact_id, page_id, parent_working_copy_id, position, planned_page_id, "
    "title, mode, revision, base_version, "
    "published_revision, published_version, created_at, updated_at"
)
_EDIT_SUMMARY = (
    "revision, before_revision, ops, receipt, restored_from, chat_session_id, turn_id, key_sha256, request_sha256, "
    "created_at"
)
_EDIT_CONTENT = f"{_EDIT_SUMMARY}, markdown_before, markdown"
_DRAFT_COLUMNS = "id, title, position, updated_at, planned_page_id, revision"
_RESET_CHAT = """assistant_chat = CASE
                                   WHEN published_revision IS NULL OR published_revision < :revision
                                   THEN jsonb_build_object(
                                       'generation',
                                       COALESCE((assistant_chat->>'generation')::int, 0) + 1,
                                       'turns',
                                       '[]'::jsonb
                                   )
                                   ELSE assistant_chat
                               END"""


def _owning_artifact(conn: Connection, row: dict[str, Any]) -> str | None:
    if row.get("artifact_id") is not None:
        return str(row["artifact_id"])
    parent = row.get("parent_working_copy_id")
    if parent is None:
        return None
    found = conn.execute(
        sa.text("SELECT artifact_id FROM artifact_working_copies WHERE id = :p"), {"p": parent}
    ).scalar()
    return None if found is None else str(found)


class ArtifactWorkingCopiesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def publish_lock(self, working_copy_id: str) -> AbstractContextManager[bool]:
        return self._try_lock(f"artifact-working-copy-publish:{working_copy_id}")

    def document_lock(self, root_working_copy_id: str) -> AbstractContextManager[bool]:
        return self._try_lock(f"artifact-working-copy-document:{root_working_copy_id}")

    @contextmanager
    def _try_lock(self, name: str) -> Iterator[bool]:
        key = {"k": name}
        conn = self._engine.connect()
        held = False
        uncertain = False
        try:
            uncertain = True
            held = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtextextended(:k, 0))"), key).scalar())
            conn.commit()
            uncertain = False
            yield held
        finally:
            try:
                if held:
                    uncertain = True
                    freed = conn.execute(sa.text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), key).scalar()
                    conn.commit()
                    uncertain = not freed
            except (sa.exc.SQLAlchemyError, OSError):
                uncertain = True
            finally:
                if uncertain:
                    conn.invalidate()
                conn.close()

    @contextmanager
    def owner_lock(self, owner_user_id: str) -> Iterator[None]:
        key = {"k": f"artifact-working-copy-owner:{owner_user_id}"}
        with self._engine.connect() as conn:
            conn.execute(sa.text("SELECT pg_advisory_lock(hashtextextended(:k, 0))"), key)
            conn.commit()
            try:
                yield
            finally:
                conn.execute(sa.text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), key)
                conn.commit()

    def create(
        self,
        *,
        working_copy_id: str,
        owner_user_id: str,
        artifact_id: str | None,
        title: str,
        markdown: str,
        mode: str,
        base_version: int | None,
        page_id: str | None = None,
    ) -> dict[str, Any] | None:
        from src.artifacts import asset_refs

        hashes = asset_refs.draft_hashes(markdown) if artifact_id is not None else None
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        INSERT INTO artifact_working_copies
                          (id, owner_user_id, artifact_id, page_id, title, markdown, mode, base_version)
                        VALUES (:id, :owner, :aid, :page, :title, :markdown, :mode, :base)
                        ON CONFLICT DO NOTHING
                        RETURNING {_COLUMNS}
                        """
                    ),
                    {
                        "id": working_copy_id,
                        "owner": owner_user_id,
                        "aid": artifact_id,
                        "page": page_id,
                        "title": title,
                        "markdown": markdown,
                        "mode": mode,
                        "base": base_version,
                    },
                )
                .mappings()
                .first()
            )
            if row is not None:
                asset_refs.sync_draft(conn, artifact_id, working_copy_id, hashes)
        return dict(row) if row else None

    def create_child(
        self,
        *,
        working_copy_id: str,
        owner_user_id: str,
        parent_working_copy_id: str,
        planned_page_id: str,
        title: str,
        markdown: str,
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        INSERT INTO artifact_working_copies
                          (id, owner_user_id, parent_working_copy_id, position, planned_page_id, title, markdown, mode)
                        SELECT CAST(:id AS text), CAST(:owner AS text), CAST(:parent AS text),
                               COALESCE(max(position), 0) + 1, CAST(:planned AS text),
                               CAST(:title AS text), CAST(:markdown AS text), 'document'
                          FROM artifact_working_copies WHERE parent_working_copy_id = :parent
                        ON CONFLICT DO NOTHING
                        RETURNING {_COLUMNS}
                        """
                    ),
                    {
                        "id": working_copy_id,
                        "owner": owner_user_id,
                        "parent": parent_working_copy_id,
                        "planned": planned_page_id,
                        "title": title,
                        "markdown": markdown,
                    },
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def pending_children(
        self, root_working_copy_id: str, owner_user_id: str, *, body: bool = False
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS if body else _LIST_COLUMNS} FROM artifact_working_copies "
                        "WHERE parent_working_copy_id = :root AND owner_user_id = :owner "
                        "ORDER BY position, id"
                    ),
                    {"root": root_working_copy_id, "owner": owner_user_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def draft_pages(self, root_working_copy_id: str, owner_user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_DRAFT_COLUMNS} FROM artifact_working_copies "
                        "WHERE parent_working_copy_id = :root AND owner_user_id = :owner "
                        "ORDER BY position, id"
                    ),
                    {"root": root_working_copy_id, "owner": owner_user_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def pending_child_for_page(self, owner_user_id: str, planned_page_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_LIST_COLUMNS} FROM artifact_working_copies "
                        "WHERE owner_user_id = :owner AND planned_page_id = :planned "
                        "AND parent_working_copy_id IS NOT NULL"
                    ),
                    {"owner": owner_user_id, "planned": planned_page_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def count_children(self, root_working_copy_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM artifact_working_copies WHERE parent_working_copy_id = :root"),
                    {"root": root_working_copy_id},
                ).scalar()
                or 0
            )

    def attach_child(
        self,
        working_copy_id: str,
        owner_user_id: str,
        *,
        root_working_copy_id: str,
        artifact_id: str,
        revision: int,
        version: int,
        guard: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any] | None:
        from src.artifacts import asset_refs

        with self._engine.begin() as conn:
            if guard is not None:
                guard(conn)
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE artifact_working_copies
                           SET {_RESET_CHAT},
                               artifact_id = :aid,
                               page_id = planned_page_id,
                               parent_working_copy_id = NULL,
                               base_version = :version,
                               published_revision = :revision,
                               published_version = :version
                         WHERE id = :id AND owner_user_id = :owner
                           AND parent_working_copy_id = :root AND artifact_id IS NULL
                        RETURNING {_COLUMNS}
                        """
                    ),
                    {
                        "id": working_copy_id,
                        "owner": owner_user_id,
                        "root": root_working_copy_id,
                        "aid": artifact_id,
                        "revision": revision,
                        "version": version,
                    },
                )
                .mappings()
                .first()
            )
            if row is not None:
                asset_refs.sync_draft(conn, artifact_id, working_copy_id, asset_refs.draft_hashes(row["markdown"]))
        return dict(row) if row else None

    def get(self, working_copy_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM artifact_working_copies WHERE id = :id"),
                    {"id": working_copy_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_meta(self, working_copy_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_LIST_COLUMNS} FROM artifact_working_copies WHERE id = :id"),
                    {"id": working_copy_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_unlinked(self, owner_user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_LIST_COLUMNS} FROM artifact_working_copies "
                        "WHERE owner_user_id = :owner AND artifact_id IS NULL AND parent_working_copy_id IS NULL"
                    ),
                    {"owner": owner_user_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_for_owner(self, owner_user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM artifact_working_copies WHERE owner_user_id = :owner "
                        "AND (published_revision IS NULL OR revision > published_revision)"
                    ),
                    {"owner": owner_user_id},
                ).scalar()
                or 0
            )

    def get_for_artifact(
        self, artifact_id: str, owner_user_id: str, page_id: str | None = None
    ) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM artifact_working_copies "
                        "WHERE artifact_id = :aid AND owner_user_id = :owner AND page_id IS NOT DISTINCT FROM :page"
                    ),
                    {"aid": artifact_id, "owner": owner_user_id, "page": page_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_page(
        self, owner_user_id: str, *, limit: int, after: tuple[datetime, str] | None = None
    ) -> list[dict[str, Any]]:
        keyset = "AND (w.updated_at, w.id) < (:after_at, :after_id)" if after else ""
        params: dict[str, Any] = {"owner": owner_user_id, "limit": limit}
        if after:
            params.update(after_at=after[0], after_id=after[1])
        columns = ", ".join(f"w.{name.strip()}" for name in _LIST_COLUMNS.split(","))
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {columns}, octet_length(w.markdown) AS size_bytes, "
                        "(SELECT count(*) FROM artifact_working_copies c "
                        "WHERE c.parent_working_copy_id = w.id) AS pending_pages, "
                        "(SELECT max(c.updated_at) FROM artifact_working_copies c "
                        "WHERE c.parent_working_copy_id = w.id) AS pending_pages_updated_at "
                        "FROM artifact_working_copies w "
                        f"WHERE w.owner_user_id = :owner AND w.parent_working_copy_id IS NULL {keyset} "
                        "ORDER BY w.updated_at DESC, w.id DESC LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def update_if_revision(
        self,
        working_copy_id: str,
        owner_user_id: str,
        *,
        expected_revision: int,
        title: str,
        markdown: str,
        mode: str,
        guard: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any] | None:
        from src.artifacts import asset_refs

        hashes = asset_refs.draft_hashes(markdown)
        with self._engine.begin() as conn:
            if guard is not None:
                guard(conn)
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE artifact_working_copies
                           SET title = :title, markdown = :markdown, mode = :mode,
                               revision = revision + 1, updated_at = CURRENT_TIMESTAMP
                         WHERE id = :id AND owner_user_id = :owner AND revision = :expected
                        RETURNING {_LIST_COLUMNS}
                        """
                    ),
                    {
                        "id": working_copy_id,
                        "owner": owner_user_id,
                        "expected": expected_revision,
                        "title": title,
                        "markdown": markdown,
                        "mode": mode,
                    },
                )
                .mappings()
                .first()
            )
            if row is not None:
                asset_refs.sync_draft(conn, _owning_artifact(conn, dict(row)), working_copy_id, hashes)
        return dict(row) if row else None

    def update_with_edit(
        self,
        working_copy_id: str,
        owner_user_id: str,
        *,
        expected_revision: int,
        title: str,
        markdown: str,
        mode: str,
        edit: dict[str, Any],
    ) -> dict[str, Any] | None:
        from src.artifacts import asset_refs

        hashes = asset_refs.draft_hashes(markdown)
        with self._engine.begin() as conn:
            before = (
                conn.execute(
                    sa.text(
                        "SELECT markdown FROM artifact_working_copies "
                        "WHERE id = :id AND owner_user_id = :owner AND revision = :expected FOR UPDATE"
                    ),
                    {"id": working_copy_id, "owner": owner_user_id, "expected": expected_revision},
                )
                .mappings()
                .first()
            )
            if before is None:
                return None
            row = dict(
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE artifact_working_copies
                           SET title = :title, markdown = :markdown, mode = :mode,
                               revision = revision + 1, updated_at = CURRENT_TIMESTAMP
                         WHERE id = :id
                        RETURNING {_COLUMNS}
                        """
                    ),
                    {"id": working_copy_id, "title": title, "markdown": markdown, "mode": mode},
                )
                .mappings()
                .one()
            )
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_working_copy_md_edits (working_copy_id, revision, before_revision, "
                    "markdown_before, markdown, ops, receipt, restored_from, chat_session_id, turn_id, key_sha256, "
                    "request_sha256) VALUES (:copy, :revision, :before_revision, :before, :markdown, "
                    "CAST(:ops AS jsonb), CAST(:receipt AS jsonb), :restored_from, :session, :turn, :key, :request)"
                ),
                {
                    "copy": working_copy_id,
                    "revision": row["revision"],
                    "before_revision": expected_revision,
                    "before": before["markdown"],
                    "markdown": markdown,
                    "ops": json.dumps(edit.get("ops") or [], sort_keys=True, ensure_ascii=False),
                    "receipt": json.dumps(edit.get("receipt") or {}, sort_keys=True, ensure_ascii=False),
                    "restored_from": edit.get("restored_from"),
                    "session": edit.get("chat_session_id"),
                    "turn": edit.get("turn_id"),
                    "key": edit.get("key_sha256"),
                    "request": edit.get("request_sha256"),
                },
            )
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_working_copy_md_edits WHERE working_copy_id = :copy AND revision NOT IN "
                    "(SELECT revision FROM artifact_working_copy_md_edits WHERE working_copy_id = :copy "
                    "ORDER BY revision DESC LIMIT :cap)"
                ),
                {"copy": working_copy_id, "cap": MD_EDIT_CAP},
            )
            asset_refs.sync_draft(conn, _owning_artifact(conn, row), working_copy_id, hashes)
        return row

    def edit_by_key(self, working_copy_id: str, key_sha256: str) -> dict[str, Any] | None:
        return self._edit_row(
            f"SELECT {_EDIT_CONTENT} FROM artifact_working_copy_md_edits "
            "WHERE working_copy_id = :copy AND key_sha256 = :key",
            {"copy": working_copy_id, "key": key_sha256},
        )

    def edit_at(self, working_copy_id: str, revision: int) -> dict[str, Any] | None:
        return self._edit_row(
            f"SELECT {_EDIT_CONTENT} FROM artifact_working_copy_md_edits "
            "WHERE working_copy_id = :copy AND revision = :revision",
            {"copy": working_copy_id, "revision": revision},
        )

    def edit_before(self, working_copy_id: str, revision: int) -> dict[str, Any] | None:
        return self._edit_row(
            f"SELECT {_EDIT_CONTENT} FROM artifact_working_copy_md_edits "
            "WHERE working_copy_id = :copy AND before_revision = :revision ORDER BY revision DESC LIMIT 1",
            {"copy": working_copy_id, "revision": revision},
        )

    def _edit_row(self, query: str, params: dict[str, Any]) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(query), params).mappings().first()
        return dict(row) if row else None

    def list_edits(self, working_copy_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_EDIT_SUMMARY}, encode(sha256(convert_to(markdown, 'UTF8')), 'hex') AS markdown_sha256 "
                    "FROM artifact_working_copy_md_edits WHERE working_copy_id = :copy ORDER BY revision DESC"
                ),
                {"copy": working_copy_id},
            ).mappings()
            return [dict(row) for row in rows]

    def clear_edits(self, working_copy_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM artifact_working_copy_md_edits WHERE working_copy_id = :copy"),
                {"copy": working_copy_id},
            )

    def rebase_if_revision(
        self,
        working_copy_id: str,
        owner_user_id: str,
        *,
        expected_revision: int,
        base_version: int,
        title: str | None = None,
        markdown: str | None = None,
        mode: str | None = None,
        guard: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any] | None:
        from src.artifacts import asset_refs

        hashes = asset_refs.draft_hashes(markdown)
        with self._engine.begin() as conn:
            if guard is not None:
                guard(conn)
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE artifact_working_copies
                           SET base_version = :base,
                               title = COALESCE(:title, title),
                               markdown = COALESCE(:markdown, markdown),
                               mode = COALESCE(:mode, mode),
                               revision = revision + 1,
                               updated_at = CURRENT_TIMESTAMP
                         WHERE id = :id AND owner_user_id = :owner AND revision = :expected
                        RETURNING {_LIST_COLUMNS}
                        """
                    ),
                    {
                        "id": working_copy_id,
                        "owner": owner_user_id,
                        "expected": expected_revision,
                        "base": base_version,
                        "title": title,
                        "markdown": markdown,
                        "mode": mode,
                    },
                )
                .mappings()
                .first()
            )
            if row is not None:
                asset_refs.sync_draft(conn, _owning_artifact(conn, dict(row)), working_copy_id, hashes)
        return dict(row) if row else None

    def record_publish(
        self,
        working_copy_id: str,
        owner_user_id: str,
        *,
        revision: int,
        version: int,
        artifact_id: str,
    ) -> dict[str, Any] | None:
        try:
            return self._record_publish(working_copy_id, owner_user_id, revision, version, artifact_id)
        except IntegrityError:
            return None

    def _record_publish(
        self, working_copy_id: str, owner_user_id: str, revision: int, version: int, artifact_id: str
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE artifact_working_copies
                           SET artifact_id = COALESCE(artifact_id, :aid),
                               base_version = GREATEST(COALESCE(base_version, 0), :version),
                               published_revision = :revision,
                               published_version = :version,
                               assistant_chat = CASE
                                   WHEN published_revision IS NULL OR published_revision < :revision
                                   THEN jsonb_build_object(
                                       'generation',
                                       COALESCE((assistant_chat->>'generation')::int, 0) + 1,
                                       'turns',
                                       '[]'::jsonb
                                   )
                                   ELSE assistant_chat
                               END
                         WHERE id = :id AND owner_user_id = :owner
                           AND (published_revision IS NULL OR published_revision <= :revision)
                        RETURNING {_COLUMNS}
                        """
                    ),
                    {
                        "id": working_copy_id,
                        "owner": owner_user_id,
                        "aid": artifact_id,
                        "revision": revision,
                        "version": version,
                    },
                )
                .mappings()
                .first()
            )
            if row is not None:
                conn.execute(
                    sa.text("DELETE FROM artifact_working_copy_md_edits WHERE working_copy_id = :id"),
                    {"id": working_copy_id},
                )
        return dict(row) if row else None

    def read_chat(self, working_copy_id: str, owner_user_id: str) -> tuple[bool, Any]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT assistant_chat FROM artifact_working_copies WHERE id = :id AND owner_user_id = :owner"),
                {"id": working_copy_id, "owner": owner_user_id},
            ).first()
        return (False, None) if row is None else (True, row[0])

    def mutate_chat(
        self, working_copy_id: str, owner_user_id: str, change: Callable[[Any], tuple[Any, Any]]
    ) -> tuple[bool, Any]:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT assistant_chat FROM artifact_working_copies "
                    "WHERE id = :id AND owner_user_id = :owner FOR UPDATE"
                ),
                {"id": working_copy_id, "owner": owner_user_id},
            ).first()
            if row is None:
                return False, None
            updated, result = change(row[0])
            if updated is not None:
                conn.execute(
                    sa.text("UPDATE artifact_working_copies SET assistant_chat = CAST(:chat AS jsonb) WHERE id = :id"),
                    {"id": working_copy_id, "chat": json.dumps(updated, ensure_ascii=False)},
                )
        return True, result

    def delete(self, working_copy_id: str, owner_user_id: str, expected_revision: int | None = None) -> bool:
        guard = "" if expected_revision is None else " AND revision = :rev AND published_revision IS NULL"
        params: dict[str, Any] = {"id": working_copy_id, "owner": owner_user_id}
        if expected_revision is not None:
            params["rev"] = int(expected_revision)
        from src.artifacts import asset_refs

        with self._engine.begin() as conn:
            removed = (
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_working_copies WHERE id = :id AND owner_user_id = :owner"
                        f"{guard} RETURNING id, artifact_id, parent_working_copy_id"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            for gone in removed:
                asset_refs.release_draft(conn, _owning_artifact(conn, dict(gone)), str(gone["id"]))
        return bool(removed)
