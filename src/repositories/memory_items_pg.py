from __future__ import annotations

import secrets
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.context import current_test_run
from src.brain_testing.visibility import visible, visible_sql, with_run
from src.corporate_memory.scope import ORGANISATIONAL_KINDS, MemoryReader, Scope
from src.models.improvement_proposals import ImprovementProposal, ImprovementProposalEvidence
from src.models.knowledge import MemoryDomain
from src.models.memory_items import (
    MemoryItem,
    MemoryItemDismissal,
    MemoryItemDomain,
    MemoryItemRevision,
    MemoryItemUsage,
)
from src.repositories.memory_signals_pg import ITEM_REPORT_SOURCE, KAI_MEMORY_SOURCE, NOTE_THREAD_PREFIX

ITEM_ACTIVE = "active"
ITEM_RETIRED = "retired"
VERIFICATION_VERIFIED = "verified"
VERIFICATION_UNVERIFIED = "unverified"
VERIFICATION_FAILING = "failing"
_OPEN_PROPOSAL_STATUSES = "('drafted', 'evaluating', 'unverified', 'verified')"
_DUE_FOR_RECHECK = sa.text(
    "SELECT i.id, i.current_revision AS revision, r.scope, i.recheck_requested_at IS NOT NULL AS requested "
    "FROM memory_items i JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = i.current_revision "
    f"AND {visible_sql('r')} "
    f"WHERE {visible_sql('i', 'memory_items')} AND i.mirrored_from IS NULL AND i.status = 'active' AND i.scope_kind IN ('all', 'group') "
    "AND EXISTS (SELECT 1 FROM memory_checks c WHERE c.item_id = i.id AND c.status = 'active' "
    "AND c.mirrored_from IS NULL) "
    "AND (i.recheck_requested_at IS NOT NULL OR (:interval > 0 AND "
    "COALESCE(i.last_checked_at, i.updated_at) < CAST(:now AS timestamptz) - make_interval(days => :interval))) "
    "ORDER BY (i.recheck_requested_at IS NULL), COALESCE(i.last_checked_at, i.updated_at), i.id LIMIT :limit"
)
_STALE_WHERE = (
    "i.mirrored_from IS NULL AND i.status = 'active' AND i.scope_kind IN ('all', 'group') AND i.updated_at < :cutoff "
    f"AND NOT EXISTS (SELECT 1 FROM memory_item_usage u WHERE u.item_id = i.id AND u.first_seen_at >= :cutoff "
    f"AND {visible_sql('u')}) "
    "AND NOT EXISTS (SELECT 1 FROM memory_check_evaluations e WHERE e.item_id = i.id AND e.trigger = 'recheck' "
    "AND e.status = 'verified' AND e.finished_at >= :cutoff) "
    "AND NOT EXISTS (SELECT 1 FROM improvement_proposals p WHERE p.target_kind = 'memory' AND p.target_id = i.id "
    f"AND {visible_sql('p')} AND p.action = 'retire' "
    f"AND (p.status IN {_OPEN_PROPOSAL_STATUSES} OR p.created_at >= :cutoff))"
)
_STALE_CANDIDATES = sa.text(
    f"SELECT i.id, i.current_revision AS revision FROM memory_items i WHERE {visible_sql('i', 'memory_items')} AND {_STALE_WHERE} "
    "ORDER BY i.updated_at, i.id LIMIT :limit"
)
_STILL_STALE = sa.text(
    f"SELECT 1 FROM memory_items i WHERE i.id = :item_id AND {visible_sql('i', 'memory_items')} AND {_STALE_WHERE}"
)
_WITHOUT_CHECKS_WHERE = (
    "i.mirrored_from IS NULL AND i.status = 'active' AND i.scope_kind IN ('all', 'group') "
    "AND NOT EXISTS (SELECT 1 FROM memory_checks c WHERE c.item_id = i.id AND c.status = 'active') "
    "AND NOT EXISTS (SELECT 1 FROM memory_check_evaluations e WHERE e.item_id = i.id AND e.trigger = 'recheck' "
    "AND e.item_revision = i.current_revision AND e.reason = :not_drafted)"
)
_WITHOUT_CHECKS_ORDER = " ORDER BY i.updated_at, i.id LIMIT :limit"
_WITHOUT_CHECKS = sa.text(
    "SELECT i.id, i.current_revision AS revision, i.updated_at FROM memory_items i "
    f"WHERE {visible_sql('i', 'memory_items')} AND {_WITHOUT_CHECKS_WHERE}{_WITHOUT_CHECKS_ORDER}"
)
_WITHOUT_CHECKS_AFTER = sa.text(
    "SELECT i.id, i.current_revision AS revision, i.updated_at FROM memory_items i "
    f"WHERE {visible_sql('i', 'memory_items')} AND {_WITHOUT_CHECKS_WHERE} "
    "AND (i.updated_at, i.id) > (CAST(:after_at AS timestamptz), :after_id)"
    f"{_WITHOUT_CHECKS_ORDER}"
)


