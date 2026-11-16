from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_META_COLS = (
    "artifact_id, engine_version, revision, generation, base_version, cell_count, tabs, updated_by_user_id, "
    "updated_by_agent_id, updated_at, published_revision, published_generation, published_version"
)
_ALL_COLS = f"{_META_COLS}, workbook_xlsx, workbook_native"
_WORKBOOK_COLUMN = {"native": "workbook_native", "xlsx": "workbook_xlsx"}


def _row(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("workbook_xlsx", "workbook_native", "diff"):
        if out.get(key) is not None:
            out[key] = bytes(out[key])
    return out


class ArtifactSheetDraftsPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def get(self, artifact_id: str, *, workbook: bool = False) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            return self.get_in(conn, artifact_id, workbook=workbook)

    def get_in(
        self, conn: Connection, artifact_id: str, *, workbook: bool = False, for_update: bool = False
    ) -> dict[str, Any] | None:
        columns = _ALL_COLS if workbook else _META_COLS
        lock = " FOR UPDATE" if for_update else ""
        row = (
            conn.execute(
                sa.text(f"SELECT {columns} FROM artifact_sheet_drafts WHERE artifact_id = :a{lock}"),
                {"a": artifact_id},
            )
            .mappings()
            .first()
        )
        return _row(row)

    def read_workbook(self, artifact_id: str, fmt: str) -> dict[str, Any] | None:
        column = _WORKBOOK_COLUMN[fmt]
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT revision, generation, engine_version, {column} AS workbook "
                        "FROM artifact_sheet_drafts WHERE artifact_id = :a"
                    ),
                    {"a": artifact_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return {**dict(row), "workbook": bytes(row["workbook"])}

    def insert_seed(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        workbook_xlsx: bytes,
        workbook_native: bytes,
        engine_version: str,
        base_version: int,
        cell_count: int,
        tabs: list[dict[str, Any]],
        user_id: str | None,
        agent_id: str | None,
    ) -> bool:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO artifact_sheet_drafts (artifact_id, workbook_xlsx, workbook_native, engine_version, "
                "revision, generation, base_version, cell_count, tabs, updated_by_user_id, updated_by_agent_id) "
                "VALUES (:a, :x, :n, :e, 1, 1, :b, :c, CAST(:t AS jsonb), :u, :g) "
                "ON CONFLICT (artifact_id) DO NOTHING RETURNING artifact_id"
            ),
            {
                "a": artifact_id,
                "x": workbook_xlsx,
                "n": workbook_native,
                "e": engine_version,
                "b": int(base_version),
                "c": int(cell_count),
                "t": json.dumps(tabs),
                "u": user_id,
                "g": agent_id,
            },
        ).first()
        return inserted is not None

    def advance(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        expected_revision: int,
        generation: int,
        workbook_xlsx: bytes,
        workbook_native: bytes,
        cell_count: int,
        tabs: list[dict[str, Any]],
        user_id: str | None,
        agent_id: str | None,
    ) -> int | None:
        revision = conn.execute(
            sa.text(
                "UPDATE artifact_sheet_drafts SET workbook_xlsx = :x, workbook_native = :n, revision = revision + 1, "
                "cell_count = :c, tabs = CAST(:t AS jsonb), updated_by_user_id = :u, updated_by_agent_id = :g, "
                "updated_at = now() "
                "WHERE artifact_id = :a AND revision = :r AND generation = :gen RETURNING revision"
            ),
            {
                "a": artifact_id,
                "r": int(expected_revision),
                "gen": int(generation),
                "x": workbook_xlsx,
                "n": workbook_native,
                "c": int(cell_count),
                "t": json.dumps(tabs),
                "u": user_id,
                "g": agent_id,
            },
        ).scalar()
        return None if revision is None else int(revision)

    def replace(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        expected_revision: int,
        generation: int,
        user_id: str | None,
        agent_id: str | None,
        base_version: int | None = None,
        workbook_xlsx: bytes | None = None,
        workbook_native: bytes | None = None,
        engine_version: str | None = None,
        cell_count: int | None = None,
        tabs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "UPDATE artifact_sheet_drafts SET "
                    "workbook_xlsx = COALESCE(CAST(:x AS bytea), workbook_xlsx), "
                    "workbook_native = COALESCE(CAST(:n AS bytea), workbook_native), "
                    "engine_version = COALESCE(CAST(:e AS varchar), engine_version), "
                    "cell_count = COALESCE(CAST(:c AS integer), cell_count), "
                    "tabs = COALESCE(CAST(:t AS jsonb), tabs), "
                    "base_version = COALESCE(CAST(:b AS integer), base_version), "
                    "revision = revision + 1, generation = generation + 1, "
                    "updated_by_user_id = :u, updated_by_agent_id = :g, updated_at = now() "
                    "WHERE artifact_id = :a AND revision = :r AND generation = :gen "
                    "RETURNING revision, generation, base_version"
                ),
                {
                    "a": artifact_id,
                    "r": int(expected_revision),
                    "gen": int(generation),
                    "x": workbook_xlsx,
                    "n": workbook_native,
                    "e": engine_version,
                    "c": cell_count,
                    "t": None if tabs is None else json.dumps(tabs),
                    "b": base_version,
                    "u": user_id,
                    "g": agent_id,
                },
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        conn.execute(sa.text("DELETE FROM artifact_sheet_draft_changes WHERE artifact_id = :a"), {"a": artifact_id})
        return dict(row)

    def record_publish(
        self, conn: Connection, artifact_id: str, *, generation: int, revision: int, version: int
    ) -> bool:
        updated = conn.execute(
            sa.text(
                "UPDATE artifact_sheet_drafts SET base_version = :v, published_revision = :r, "
                "published_generation = :gen, published_version = :v "
                "WHERE artifact_id = :a AND generation = :gen AND (published_version IS NULL OR published_version < :v) "
                "RETURNING artifact_id"
            ),
            {"a": artifact_id, "gen": int(generation), "r": int(revision), "v": int(version)},
        ).first()
        return updated is not None

    def publish_state(self, artifact_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT d.revision, d.generation, d.base_version, d.published_revision, "
                        "(SELECT max(v.number) FROM artifact_versions v WHERE v.artifact_id = d.artifact_id "
                        "AND v.state = 'live') AS latest_live, "
                        "(SELECT max(v.number) FROM artifact_versions v WHERE v.artifact_id = d.artifact_id "
                        "AND v.state = 'reserved') AS newest_reserved "
                        "FROM artifact_sheet_drafts d WHERE d.artifact_id = :a"
                    ),
                    {"a": artifact_id},
                )
                .mappings()
                .first()
            )
        return None if row is None else dict(row)

    def find_change(self, conn: Connection, artifact_id: str, mutation_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "SELECT revision, generation, diff_bytes FROM artifact_sheet_draft_changes "
                    "WHERE artifact_id = :a AND mutation_id = :m"
                ),
                {"a": artifact_id, "m": mutation_id},
            )
            .mappings()
            .first()
        )
        return None if row is None else dict(row)

    def receipt(self, artifact_id: str, mutation_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            return self.find_change(conn, artifact_id, mutation_id)

    def insert_change(
        self,
        conn: Connection,
        artifact_id: str,
        *,
        revision: int,
        generation: int,
        mutation_id: str,
        diff: bytes,
        user_id: str | None,
        agent_id: str | None,
    ) -> bool:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO artifact_sheet_draft_changes (artifact_id, revision, generation, mutation_id, diff, "
                "diff_bytes, actor_user_id, actor_agent_id) VALUES (:a, :r, :gen, :m, :d, :b, :u, :g) "
                "ON CONFLICT (artifact_id, mutation_id) DO NOTHING RETURNING revision"
            ),
            {
                "a": artifact_id,
                "r": int(revision),
                "gen": int(generation),
                "m": mutation_id,
                "d": diff,
                "b": len(diff),
                "u": user_id,
                "g": agent_id,
            },
        ).first()
        return inserted is not None

    def trim_changes(self, conn: Connection, artifact_id: str, *, max_rows: int, max_bytes: int) -> int:
        result = conn.execute(
            sa.text(
                "DELETE FROM artifact_sheet_draft_changes WHERE artifact_id = :a AND revision < COALESCE(("
                "SELECT min(revision) FROM (SELECT revision, row_number() OVER (ORDER BY revision DESC) AS n, "
                "sum(diff_bytes) OVER (ORDER BY revision DESC) AS total FROM artifact_sheet_draft_changes "
                "WHERE artifact_id = :a) kept WHERE kept.n <= :rows AND (kept.total <= :bytes OR kept.n = 1)), 2147483647)"
            ),
            {"a": artifact_id, "rows": int(max_rows), "bytes": int(max_bytes)},
        )
        return int(result.rowcount or 0)

    def changes_since(self, artifact_id: str, since: int) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT d.revision AS draft_revision, d.generation AS draft_generation, "
                        "d.engine_version AS engine_version, c.revision AS revision, c.generation AS generation, "
                        "c.diff AS diff FROM artifact_sheet_drafts d LEFT JOIN artifact_sheet_draft_changes c "
                        "ON c.artifact_id = d.artifact_id AND c.generation = d.generation AND c.revision > :since "
                        "WHERE d.artifact_id = :a ORDER BY c.revision"
                    ),
                    {"a": artifact_id, "since": int(since)},
                )
                .mappings()
                .all()
            )
        return [_row(r) or {} for r in rows]
