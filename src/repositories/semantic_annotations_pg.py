from __future__ import annotations

import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.models.semantic_annotations import SemanticAnnotation

ACTIVE = "active"
SUSPENDED = "suspended"
ORPHANED = "orphaned"
RETIRED = "retired"
SUPERSEDED = "superseded"
LIVE_STATUSES = (ACTIVE, SUSPENDED)
OPS = ("append_caveat", "replace_text")


def _annotation_id() -> str:
    return f"sann_{secrets.token_hex(8)}"


class SemanticAnnotationsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = SemanticAnnotation.__table__

    @contextmanager
    def _conn(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as owned:
            yield owned

    def create(
        self,
        *,
        model_id: str,
        model_source: str,
        model_source_ref: str | None,
        model_slug: str,
        address: str,
        upstream_id: str | None,
        op: str,
        text: str,
        base_text: str,
        base_hash: str,
        proposal_id: str | None,
        created_by: str | None,
        supersedes_id: str | None = None,
        conn: Connection | None = None,
    ) -> dict:
        annotation_id = _annotation_id()
        with self._conn(conn) as c:
            c.execute(
                sa.insert(self._table).values(
                    id=annotation_id,
                    model_id=model_id,
                    model_source=model_source,
                    model_source_ref=model_source_ref,
                    model_slug=model_slug,
                    address=address,
                    upstream_id=upstream_id,
                    op=op,
                    text=text,
                    base_text=base_text,
                    base_hash=base_hash,
                    proposal_id=proposal_id,
                    supersedes_id=supersedes_id,
                    created_by=created_by,
                )
            )
            row = c.execute(sa.select(self._table).where(self._table.c.id == annotation_id)).first()
            return dict(row._mapping)

    def get(self, annotation_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(self._table).where(self._table.c.id == annotation_id)).first()
            return dict(row._mapping) if row is not None else None

    def list(self, *, model_id: str | None = None, status: str | None = None, limit: int = 200) -> list[dict]:
        stmt = sa.select(self._table).order_by(self._table.c.created_at.desc(), self._table.c.id).limit(limit)
        if model_id is not None:
            stmt = stmt.where(self._table.c.model_id == model_id)
        if status is not None:
            stmt = stmt.where(self._table.c.status == status)
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def live_by_model(
        self, model_ids: Sequence[str], *, statuses: Sequence[str] = (ACTIVE,)
    ) -> dict[str, list[dict]]:
        if not model_ids:
            return {}
        stmt = (
            sa.select(self._table)
            .where(self._table.c.model_id.in_(list(model_ids)), self._table.c.status.in_(list(statuses)))
            .order_by(self._table.c.created_at, self._table.c.id)
        )
        grouped: dict[str, list[dict]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt):
                data = dict(row._mapping)
                grouped.setdefault(data["model_id"], []).append(data)
        return grouped

    def lock(self, annotation_id: str, *, conn: Connection) -> dict | None:
        row = conn.execute(
            sa.select(self._table).where(self._table.c.id == annotation_id).with_for_update()
        ).first()
        return dict(row._mapping) if row is not None else None

    def set_status(
        self, annotation_id: str, *, status: str, reason: str | None = None, conn: Connection | None = None
    ) -> bool:
        with self._conn(conn) as c:
            result = c.execute(
                sa.update(self._table)
                .where(self._table.c.id == annotation_id, self._table.c.status.in_(LIVE_STATUSES))
                .values(status=status, status_reason=reason, status_changed_at=sa.func.now())
            )
            return result.rowcount == 1

    def has_live_replace(self, address: str, *, conn: Connection | None = None) -> bool:
        stmt = sa.select(self._table.c.id).where(
            sa.func.lower(self._table.c.address) == sa.func.lower(address),
            self._table.c.op == "replace_text",
            self._table.c.status.in_(LIVE_STATUSES),
        )
        with self._conn(conn) as c:
            return c.execute(stmt).first() is not None

    def live_for_scope(self, source: str, source_ref: str | None) -> list[dict]:
        ref = self._table.c.model_source_ref
        stmt = sa.select(self._table).where(
            self._table.c.model_source == source,
            ref.is_(None) if source_ref is None else ref == source_ref,
            self._table.c.status.in_(LIVE_STATUSES),
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def mark_model_missing(self, annotation_ids: Sequence[str]) -> int:
        if not annotation_ids:
            return 0
        stmt = (
            sa.update(self._table)
            .where(
                self._table.c.id.in_(list(annotation_ids)),
                self._table.c.status.in_(LIVE_STATUSES),
                self._table.c.model_missing_since.is_(None),
            )
            .values(model_missing_since=sa.func.now())
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount

    def clear_model_missing(self, annotation_ids: Sequence[str]) -> int:
        if not annotation_ids:
            return 0
        stmt = (
            sa.update(self._table)
            .where(self._table.c.id.in_(list(annotation_ids)), self._table.c.model_missing_since.is_not(None))
            .values(model_missing_since=None)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).rowcount