@dataclass(frozen=True)
class ItemFilter:
    status: str | None = None
    domain_ids: tuple[str, ...] = ()
    verifications: tuple[str, ...] = ()
    query: str | None = None
    visible_domain_ids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ItemFacetCounts:
    status: dict[str, int]
    domain: dict[str, int]
    verification: dict[str, int]


def _fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if not unicodedata.combining(ch))


def _accent_map() -> tuple[str, str]:
    letters = [(ch, _fold(ch)) for ch in map(chr, range(0xC0, 0x250))]
    folded = [(ch, base) for ch, base in letters if len(base) == 1 and base != ch]
    return "".join(ch for ch, _ in folded), "".join(base for _, base in folded)


_ACCENTED, _UNACCENTED = _accent_map()


def _contains_pattern(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def new_item_id() -> str:
    return "mem_" + secrets.token_hex(8)


def _revision_id() -> str:
    return "mrev_" + secrets.token_hex(8)


class MemoryItemsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._items = MemoryItem.__table__
        self._revisions = MemoryItemRevision.__table__
        self._domains = MemoryItemDomain.__table__
        self._domain_rows = MemoryDomain.__table__
        self._dismissals = MemoryItemDismissal.__table__

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self._engine.begin() as conn:
            yield conn

    @contextmanager
    def _conn(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as own:
            yield own

    def _check_domains(self, conn: Connection, domain_ids: Sequence[str]) -> list[str]:
        wanted = list(dict.fromkeys(domain_ids))
        if not wanted:
            return []
        found = {
            row[0]
            for row in conn.execute(
                sa.select(self._domain_rows.c.id).where(
                    self._domain_rows.c.id.in_(wanted), self._domain_rows.c.deleted_at.is_(None)
                )
            )
        }
        missing = [d for d in wanted if d not in found]
        if missing:
            raise ValueError(f"unknown_domain:{','.join(missing)}")
        return wanted

    def _set_domains(self, conn: Connection, item_id: str, domain_ids: list[str]) -> None:
        conn.execute(sa.delete(self._domains).where(self._domains.c.item_id == item_id))
        for domain_id in domain_ids:
            conn.execute(sa.insert(self._domains).values(item_id=item_id, domain_id=domain_id))

    def _insert_revision(self, conn: Connection, item_id: str, revision: int, **fields: Any) -> None:
        conn.execute(sa.insert(self._revisions).values(id=_revision_id(), item_id=item_id, revision=revision, **fields))

    def create_item(
        self,
        *,
        item_id: str,
        title: str,
        statement: str,
        entities: Sequence[str] | None,
        scope: str,
        domain_ids: Sequence[str],
        provenance: str,
        proposal_id: str | None,
        created_by: str | None,
        legacy_required: bool = False,
        conn: Connection | None = None,
    ) -> dict:
        parsed = Scope.parse(scope)
        with self._conn(conn) as c:
            domains = self._check_domains(c, domain_ids)
            c.execute(
                sa.insert(self._items).values(
                    id=item_id,
                    status=ITEM_ACTIVE,
                    current_revision=1,
                    provenance=provenance,
                    legacy_required=legacy_required,
                    **parsed.columns(),
                )
            )
            self._insert_revision(
                c,
                item_id,
                1,
                title=title,
                statement=statement,
                entities=list(entities or []),
                scope=str(parsed),
                domain_ids=domains,
                proposal_id=proposal_id,
                created_by=created_by,
            )
            self._set_domains(c, item_id, domains)
            return self._get(c, item_id)

    def add_revision(
        self,
        item_id: str,
        *,
        title: str,
        statement: str,
        entities: Sequence[str] | None,
        scope: str,
        domain_ids: Sequence[str],
        proposal_id: str | None,
        created_by: str | None,
        conn: Connection | None = None,
    ) -> dict:
        parsed = Scope.parse(scope)
        with self._conn(conn) as c:
            row = c.execute(
                sa.select(self._items.c.current_revision, self._items.c.status, self._items.c.scope_kind)
                .where(self._items.c.id == item_id, visible(self._items))
                .with_for_update()
            ).first()
            if row is None or row.status != ITEM_ACTIVE or row.scope_kind not in ORGANISATIONAL_KINDS:
                raise LookupError(item_id)
            domains = self._check_domains(c, domain_ids)
            revision = row.current_revision + 1
            self._insert_revision(
                c,
                item_id,
                revision,
                title=title,
                statement=statement,
                entities=list(entities or []),
                scope=str(parsed),
                domain_ids=domains,
                proposal_id=proposal_id,
                created_by=created_by,
            )
            c.execute(
                sa.update(self._items)
                .where(self._items.c.id == item_id)
                .values(current_revision=revision, updated_at=sa.func.now(), **parsed.columns())
            )
            self._set_domains(c, item_id, domains)
            return self._get(c, item_id)

    def retire(
        self,
        item_id: str,
        *,
        by: str | None = None,
        note: str | None = None,
        proposal_id: str | None = None,
        conn: Connection | None = None,
    ) -> bool:
        with self._conn(conn) as c:
            result = c.execute(
                sa.update(self._items)
                .where(self._items.c.id == item_id, self._items.c.status == ITEM_ACTIVE)
                .values(
                    status=ITEM_RETIRED,
                    retired_at=sa.func.now(),
                    updated_at=sa.func.now(),
                    retired_by=by,
                    retired_note=note,
                    retired_by_proposal_id=proposal_id,
                )
            )
            return bool(result.rowcount)

    def shadows_for_run(self, item_ids: Sequence[str], *, conn: Connection) -> dict[str, str]:
        wanted = list(dict.fromkeys(item_id for item_id in item_ids if item_id))
        run = current_test_run()
        if run is None or not wanted:
            return {item_id: item_id for item_id in wanted}
        items = self._items
        rows = conn.execute(
            sa.select(items.c.id, items.c.test_run_id, items.c.shadow_of).where(
                items.c.id.in_(wanted), sa.or_(items.c.test_run_id.is_(None), items.c.test_run_id == run)
            )
        ).all()
        mapping = {row.id: row.id for row in rows}
        real = sorted(row.id for row in rows if row.test_run_id is None)
        if not real:
            return {item_id: mapping.get(item_id, item_id) for item_id in wanted}
        existing = conn.execute(
            sa.select(items.c.shadow_of, items.c.id).where(items.c.shadow_of.in_(real), items.c.test_run_id == run)
        ).all()
        mapping.update({row.shadow_of: row.id for row in existing})
        for item_id in real:
            if mapping[item_id] == item_id:
                mapping[item_id] = self._shadow(conn, item_id, run)
        return {item_id: mapping.get(item_id, item_id) for item_id in wanted}

    def _shadow(self, conn: Connection, item_id: str, run: str) -> str:
        items, revisions, domains = self._items, self._revisions, self._domains
        shadow = new_item_id()
        real = sa.and_(items.c.id == item_id, items.c.test_run_id.is_(None), items.c.shadow_of.is_(None))
        kept = [column for column in items.c if column.name not in ("id", "shadow_of", "test_run_id")]
        conn.execute(
            sa.insert(items).from_select(
                ["id", "shadow_of", "test_run_id", *(column.name for column in kept)],
                sa.select(sa.literal(shadow), items.c.id, sa.literal(run), *kept).where(real),
            )
        )
        kept = [column for column in revisions.c if column.name not in ("id", "item_id", "test_run_id")]
        conn.execute(
            sa.insert(revisions).from_select(
                ["id", "item_id", "test_run_id", *(column.name for column in kept)],
                sa.select(sa.literal(_revision_id()), sa.literal(shadow), sa.literal(run), *kept)
                .select_from(
                    revisions.join(
                        items,
                        sa.and_(items.c.id == revisions.c.item_id, revisions.c.revision == items.c.current_revision),
                    )
                )
                .where(real, revisions.c.test_run_id.is_(None)),
            )
        )
        kept = [column for column in domains.c if column.name not in ("item_id", "test_run_id")]
        conn.execute(
            sa.insert(domains).from_select(
                ["item_id", "test_run_id", *(column.name for column in kept)],
                sa.select(sa.literal(shadow), sa.literal(run), *kept).where(
                    domains.c.item_id == item_id, domains.c.test_run_id.is_(None)
                ),
            )
        )
        return shadow

    def shadowed_ids(self, *, reader: MemoryReader) -> frozenset[str]:
        reader.require_organisation()
        run = current_test_run()
        if run is None:
            return frozenset()
        items = self._items
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(items.c.shadow_of).where(items.c.test_run_id == run, items.c.shadow_of.is_not(None))
            )
            return frozenset(str(row.shadow_of) for row in rows)

    def lock_items(self, item_ids: Sequence[str], *, conn: Connection) -> dict[str, str]:
        wanted = sorted(set(item_ids))
        if not wanted:
            return {}
        rows = conn.execute(
            sa.select(self._items.c.id, self._items.c.status)
            .where(self._items.c.id.in_(wanted), visible(self._items))
            .order_by(self._items.c.id)
            .with_for_update()
        )
        return {row.id: row.status for row in rows}

    def domain_ids_for(
        self, item_ids: Sequence[str], *, conn: Connection, reader: MemoryReader
    ) -> dict[str, list[str]]:
        reader.require_organisation()
        return self._domain_map(conn, list(dict.fromkeys(item_ids)))

    def _select_current(self) -> sa.Select:
        items, revisions = self._items, self._revisions
        return (
            sa.select(
                items.c.id,
                items.c.status,
                items.c.provenance,
                items.c.verification,
                items.c.legacy_required,
                items.c.current_revision.label("revision"),
                items.c.created_at,
                items.c.updated_at,
                items.c.retired_at,
                items.c.retired_by,
                items.c.retired_note,
                items.c.retired_by_proposal_id,
                items.c.recheck_requested_at,
                items.c.last_checked_at,
                revisions.c.title,
                revisions.c.statement,
                revisions.c.entities,
                revisions.c.scope,
                revisions.c.scope.label("audience"),
                revisions.c.proposal_id,
            )
            .join(
                revisions,
                sa.and_(
                    revisions.c.item_id == items.c.id,
                    revisions.c.revision == items.c.current_revision,
                    visible(revisions),
                ),
            )
            .where(visible(items))
        )

    def _admitted(self, reader: MemoryReader) -> sa.Select:
        return sa.select(self._items.c.id).where(reader.item_clause(self._items))

    def _domain_map(self, conn: Connection, item_ids: Sequence[str]) -> dict[str, list[str]]:
        if not item_ids:
            return {}
        out: dict[str, list[str]] = {item_id: [] for item_id in item_ids}
        for item_id, domain_id in conn.execute(
            sa.select(self._domains.c.item_id, self._domains.c.domain_id)
            .where(self._domains.c.item_id.in_(list(item_ids)), visible(self._domains))
            .order_by(self._domains.c.domain_id)
        ):
            out[item_id].append(domain_id)
        return out

    def _rows(self, conn: Connection, stmt: sa.Select) -> list[dict]:
        rows = [dict(r._mapping) for r in conn.execute(stmt)]
        domains = self._domain_map(conn, [r["id"] for r in rows])
        for row in rows:
            row["domain_ids"] = domains.get(row["id"], [])
            row["entities"] = list(row.get("entities") or [])
        return rows

    def _get(self, conn: Connection, item_id: str, reader: MemoryReader | None = None) -> dict | None:
        stmt = self._select_current().where(self._items.c.id == item_id)
        if reader is not None:
            stmt = stmt.where(reader.item_clause(self._items))
        rows = self._rows(conn, stmt)
        return rows[0] if rows else None

    def get(self, item_id: str, *, conn: Connection | None = None, reader: MemoryReader) -> dict | None:
        if conn is not None:
            return self._get(conn, item_id, reader)
        with self._engine.connect() as own:
            return self._get(own, item_id, reader)

    def list_revisions(self, item_id: str, *, conn: Connection | None = None, reader: MemoryReader) -> list[dict]:
        revisions = self._revisions
        stmt = (
            sa.select(revisions)
            .where(revisions.c.item_id == item_id, reader.revision_clause(revisions))
            .order_by(revisions.c.revision)
        )
        if conn is not None:
            return [{**r._mapping, "domain_ids": list(r.domain_ids or [])} for r in conn.execute(stmt)]
        with self._engine.connect() as own:
            return [{**r._mapping, "domain_ids": list(r.domain_ids or [])} for r in own.execute(stmt)]

    def revision_proposals(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, list[str]]:
        wanted = list(dict.fromkeys(item_ids))
        found: dict[str, list[str]] = {item_id: [] for item_id in wanted}
        if not wanted:
            return found
        revisions = self._revisions
        stmt = (
            sa.select(revisions.c.item_id, revisions.c.proposal_id)
            .where(
                revisions.c.item_id.in_(wanted),
                revisions.c.proposal_id.is_not(None),
                reader.revision_clause(revisions),
            )
            .order_by(revisions.c.item_id, revisions.c.revision)
        )
        with self._engine.connect() as conn:
            for item_id, proposal_id in conn.execute(stmt):
                found[item_id].append(proposal_id)
        return found

    def active_ids_from_proposals(
        self, proposal_ids: Sequence[str], *, conn: Connection, reader: MemoryReader
    ) -> list[str]:
        wanted = list(dict.fromkeys(proposal_ids))
        if not wanted:
            return []
        items, revisions = self._items, self._revisions
        stmt = (
            sa.select(sa.distinct(items.c.id))
            .join(revisions, revisions.c.item_id == items.c.id)
            .where(
                revisions.c.proposal_id.in_(wanted),
                items.c.status == ITEM_ACTIVE,
                visible(revisions),
                reader.item_clause(items),
            )
            .order_by(items.c.id)
        )
        return [row[0] for row in conn.execute(stmt)]

    def list_items(
        self,
        *,
        status: str | None = None,
        domain_id: str | None = None,
        limit: int | None = 50,
        reader: MemoryReader,
    ) -> list[dict]:
        stmt = (
            self._select_current()
            .where(reader.item_clause(self._items))
            .order_by(self._items.c.updated_at.desc(), self._items.c.id)
            .limit(limit)
        )
        if status is not None:
            stmt = stmt.where(self._items.c.status == status)
        if domain_id is not None:
            stmt = stmt.where(
                self._items.c.id.in_(
                    sa.select(self._domains.c.item_id).where(
                        self._domains.c.domain_id == domain_id, visible(self._domains)
                    )
                )
            )
        with self._engine.connect() as conn:
            return self._rows(conn, stmt)

    def _current_join(self) -> sa.Join:
        items, revisions = self._items, self._revisions
        return items.join(
            revisions,
            sa.and_(
                revisions.c.item_id == items.c.id,
                revisions.c.revision == items.c.current_revision,
                visible(revisions),
            ),
        )

    def _in_domains(self, domain_ids: Sequence[str]) -> sa.ColumnElement[bool]:
        domains = self._domains
        return self._items.c.id.in_(
            sa.select(domains.c.item_id).where(domains.c.domain_id.in_(list(domain_ids)), visible(domains))
        )

    def _matches_term(self, term: str) -> sa.ColumnElement[bool]:
        pattern = _contains_pattern(_fold(term))
        revisions = self._revisions
        return sa.or_(
            *(
                sa.func.translate(column, _ACCENTED, _UNACCENTED).ilike(pattern, escape="\\")
                for column in (revisions.c.title, revisions.c.statement)
            )
        )

    def _filtered(self, stmt: sa.Select, filters: ItemFilter, reader: MemoryReader) -> sa.Select:
        items = self._items
        stmt = stmt.where(reader.item_clause(items))
        if filters.visible_domain_ids is not None:
            stmt = stmt.where(self._in_domains(filters.visible_domain_ids))
        if filters.status is not None:
            stmt = stmt.where(items.c.status == filters.status)
        if filters.domain_ids:
            stmt = stmt.where(self._in_domains(filters.domain_ids))
        if filters.verifications:
            stmt = stmt.where(items.c.verification.in_(list(filters.verifications)))
        for term in (filters.query or "").split():
            stmt = stmt.where(self._matches_term(term))
        return stmt

    def page_items(
        self, filters: ItemFilter, *, limit: int, after: tuple[datetime, str] | None = None, reader: MemoryReader
    ) -> list[dict]:
        items = self._items
        stmt = self._filtered(self._select_current(), filters, reader)
        if after is not None:
            updated, last_id = after
            stmt = stmt.where(
                sa.or_(items.c.updated_at < updated, sa.and_(items.c.updated_at == updated, items.c.id > last_id))
            )
        stmt = stmt.order_by(items.c.updated_at.desc(), items.c.id).limit(limit)
        with self._engine.connect() as conn:
            return self._rows(conn, stmt)

    def _counts(
        self,
        conn: Connection,
        key: sa.ColumnElement[str],
        source: sa.FromClause,
        filters: ItemFilter,
        reader: MemoryReader,
    ) -> dict[str, int]:
        stmt = self._filtered(sa.select(key, sa.func.count()).select_from(source), filters, reader).group_by(key)
        return {str(value): int(count) for value, count in conn.execute(stmt)}

    def item_facet_counts(self, filters: ItemFilter, *, reader: MemoryReader) -> ItemFacetCounts:
        items, domains = self._items, self._domains
        current = self._current_join()
        with self._engine.connect() as conn:
            return ItemFacetCounts(
                status=self._counts(conn, items.c.status, current, replace(filters, status=None), reader),
                domain=self._counts(
                    conn,
                    domains.c.domain_id,
                    current.join(domains, sa.and_(domains.c.item_id == items.c.id, visible(domains))),
                    replace(filters, domain_ids=()),
                    reader,
                ),
                verification=self._counts(
                    conn, items.c.verification, current, replace(filters, verifications=()), reader
                ),
            )

    def existing_ids(self, item_ids: Sequence[str], *, reader: MemoryReader) -> set[str]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return set()
        with self._engine.connect() as conn:
            stmt = sa.select(self._items.c.id).where(self._items.c.id.in_(wanted), reader.item_clause(self._items))
            return {r[0] for r in conn.execute(stmt)}

    def current_many(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, dict]:
        wanted = list(dict.fromkeys(i for i in item_ids if i))
        if not wanted:
            return {}
        stmt = self._select_current().where(self._items.c.id.in_(wanted), reader.item_clause(self._items))
        with self._engine.connect() as conn:
            return {row["id"]: row for row in self._rows(conn, stmt)}

    def revisions_since(
        self, since: datetime, *, limit: int, reader: MemoryReader, until: datetime | None = None
    ) -> list[dict]:
        reader.require_organisation()
        revisions, items = self._revisions, self._items
        recent = sa.select(revisions.c.item_id).where(revisions.c.created_at >= since, visible(revisions))

        def previous(column: Any) -> Any:
            return sa.func.lag(column).over(partition_by=revisions.c.item_id, order_by=revisions.c.revision)

        ranked = (
            sa.select(
                revisions.c.id,
                revisions.c.item_id,
                revisions.c.revision,
                revisions.c.title,
                revisions.c.statement,
                revisions.c.scope,
                revisions.c.domain_ids,
                revisions.c.proposal_id,
                revisions.c.created_by,
                revisions.c.created_at,
                previous(revisions.c.statement).label("previous_statement"),
                previous(revisions.c.scope).label("previous_scope"),
                previous(revisions.c.domain_ids).label("previous_domain_ids"),
                previous(revisions.c.proposal_id).label("previous_proposal_id"),
            )
            .where(revisions.c.item_id.in_(recent), visible(revisions))
            .subquery()
        )
        stmt = (
            sa.select(ranked, items.c.status.label("item_status"), items.c.private_source_at, items.c.mirrored_from)
            .join(items, items.c.id == ranked.c.item_id)
            .where(
                ranked.c.created_at >= since,
                ranked.c.created_at <= until if until is not None else sa.true(),
                reader.item_clause(items),
            )
            .order_by(ranked.c.created_at.desc(), ranked.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [
                {
                    **r._mapping,
                    "domain_ids": list(r.domain_ids or []),
                    "previous_domain_ids": list(r.previous_domain_ids or []),
                }
                for r in conn.execute(stmt)
            ]

    def private_source_ids(self, item_ids: Sequence[str], *, reader: MemoryReader) -> set[str]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(i for i in item_ids if i))
        if not wanted:
            return set()
        items = self._items
        stmt = sa.select(items.c.id).where(
            items.c.id.in_(wanted), items.c.private_source_at.is_not(None), reader.item_clause(items)
        )
        with self._engine.connect() as conn:
            return {str(r.id) for r in conn.execute(stmt)}

    def revisions_at(
        self, item_moments: Sequence[tuple[str, str, datetime]], *, reader: MemoryReader
    ) -> dict[str, dict]:
        reader.require_organisation()
        if not item_moments:
            return {}
        revisions = self._revisions
        asked = sa.values(
            sa.column("key", sa.String),
            sa.column("item_id", sa.String),
            sa.column("at", sa.DateTime(timezone=True)),
            name="asked",
        ).data([(key, item_id, at) for key, item_id, at in item_moments])
        found = (
            sa.select(
                revisions.c.revision,
                revisions.c.statement,
                revisions.c.scope,
                revisions.c.domain_ids,
            )
            .where(
                revisions.c.item_id == asked.c.item_id,
                revisions.c.created_at <= asked.c.at,
                reader.revision_clause(revisions),
            )
            .order_by(revisions.c.revision.desc())
            .limit(1)
            .lateral("found")
        )
        stmt = sa.select(asked.c.key, found).select_from(asked.join(found, sa.true()))
        with self._engine.connect() as conn:
            return {str(r.key): {**r._mapping, "domain_ids": list(r.domain_ids or [])} for r in conn.execute(stmt)}

    def retired_since(
        self, since: datetime, *, limit: int, reader: MemoryReader, until: datetime | None = None
    ) -> list[dict]:
        reader.require_organisation()
        items = self._items
        stmt = (
            self._select_current()
            .add_columns(items.c.private_source_at)
            .where(
                items.c.status == ITEM_RETIRED,
                items.c.retired_at >= since,
                items.c.retired_at <= until if until is not None else sa.true(),
                reader.item_clause(items),
            )
            .order_by(items.c.retired_at.desc(), items.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return self._rows(conn, stmt)

    def revisions_from_proposals(self, proposal_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, dict]:
        wanted = list(dict.fromkeys(i for i in proposal_ids if i))
        if not wanted:
            return {}
        revisions = self._revisions
        stmt = (
            sa.select(revisions.c.proposal_id, revisions.c.item_id, revisions.c.revision)
            .where(revisions.c.proposal_id.in_(wanted), reader.revision_clause(revisions))
            .order_by(revisions.c.proposal_id, revisions.c.revision.desc())
        )
        with self._engine.connect() as conn:
            out: dict[str, dict] = {}
            for row in conn.execute(stmt):
                out.setdefault(row.proposal_id, {"item_id": row.item_id, "revision": row.revision})
            return out

    def current_scopes(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, str]:
        wanted = list(dict.fromkeys(i for i in item_ids if i))
        if not wanted:
            return {}
        items, revisions = self._items, self._revisions
        stmt = (
            sa.select(items.c.id, revisions.c.scope)
            .join(
                revisions, sa.and_(revisions.c.item_id == items.c.id, revisions.c.revision == items.c.current_revision)
            )
            .where(items.c.id.in_(wanted), visible(revisions), reader.item_clause(items))
        )
        with self._engine.connect() as conn:
            return {row[0]: row[1] for row in conn.execute(stmt)}

    def current_titles(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, str]:
        wanted = list(dict.fromkeys(i for i in item_ids if i))
        if not wanted:
            return {}
        items, revisions = self._items, self._revisions
        stmt = (
            sa.select(items.c.id, revisions.c.title)
            .join(
                revisions, sa.and_(revisions.c.item_id == items.c.id, revisions.c.revision == items.c.current_revision)
            )
            .where(items.c.id.in_(wanted), visible(revisions), reader.item_clause(items))
        )
        with self._engine.connect() as conn:
            return {row[0]: row[1] for row in conn.execute(stmt)}

    def count(self, *, reader: MemoryReader) -> int:
        with self._engine.connect() as conn:
            stmt = sa.select(sa.func.count()).select_from(self._items).where(reader.item_clause(self._items))
            return int(conn.execute(stmt).scalar() or 0)

    def list_active_for_delivery(self, *, reader: MemoryReader) -> list[dict]:
        stmt = (
            self._select_current()
            .where(self._items.c.status == ITEM_ACTIVE, reader.item_clause(self._items))
            .order_by(self._items.c.id)
        )
        with self._engine.connect() as conn:
            return self._rows(conn, stmt)

    def teachers(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, frozenset[str]]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return {}
        revisions = self._revisions
        proposals = ImprovementProposal.__table__
        evidence = ImprovementProposalEvidence.__table__
        found: dict[str, set[str]] = {}
        by_proposal: dict[str, set[str]] = {}
        with self._engine.connect() as conn:
            admitted = {
                str(r[0])
                for r in conn.execute(
                    sa.select(self._items.c.id).where(self._items.c.id.in_(wanted), reader.item_clause(self._items))
                )
            }
            if not admitted:
                return {}
            rows = conn.execute(
                sa.select(revisions.c.item_id, revisions.c.created_by, revisions.c.proposal_id).where(
                    revisions.c.item_id.in_(sorted(admitted)), visible(revisions)
                )
            )
            for item_id, created_by, proposal_id in rows:
                if created_by:
                    found.setdefault(str(item_id), set()).add(str(created_by))
                if proposal_id:
                    by_proposal.setdefault(str(proposal_id), set()).add(str(item_id))
            if by_proposal:
                ids = sorted(by_proposal)
                people = conn.execute(
                    sa.union(
                        sa.select(proposals.c.id, proposals.c.created_by.label("user_id")).where(
                            proposals.c.id.in_(ids), proposals.c.created_by.is_not(None), visible(proposals)
                        ),
                        sa.select(evidence.c.proposal_id, evidence.c.user_id).where(
                            evidence.c.proposal_id.in_(ids), evidence.c.user_id.is_not(None), visible(evidence)
                        ),
                    )
                )
                for proposal_id, user_id in people:
                    for item_id in by_proposal.get(str(proposal_id), ()):
                        found.setdefault(item_id, set()).add(str(user_id))
        return {item_id: frozenset(people) for item_id, people in found.items()}

    def last_taught(
        self,
        item_ids: Sequence[str],
        *,
        reader: MemoryReader,
        as_of: datetime | None = None,
        upto: dict[str, int] | None = None,
    ) -> dict[str, dict[str, Any]]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return {}
        revisions = self._revisions
        proposals = ImprovementProposal.__table__
        evidence = ImprovementProposalEvidence.__table__
        stmt = sa.select(
            revisions.c.item_id,
            revisions.c.revision,
            revisions.c.created_at,
            revisions.c.created_by,
            revisions.c.proposal_id,
            revisions.c.scope,
            revisions.c.domain_ids,
        ).where(revisions.c.item_id.in_(wanted), revisions.c.item_id.in_(self._admitted(reader)), visible(revisions))
        if as_of is not None:
            stmt = stmt.where(revisions.c.created_at <= as_of)
        latest: dict[str, dict[str, Any]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt).mappings():
                key = str(row["item_id"])
                revision = int(row["revision"])
                cap = (upto or {}).get(key)
                if cap and revision > cap:
                    continue
                if key not in latest or revision > latest[key]["revision"]:
                    latest[key] = {**dict(row), "revision": revision}
            proposal_ids = sorted({str(r["proposal_id"]) for r in latest.values() if r["proposal_id"]})
            speakers: dict[str, list[str]] = {}
            proposers: dict[str, str] = {}
            if proposal_ids:
                for proposal_id, user_id in conn.execute(
                    sa.select(evidence.c.proposal_id, evidence.c.user_id)
                    .where(
                        evidence.c.proposal_id.in_(proposal_ids),
                        evidence.c.user_id.is_not(None),
                        evidence.c.withdrawn_at.is_(None),
                        visible(evidence),
                    )
                    .order_by(evidence.c.created_at.desc(), evidence.c.id)
                ):
                    speakers.setdefault(str(proposal_id), []).append(str(user_id))
                for proposal_id, created_by in conn.execute(
                    sa.select(proposals.c.id, proposals.c.created_by).where(
                        proposals.c.id.in_(proposal_ids), proposals.c.created_by.is_not(None), visible(proposals)
                    )
                ):
                    proposers[str(proposal_id)] = str(created_by)
        out: dict[str, dict[str, Any]] = {}
        for item_id, row in latest.items():
            proposal_id = str(row["proposal_id"]) if row["proposal_id"] else None
            people = list(speakers.get(proposal_id, [])) if proposal_id else []
            if proposal_id and proposal_id in proposers:
                people.append(proposers[proposal_id])
            if row["created_by"]:
                people.append(str(row["created_by"]))
            out[item_id] = {
                "revision": row["revision"],
                "changed_at": row["created_at"],
                "people": list(dict.fromkeys(people)),
                "scope": row["scope"],
                "domain_ids": list(row["domain_ids"] or []),
            }
        return out

    def support_counts(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, int]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return {}
        revisions = self._revisions
        evidence = ImprovementProposalEvidence.__table__
        stmt = (
            sa.select(revisions.c.item_id, sa.func.count(sa.distinct(evidence.c.user_id)))
            .join(evidence, evidence.c.proposal_id == revisions.c.proposal_id)
            .where(
                revisions.c.item_id.in_(wanted),
                revisions.c.item_id.in_(self._admitted(reader)),
                evidence.c.user_id.is_not(None),
                evidence.c.withdrawn_at.is_(None),
                visible(revisions),
                visible(evidence),
            )
            .group_by(revisions.c.item_id)
        )
        with self._engine.connect() as conn:
            return {item_id: int(count) for item_id, count in conn.execute(stmt)}

    def request_recheck(self, item_ids: Sequence[str], *, conn: Connection | None = None) -> int:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return 0
        items = self._items
        with self._conn(conn) as c:
            return c.execute(
                sa.update(items)
                .where(items.c.id.in_(wanted), items.c.status == ITEM_ACTIVE)
                .values(recheck_requested_at=sa.func.now())
            ).rowcount

    def due_for_recheck(self, *, interval_days: int, limit: int, now: datetime, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            rows = conn.execute(
                _DUE_FOR_RECHECK, with_run({"interval": int(interval_days), "now": now, "limit": limit})
            )
            return [dict(r._mapping) for r in rows]

    def mark_checked(
        self,
        item_id: str,
        *,
        verification: str | None,
        now: datetime,
        requested_before: datetime | None = None,
        revision: int | None = None,
    ) -> bool:
        requested = self._items.c.recheck_requested_at
        cutoff = requested_before or now
        values: dict[str, Any] = {
            "last_checked_at": now,
            "recheck_requested_at": sa.case((requested <= cutoff, sa.null()), else_=requested),
        }
        if verification is not None:
            values["verification"] = verification
        stmt = sa.update(self._items).where(self._items.c.id == item_id).values(**values)
        if revision is not None:
            stmt = stmt.where(self._items.c.current_revision == revision)
        with self._engine.begin() as conn:
            return bool(conn.execute(stmt).rowcount)

    def set_verification(self, item_id: str, verification: str, *, conn: Connection) -> None:
        conn.execute(sa.update(self._items).where(self._items.c.id == item_id).values(verification=verification))

    def still_stale(
        self, item_id: str, *, stale_after_days: int, now: datetime, conn: Connection, reader: MemoryReader
    ) -> bool:
        reader.require_organisation()
        cutoff = now - timedelta(days=stale_after_days)
        return conn.execute(_STILL_STALE, with_run({"item_id": item_id, "cutoff": cutoff})).first() is not None

    def without_checks(
        self,
        *,
        not_drafted_reason: str,
        limit: int,
        after: tuple[datetime, str] | None = None,
        reader: MemoryReader,
    ) -> list[dict]:
        reader.require_organisation()
        params: dict[str, Any] = {"not_drafted": not_drafted_reason, "limit": limit}
        stmt = _WITHOUT_CHECKS
        if after is not None:
            stmt = _WITHOUT_CHECKS_AFTER
            params.update(after_at=after[0], after_id=after[1])
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt, with_run(params))]

    def stale_candidates(self, *, stale_after_days: int, limit: int, now: datetime, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        cutoff = now - timedelta(days=stale_after_days)
        with self._engine.connect() as conn:
            rows = conn.execute(_STALE_CANDIDATES, with_run({"cutoff": cutoff, "limit": limit}))
            return [dict(r._mapping) for r in rows]

    def delivered_count(self, *, since: datetime, until: datetime, reader: MemoryReader) -> int:
        reader.require_organisation()
        usage = MemoryItemUsage.__table__
        stmt = sa.select(sa.func.count(sa.distinct(usage.c.item_id))).where(
            usage.c.kind == "delivered", usage.c.first_seen_at >= since, usage.c.first_seen_at < until, visible(usage)
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def conversation_counts(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, int]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return {}
        revisions = self._revisions
        evidence = ImprovementProposalEvidence.__table__
        conversations = sa.func.count(sa.distinct(sa.tuple_(evidence.c.source, evidence.c.thread_id)))
        stmt = (
            sa.select(revisions.c.item_id, conversations)
            .join(evidence, evidence.c.proposal_id == revisions.c.proposal_id)
            .where(
                revisions.c.item_id.in_(wanted),
                revisions.c.item_id.in_(self._admitted(reader)),
                evidence.c.thread_id.is_not(None),
                sa.or_(
                    evidence.c.source.is_(None),
                    evidence.c.source.not_in([ITEM_REPORT_SOURCE, KAI_MEMORY_SOURCE]),
                ),
                evidence.c.thread_id.not_like(f"{NOTE_THREAD_PREFIX}%"),
                evidence.c.withdrawn_at.is_(None),
                visible(revisions),
                visible(evidence),
            )
            .group_by(revisions.c.item_id)
        )
        with self._engine.connect() as conn:
            return {item_id: int(count) for item_id, count in conn.execute(stmt)}

    def dismiss(self, user_id: str, item_id: str) -> bool:
        stmt = pg_insert(self._dismissals).values(user_id=user_id, item_id=item_id).on_conflict_do_nothing()
        with self._engine.begin() as conn:
            return bool(conn.execute(stmt).rowcount)

    def restore(self, user_id: str, item_id: str) -> bool:
        dismissals = self._dismissals
        stmt = sa.delete(dismissals).where(dismissals.c.user_id == user_id, dismissals.c.item_id == item_id)
        with self._engine.begin() as conn:
            return bool(conn.execute(stmt).rowcount)

    def dismissed_ids_for(self, user_ids: Sequence[str], *, reader: MemoryReader) -> frozenset[str]:
        reader.require_organisation()
        people = sorted({u for u in user_ids if u})
        if not people:
            return frozenset()
        dismissals = self._dismissals
        stmt = (
            sa.select(dismissals.c.item_id)
            .where(dismissals.c.user_id.in_(people), visible(dismissals))
            .group_by(dismissals.c.item_id)
            .having(sa.func.count(sa.distinct(dismissals.c.user_id)) == len(people))
        )
        with self._engine.connect() as conn:
            return frozenset(row[0] for row in conn.execute(stmt))
