from __future__ import annotations

import builtins
import json
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.artifacts.properties import as_map


class AliasCollision(ValueError):
    pass


class ArtifactPagesPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def list(self, artifact_id: str, *, include_trashed: bool = False) -> builtins.list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM artifact_pages WHERE artifact_id = :id AND kind = 'page' AND head_version IS NOT NULL AND (:trash OR trashed_at IS NULL) ORDER BY position, created_at, id"
                ),
                {"id": artifact_id, "trash": include_trashed},
            ).mappings()
            return [dict(row) for row in rows]

    def has_any(self, artifact_id: str) -> bool:
        with self.engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM artifact_pages WHERE artifact_id = :id AND kind = 'page' "
                        "AND head_version IS NOT NULL AND trashed_at IS NULL)"
                    ),
                    {"id": artifact_id},
                ).scalar()
            )

    def get(
        self,
        artifact_id: str,
        page_id: str,
        *,
        conn: Connection | None = None,
        lock: bool = False,
        share: bool = False,
    ) -> dict[str, Any] | None:
        if conn is None:
            with self.engine.connect() as opened:
                return self.get(artifact_id, page_id, conn=opened)
        row = (
            conn.execute(
                sa.text(
                    "SELECT * FROM artifact_pages WHERE artifact_id = :artifact AND id = :page AND kind = 'page'"
                    + (" FOR UPDATE" if lock else " FOR SHARE" if share else "")
                ),
                {"artifact": artifact_id, "page": page_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def get_many(self, page_ids: builtins.list[str]) -> dict[str, dict[str, Any]]:
        if not page_ids:
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, artifact_id, title, head_version, trashed_at FROM artifact_pages "
                    "WHERE id = ANY(CAST(:ids AS varchar[])) AND kind = 'page'"
                ),
                {"ids": builtins.list(dict.fromkeys(page_ids))},
            ).mappings()
            return {str(row["id"]): dict(row) for row in rows}

    def hidden_page_ids(self, artifact_id: str) -> builtins.set[str]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id FROM artifact_pages WHERE artifact_id = :id AND kind = 'page' "
                    "AND (trashed_at IS NOT NULL OR head_version IS NULL)"
                ),
                {"id": artifact_id},
            )
            return {str(r[0]) for r in rows}

    def sidebar_pages(
        self, artifact_id: str, current_id: str | None, budget: int
    ) -> tuple[builtins.list[dict[str, Any]], bool]:
        if budget < 1:
            raise ValueError("Invalid page tree budget")
        cols = (
            "p.id, p.artifact_id, p.title, p.position, p.head_version, p.parent_page_id, p.tree_position, "
            "p.created_at, p.trashed_at"
        )
        live = (
            "p.artifact_id = :a AND p.kind = 'page' AND p.head_version IS NOT NULL AND p.trashed_at IS NULL"
        )
        order = "(p.tree_position IS NULL), p.tree_position, p.position, p.created_at, p.id"
        with self.engine.connect() as conn:
            every = [
                dict(r)
                for r in conn.execute(
                    sa.text(f"SELECT {cols} FROM artifact_pages p WHERE {live} ORDER BY {order} LIMIT :n"),
                    {"a": artifact_id, "n": budget + 1},
                ).mappings()
            ]
            if len(every) <= budget:
                return every, False
            chain: builtins.list[str] = []
            if current_id:
                chain = [
                    r[0]
                    for r in conn.execute(
                        sa.text(
                            "WITH RECURSIVE up AS (SELECT id, parent_page_id, 1 AS d FROM artifact_pages "
                            "WHERE artifact_id = :a AND id = :c UNION ALL "
                            "SELECT p.id, p.parent_page_id, up.d + 1 FROM artifact_pages p "
                            "JOIN up ON p.id = up.parent_page_id AND p.artifact_id = :a WHERE up.d < 31) "
                            "SELECT id FROM up"
                        ),
                        {"a": artifact_id, "c": current_id},
                    )
                ]
            picked: dict[str, dict[str, Any]] = {}
            if chain:
                for r in conn.execute(
                    sa.text(f"SELECT {cols} FROM artifact_pages p WHERE {live} AND p.id = ANY(:ids) ORDER BY {order}"),
                    {"a": artifact_id, "ids": chain},
                ).mappings():
                    picked[r["id"]] = dict(r)
            truncated = False
            tiers: builtins.list[tuple[str, dict[str, Any]]] = []
            if chain:
                tiers.append(("p.parent_page_id = :t", {"t": chain[0]}))
                tiers.append(("p.parent_page_id = ANY(:t)", {"t": chain}))
            tiers.append(("p.parent_page_id IS NULL", {}))
            for condition, extra in tiers:
                room = max(0, budget - len(picked))
                rows = conn.execute(
                    sa.text(
                        f"SELECT {cols} FROM artifact_pages p WHERE {live} AND {condition} "
                        f"AND p.id <> ALL(:have) ORDER BY {order} LIMIT :n"
                    ),
                    {"a": artifact_id, "have": builtins.list(picked), "n": room + 1, **extra},
                ).mappings()
                fetched = [dict(r) for r in rows]
                if len(fetched) > room:
                    truncated = True
                for r in fetched[:room]:
                    picked[r["id"]] = r
            return builtins.list(picked.values()), truncated

    def navigation_pages(
        self, artifact_id: str, *, limit: int = 50, offset: int = 0, tree: bool = False
    ) -> tuple[builtins.list[dict[str, Any]], bool]:
        if not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            raise ValueError("Invalid artifact page navigation page")
        if tree:
            from src.artifacts import page_tree

            with self.engine.connect() as conn:
                every = [
                    dict(row)
                    for row in conn.execute(
                        sa.text(
                            "SELECT p.id, p.artifact_id, p.title, p.position, p.head_version, p.parent_page_id, "
                            "p.tree_position, p.created_at FROM artifact_pages p "
                            "JOIN artifact_page_versions v ON v.page_id = p.id AND v.number = p.head_version "
                            "WHERE p.artifact_id = :id AND p.kind = 'page' AND p.trashed_at IS NULL "
                            "AND v.state = 'live'"
                        ),
                        {"id": artifact_id},
                    ).mappings()
                ]
            ordered = page_tree.depth_first(every)
            context, chunk = page_tree.window(ordered, offset, limit)
            return [dict(r) for r in (*context, *chunk)], offset + limit < len(ordered)
        with self.engine.connect() as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT p.id, p.artifact_id, p.title, p.position, p.head_version FROM artifact_pages p "
                        "JOIN artifact_page_versions v ON v.page_id = p.id AND v.number = p.head_version "
                        "WHERE p.artifact_id = :id AND p.kind = 'page' AND p.trashed_at IS NULL AND v.state = 'live' "
                        "ORDER BY p.position, p.created_at, p.id LIMIT :limit OFFSET :offset"
                    ),
                    {"id": artifact_id, "limit": limit + 1, "offset": offset},
                ).mappings()
            ]
        return rows[:limit], len(rows) > limit

    def get_by_id(self, page_id: str, *, conn: Connection | None = None, lock: bool = False) -> dict[str, Any] | None:
        if conn is None:
            with self.engine.connect() as opened:
                return self.get_by_id(page_id, conn=opened)
        row = (
            conn.execute(
                sa.text(
                    "SELECT * FROM artifact_pages WHERE id = :page AND kind = 'page'" + (" FOR UPDATE" if lock else "")
                ),
                {"page": page_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def tree_rows(self, conn: Connection, artifact_id: str) -> builtins.list[dict[str, Any]]:
        return [
            dict(row)
            for row in conn.execute(
                sa.text(
                    "SELECT id, parent_page_id, tree_position, position, created_at, trashed_at, head_version "
                    "FROM artifact_pages WHERE artifact_id = :artifact AND kind = 'page'"
                ),
                {"artifact": artifact_id},
            ).mappings()
        ]

    def set_parent(self, conn: Connection, artifact_id: str, page_id: str, parent_page_id: str | None) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_pages SET parent_page_id = :parent WHERE artifact_id = :artifact AND id = :page AND kind = 'page'"
            ),
            {"parent": parent_page_id, "artifact": artifact_id, "page": page_id},
        )

    def promote_children(self, conn: Connection, artifact_id: str, page_id: str, new_parent: str | None) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_pages SET parent_page_id = :parent WHERE artifact_id = :artifact "
                "AND parent_page_id = :page AND kind = 'page' AND trashed_at IS NULL"
            ),
            {"parent": new_parent, "artifact": artifact_id, "page": page_id},
        )

    def set_tree_positions(self, conn: Connection, artifact_id: str, ordered_ids: builtins.list[str]) -> None:
        if not ordered_ids:
            return
        conn.execute(
            sa.text(
                "UPDATE artifact_pages SET tree_position = :position WHERE artifact_id = :artifact AND id = :page AND kind = 'page'"
            ),
            [{"position": index, "artifact": artifact_id, "page": page} for index, page in enumerate(ordered_ids)],
        )

    def set_position(self, conn: Connection, page_id: str, position: int) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_pages SET position = :position WHERE id = :page AND kind = 'page' AND head_version IS NULL"
            ),
            {"position": position, "page": page_id},
        )

    def version_tokens(self, page_id: str, *, conn: Connection | None = None) -> builtins.list[dict[str, Any]]:
        if conn is None:
            with self.engine.connect() as opened:
                return self.version_tokens(page_id, conn=opened)
        return [
            dict(row)
            for row in conn.execute(
                sa.text("SELECT number, state, publish_token FROM artifact_page_versions WHERE page_id = :id"),
                {"id": page_id},
            ).mappings()
        ]

    def create(
        self,
        artifact_id: str,
        title: str,
        *,
        page_id: str | None = None,
        position: int = 0,
        parent_page_id: str | None = None,
        conn: Connection | None = None,
    ) -> dict[str, Any]:
        if conn is None:
            with self.engine.begin() as opened:
                return self.create(
                    artifact_id, title, page_id=page_id, position=position, parent_page_id=parent_page_id, conn=opened
                )
        if page_id is not None:
            conn.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :artifact FOR UPDATE"), {"artifact": artifact_id})
        if page_id is not None and self.alias_target(artifact_id, page_id, conn=conn) is not None:
            raise AliasCollision(f"page id {page_id} is already an alias in this artifact")
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_pages (id, artifact_id, title, position, parent_page_id) "
                    "VALUES (:id, :artifact, :title, :position, :parent) RETURNING *"
                ),
                {
                    "id": page_id or "ap_" + uuid4().hex,
                    "artifact": artifact_id,
                    "title": title,
                    "position": position,
                    "parent": parent_page_id,
                },
            )
            .mappings()
            .one()
        )
        return dict(row)

    def alias_target(self, artifact_id: str, alias: str, *, conn: Connection | None = None) -> str | None:
        if conn is None:
            with self.engine.connect() as opened:
                return self.alias_target(artifact_id, alias, conn=opened)
        return conn.execute(
            sa.text("SELECT page_id FROM artifact_page_aliases WHERE artifact_id = :artifact AND alias = :alias"),
            {"artifact": artifact_id, "alias": alias},
        ).scalar()

    def add_aliases(self, conn: Connection, artifact_id: str, page_id: str, aliases: builtins.list[str]) -> None:
        conn.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :artifact FOR UPDATE"), {"artifact": artifact_id})
        for alias in aliases:
            taken = conn.execute(
                sa.text("SELECT 1 FROM artifact_pages WHERE artifact_id = :artifact AND id = :alias"),
                {"artifact": artifact_id, "alias": alias},
            ).first()
            if taken is not None:
                raise AliasCollision(f"page alias {alias} equals a page id of this artifact")
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_page_aliases (artifact_id, alias, page_id, created_at) "
                    "VALUES (:artifact, :alias, :page, clock_timestamp()) ON CONFLICT DO NOTHING"
                ),
                {"artifact": artifact_id, "alias": alias, "page": page_id},
            )
            if self.alias_target(artifact_id, alias, conn=conn) != page_id:
                raise AliasCollision(f"page alias {alias} already points at another page")

    def versions(self, page_id: str) -> builtins.list[dict[str, Any]]:
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_page_versions WHERE page_id = :id AND state = 'live' ORDER BY number DESC"
                    ),
                    {"id": page_id},
                ).mappings()
            ]

    def version(self, page_id: str, number: int) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_page_versions WHERE page_id = :id AND number = :number AND state = 'live'"
                    ),
                    {"id": page_id, "number": number},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def receipt(self, page_id: str, token: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM artifact_page_versions WHERE page_id = :id AND publish_token = :token"),
                    {"id": page_id, "token": token},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def has_reserved(self, page_id: str) -> bool:
        with self.engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM artifact_page_versions WHERE page_id = :id AND state = 'reserved')"
                    ),
                    {"id": page_id},
                ).scalar()
            )

    def list_live_versions_by_token_prefix(self, page_id: str, prefix: str) -> builtins.list[dict[str, Any]]:
        with self.engine.connect() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT * FROM artifact_page_versions WHERE page_id = :id AND state = 'live' "
                        "AND publish_token IS NOT NULL AND starts_with(publish_token, :p) ORDER BY number DESC"
                    ),
                    {"id": page_id, "p": prefix},
                ).mappings()
            ]

    def trash(
        self, artifact_id: str, page_id: str, *, trashed: bool, conn: Connection | None = None
    ) -> dict[str, Any] | None:
        if conn is None:
            with self.engine.begin() as opened:
                return self.trash(artifact_id, page_id, trashed=trashed, conn=opened)
        row = (
            conn.execute(
                sa.text(
                    "UPDATE artifact_pages SET trashed_at = CASE WHEN :trashed THEN now() ELSE NULL END, updated_at = now() WHERE artifact_id = :artifact AND id = :id AND kind = 'page' AND head_version IS NOT NULL RETURNING *"
                ),
                {"id": page_id, "artifact": artifact_id, "trashed": trashed},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def reserve(
        self,
        conn: Connection,
        *,
        page_id: str,
        number: int,
        title: str,
        note: str | None,
        base_version: int,
        author_user_id: str | None,
        author_agent_id: str | None,
        html_key: str,
        source_key: str,
        publish_token: str | None,
        source_type: str = "markdown",
        summary: str | None = None,
        keywords: builtins.list[str] | None = None,
        summary_source: str | None = None,
        inherit_keywords: bool = False,
        properties: dict[str, Any] | None = None,
    ) -> None:
        conn.execute(
            sa.text("UPDATE artifact_pages SET latest_version = :number WHERE id = :page AND kind = 'page'"),
            {"number": number, "page": page_id},
        )
        if inherit_keywords and keywords is None:
            served = conn.execute(
                sa.text(
                    "SELECT v.keywords FROM artifact_pages p JOIN artifact_page_versions v "
                    "ON v.page_id = p.id AND v.number = p.head_version AND v.state = 'live' WHERE p.id = :page"
                ),
                {"page": page_id},
            ).first()
            if served is not None and served[0]:
                keywords = builtins.list(served[0])
        if properties is None:
            inherited = (
                conn.execute(
                    sa.text("SELECT properties FROM artifact_page_versions WHERE page_id = :page AND number = :base"),
                    {"page": page_id, "base": base_version},
                ).scalar()
                if base_version
                else None
            )
            properties = as_map(inherited)
        conn.execute(
            sa.text(
                "INSERT INTO artifact_page_versions (page_id, number, title, note, base_version, author_user_id, author_agent_id, html_key, source_key, source_type, publish_token, summary, keywords, summary_source, properties) VALUES (:page_id, :number, :title, :note, :base_version, :author_user_id, :author_agent_id, :html_key, :source_key, :source_type, :publish_token, :summary, CAST(:keywords AS jsonb), :summary_source, CAST(:properties AS jsonb))"
            ),
            {
                "properties": json.dumps(properties),
                "page_id": page_id,
                "number": number,
                "title": title,
                "note": note,
                "base_version": base_version,
                "author_user_id": author_user_id,
                "author_agent_id": author_agent_id,
                "html_key": html_key,
                "source_key": source_key,
                "source_type": source_type,
                "publish_token": publish_token,
                "summary": summary,
                "keywords": json.dumps(keywords) if keywords is not None else None,
                "summary_source": summary_source if summary else None,
            },
        )

    def finalize(
        self,
        conn: Connection,
        page_id: str,
        number: int,
        *,
        html_bytes: int,
        source_bytes: int,
        html_sha256: str,
        title: str,
        stamp_edit: bool = False,
    ) -> bool:
        result = conn.execute(
            sa.text(
                "UPDATE artifact_page_versions SET state = 'live', html_bytes = :html_bytes, source_bytes = :source_bytes, html_sha256 = :sha, finalized_at = now() WHERE page_id = :page AND number = :number AND state = 'reserved'"
            ),
            {
                "html_bytes": html_bytes,
                "source_bytes": source_bytes,
                "sha": html_sha256,
                "page": page_id,
                "number": number,
            },
        )
        if not result.rowcount:
            return False
        conn.execute(
            sa.text(
                "UPDATE artifact_pages SET head_version = :number, title = :title, updated_at = now() WHERE id = :page AND kind = 'page' AND (head_version IS NULL OR head_version < :number)"
            ),
            {"number": number, "page": page_id, "title": title},
        )
        if stamp_edit:
            conn.execute(
                sa.text(
                    "UPDATE artifact_pages SET last_edited_at = now() "
                    "WHERE id = :page AND kind = 'page' AND original_updated_at IS NOT NULL"
                ),
                {"page": page_id},
            )
        return True

    def set_import_meta(
        self,
        conn: Connection,
        page_id: str,
        number: int,
        *,
        author_name: str | None,
        created_at: Any,
        original_id: str,
    ) -> None:
        conn.execute(
            sa.text(
                "UPDATE artifact_page_versions SET imported_author_name = :author, imported_created_at = :created, "
                "imported_original_id = :original WHERE page_id = :page AND number = :number"
            ),
            {"page": page_id, "number": number, "author": author_name, "created": created_at, "original": original_id},
        )

    def abort(self, conn: Connection, page_id: str, number: int) -> None:
        conn.execute(
            sa.text(
                "DELETE FROM artifact_page_versions WHERE page_id = :page AND number = :number AND state = 'reserved'"
            ),
            {"page": page_id, "number": number},
        )

    def delete_empty(self, artifact_id: str, page_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_pages WHERE artifact_id = :artifact AND id = :page AND kind = 'page' AND head_version IS NULL AND NOT EXISTS (SELECT 1 FROM artifact_page_versions WHERE page_id = :page)"
                ),
                {"artifact": artifact_id, "page": page_id},
            )
