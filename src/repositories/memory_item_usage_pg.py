from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible
from src.corporate_memory.scope import MemoryReader
from src.models.memory_items import MemoryItem, MemoryItemRevision, MemoryItemUsage
from src.models.session_facets import SessionFacet

DELIVERED = "delivered"
RETRIEVED = "retrieved"
USAGE_KINDS = (DELIVERED, RETRIEVED)
_CHUNK = 500
_THREAD_LOCK_NAMESPACE = 4330
SOURCES_TIMEOUT_MS = 15_000


class MemoryItemUsagePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._usage = MemoryItemUsage.__table__
        self._items = MemoryItem.__table__
        self._facets = SessionFacet.__table__

    def record(
        self,
        *,
        source: str,
        thread_id: str,
        kind: str,
        refs: Sequence[tuple[str, int]],
        user_id: str | None = None,
        bind_to_user: bool = False,
    ) -> int:
        if kind not in USAGE_KINDS:
            raise ValueError(f"unknown_usage_kind:{kind}")
        wanted = list(dict.fromkeys((str(item_id), int(revision)) for item_id, revision in refs))
        if not wanted or not source or not thread_id:
            return 0
        with self._engine.begin() as conn:
            if bind_to_user:
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(:ns, hashtext(:thread))"),
                    {"ns": _THREAD_LOCK_NAMESPACE, "thread": f"{source}:{thread_id}"},
                )
                if self._written_by_someone_else(conn, source, thread_id, user_id):
                    return 0
            known = {
                row[0]
                for row in conn.execute(
                    sa.select(self._items.c.id).where(
                        self._items.c.id.in_([item_id for item_id, _ in wanted]), visible(self._items)
                    )
                )
            }
            rows = [
                {
                    "source": source,
                    "thread_id": thread_id,
                    "item_id": item_id,
                    "revision": revision,
                    "kind": kind,
                    "user_id": user_id,
                }
                for item_id, revision in wanted
                if item_id in known
            ]
            if not rows:
                return 0
            inserted = conn.execute(
                pg_insert(self._usage).values(rows).on_conflict_do_nothing().returning(self._usage.c.item_id)
            )
            return len(inserted.fetchall())

    def _written_by_someone_else(self, conn: sa.Connection, source: str, thread_id: str, user_id: str | None) -> bool:
        usage = self._usage
        stmt = sa.select(sa.literal(1)).where(
            usage.c.source == source,
            usage.c.thread_id == thread_id,
            usage.c.user_id.is_distinct_from(user_id),
            visible(usage),
        )
        return conn.execute(stmt.limit(1)).first() is not None

    def delete_threads(
        self, keys: Sequence[tuple[str, str]], *, user_id: str | None = None, user_ids: Sequence[str] | None = None
    ) -> int:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        usage = self._usage
        deleted = 0
        with self._engine.begin() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                stmt = sa.delete(usage).where(sa.tuple_(usage.c.source, usage.c.thread_id).in_(chunk))
                if user_id is not None:
                    stmt = stmt.where(usage.c.user_id == user_id)
                if user_ids is not None:
                    stmt = stmt.where(usage.c.user_id.in_(list(user_ids)))
                deleted += conn.execute(stmt).rowcount or 0
        return deleted

    def items_by_conversation(
        self, keys: Sequence[tuple[str, str]], *, reader: MemoryReader
    ) -> dict[tuple[str, str], set[str]]:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        usage = self._usage
        found: dict[tuple[str, str], set[str]] = {}
        with self._engine.connect() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                stmt = (
                    sa.select(usage.c.source, usage.c.thread_id, usage.c.item_id)
                    .where(
                        sa.tuple_(usage.c.source, usage.c.thread_id).in_(chunk),
                        visible(usage),
                        self._visible_item(reader),
                    )
                    .distinct()
                )
                for source, thread_id, item_id in conn.execute(stmt):
                    found.setdefault((source, thread_id), set()).add(item_id)
        return found

    def kinds_by_conversation(
        self, keys: Sequence[tuple[str, str]], *, reader: MemoryReader
    ) -> dict[tuple[str, str], dict[str, set[str]]]:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        usage = self._usage
        found: dict[tuple[str, str], dict[str, set[str]]] = {}
        with self._engine.connect() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                stmt = (
                    sa.select(usage.c.source, usage.c.thread_id, usage.c.item_id, usage.c.kind)
                    .where(
                        sa.tuple_(usage.c.source, usage.c.thread_id).in_(chunk),
                        visible(usage),
                        self._visible_item(reader),
                    )
                    .distinct()
                )
                for source, thread_id, item_id, kind in conn.execute(stmt):
                    found.setdefault((source, thread_id), {}).setdefault(item_id, set()).add(kind)
        return found

    def definitions_by_conversation(
        self, keys: Sequence[tuple[str, str]], *, reader: MemoryReader
    ) -> dict[tuple[str, str], list[dict]]:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        usage, revisions = self._usage, MemoryItemRevision.__table__
        found: dict[tuple[str, str], dict[str, dict]] = {}
        with self._engine.connect() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                stmt = (
                    sa.select(
                        usage.c.source,
                        usage.c.thread_id,
                        usage.c.item_id,
                        usage.c.revision,
                        usage.c.kind,
                        revisions.c.title,
                        revisions.c.statement,
                        revisions.c.entities,
                    )
                    .join(
                        revisions,
                        sa.and_(
                            revisions.c.item_id == usage.c.item_id,
                            revisions.c.revision == usage.c.revision,
                            visible(revisions),
                        ),
                    )
                    .where(
                        sa.tuple_(usage.c.source, usage.c.thread_id).in_(chunk),
                        visible(usage),
                        self._visible_item(reader),
                    )
                )
                for source, thread_id, item_id, revision, kind, title, statement, entities in conn.execute(stmt):
                    items = found.setdefault((source, thread_id), {})
                    entry = items.get(item_id)
                    if entry is None or revision > entry["revision"]:
                        kinds = entry["kinds"] if entry else set()
                        entry = {
                            "id": item_id,
                            "revision": revision,
                            "title": title,
                            "statement": statement,
                            "entities": entities,
                            "kinds": kinds,
                        }
                        items[item_id] = entry
                    entry["kinds"].add(kind)
        return {key: list(items.values()) for key, items in found.items()}

    def cited_in_threads(
        self, thread_ids: Sequence[str], *, reader: MemoryReader, timeout_ms: int = SOURCES_TIMEOUT_MS
    ) -> dict[str, set[str]]:
        reader.require_organisation()
        from app.chat.sources import extract_block, parse_claims
        from src.memory_rules import SAFE_ITEM_ID_RE

        wanted = list(dict.fromkeys(t for t in thread_ids if t))
        named: dict[str, set[str]] = {}
        stmt = sa.text(
            "SELECT session_id, content FROM chat_messages "
            "WHERE session_id = ANY(:ids) AND role = 'assistant' AND content ILIKE '%```sources%'"
        )
        for start in range(0, len(wanted), _CHUNK):
            with self._engine.begin() as conn:
                conn.execute(sa.text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(timeout_ms)})
                for session_id, content in conn.execute(stmt, {"ids": wanted[start : start + _CHUNK]}):
                    for claim in parse_claims(extract_block(content or "") or ""):
                        words = claim.ref.split()
                        ref = words[0].strip("`") if words else ""
                        if claim.kind == "memory" and SAFE_ITEM_ID_RE.match(ref):
                            named.setdefault(session_id, set()).add(ref)
        ids = sorted(set().union(*named.values())) if named else []
        if not ids:
            return {}
        items = self._items
        with self._engine.connect() as conn:
            visible = {
                row[0]
                for row in conn.execute(sa.select(items.c.id).where(items.c.id.in_(ids), reader.item_clause(items)))
            }
        return {thread: kept for thread, found in named.items() if (kept := found & visible)}

    def recent_use_counts(
        self,
        item_ids: Sequence[str],
        *,
        since: datetime,
        until: datetime | None = None,
        kinds: Sequence[str] = (RETRIEVED,),
        reader: MemoryReader,
    ) -> dict[str, int]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted or not kinds:
            return {}
        usage = self._usage
        items = MemoryItem.__table__
        conversations = sa.func.count(sa.distinct(sa.func.concat(usage.c.source, ":", usage.c.thread_id)))
        stmt = (
            sa.select(usage.c.item_id, conversations)
            .where(
                usage.c.item_id.in_(wanted),
                visible(usage),
                usage.c.item_id.in_(sa.select(items.c.id).where(reader.item_clause(items))),
                usage.c.first_seen_at >= since,
                usage.c.kind.in_(list(kinds)),
            )
            .group_by(usage.c.item_id)
        )
        if until is not None:
            stmt = stmt.where(usage.c.first_seen_at <= until)
        with self._engine.connect() as conn:
            return {item_id: int(count) for item_id, count in conn.execute(stmt)}

    def list_for_thread(self, source: str, thread_id: str, *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        usage = self._usage
        stmt = (
            sa.select(usage)
            .where(
                usage.c.source == source,
                usage.c.thread_id == thread_id,
                visible(usage),
                self._visible_item(reader),
            )
            .order_by(usage.c.kind, usage.c.item_id, usage.c.revision)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]

    def _visible_item(self, reader: MemoryReader) -> sa.ColumnElement:
        items = self._items
        return self._usage.c.item_id.in_(sa.select(items.c.id).where(reader.item_clause(items)))

    def _with_facets(self) -> sa.FromClause:
        usage, facets = self._usage, self._facets
        return usage.outerjoin(
            facets,
            sa.and_(
                facets.c.source == usage.c.source,
                facets.c.thread_id == usage.c.thread_id,
                visible(facets),
            ),
        )

    def usage_for_item(self, item_id: str, *, limit: int, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        usage, facets = self._usage, self._facets
        stmt = (
            sa.select(usage, facets.c.task_succeeded, facets.c.outcome_type)
            .select_from(self._with_facets())
            .where(usage.c.item_id == item_id, visible(usage), self._visible_item(reader))
            .order_by(usage.c.first_seen_at.desc(), usage.c.source, usage.c.thread_id, usage.c.kind)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]

    def usage_totals(self, item_id: str, *, reader: MemoryReader) -> dict[str, int]:
        reader.require_organisation()
        usage, facets = self._usage, self._facets
        conversation = sa.func.concat(usage.c.source, ":", usage.c.thread_id)

        def distinct(*where: sa.ColumnElement) -> sa.ColumnElement:
            counted = sa.func.count(sa.distinct(conversation))
            return counted.filter(*where) if where else counted

        stmt = (
            sa.select(
                distinct().label("conversations"),
                distinct(usage.c.kind == DELIVERED).label("delivered"),
                distinct(usage.c.kind == RETRIEVED).label("retrieved"),
                distinct(facets.c.task_succeeded.is_(True)).label("succeeded"),
                distinct(facets.c.thread_id.is_not(None)).label("with_facets"),
            )
            .select_from(self._with_facets())
            .where(usage.c.item_id == item_id, visible(usage), self._visible_item(reader))
        )
        with self._engine.connect() as conn:
            return {key: int(value or 0) for key, value in conn.execute(stmt).mappings().one().items()}
