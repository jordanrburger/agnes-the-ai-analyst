from __future__ import annotations

from datetime import datetime
from typing import Any, cast
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible_sql, with_run
from src.models.artifacts import Artifact
from src.models.brain_pages import (
    BrainArea,
    BrainAssignment,
    BrainAuditRun,
    BrainCommentLink,
    BrainCommentLinkItem,
    BrainConflictComment,
    BrainPageAudit,
    BrainPageState,
    BrainRestructure,
    BrainTopic,
)

_areas = cast(sa.Table, BrainArea.__table__)
_topics = cast(sa.Table, BrainTopic.__table__)
_assignments = cast(sa.Table, BrainAssignment.__table__)
_restructures = cast(sa.Table, BrainRestructure.__table__)
_links = cast(sa.Table, BrainCommentLink.__table__)
_states = cast(sa.Table, BrainPageState.__table__)
_link_items = cast(sa.Table, BrainCommentLinkItem.__table__)
_conflict_comments = cast(sa.Table, BrainConflictComment.__table__)
_audit_runs = cast(sa.Table, BrainAuditRun.__table__)
_page_audits = cast(sa.Table, BrainPageAudit.__table__)
_artifacts = cast(sa.Table, Artifact.__table__)
_RUN_COUNTS = ("pages", "pages_with_findings", "claims", "unsupported", "dropped", "blended", "failed")
TRASHED = "trashed"
FALLBACK_LAYOUT = "fallback"


def _new_id() -> str:
    return uuid4().hex


def error_rate(pages: int, pages_with_findings: int) -> float | None:
    return pages_with_findings / pages if pages else None


class BrainPagesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def areas(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(_areas).order_by(_areas.c.slug)).mappings().all()
        return [dict(r) for r in rows]

    def upsert_area(self, *, slug: str, title: str, audience_key: str) -> dict[str, Any]:
        insert = pg_insert(_areas).values(id=_new_id(), slug=slug, title=title, audience_key=audience_key)
        stmt = insert.on_conflict_do_update(
            index_elements=[_areas.c.slug],
            set_={"title": title, "audience_key": audience_key, "retired_at": None},
        ).returning(*_areas.c)
        with self._engine.begin() as conn:
            return dict(conn.execute(stmt).mappings().one())

    def area_by_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(_areas).where(_areas.c.artifact_id == artifact_id)).mappings().first()
        return dict(row) if row else None

    def set_area_artifact(self, area_id: str, artifact_id: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.update(_areas).where(_areas.c.id == area_id).values(artifact_id=artifact_id))

    def topics(self, area_slug: str | None = None) -> list[dict[str, Any]]:
        query = sa.select(_topics).order_by(_topics.c.area_slug, _topics.c.slug)
        if area_slug is not None:
            query = query.where(_topics.c.area_slug == area_slug)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def upsert_topic(
        self, *, area_slug: str, slug: str, title: str, intended_area: str | None = None
    ) -> dict[str, Any]:
        insert = pg_insert(_topics).values(
            id=_new_id(), area_slug=area_slug, slug=slug, title=title, intended_area=intended_area
        )
        stmt = insert.on_conflict_do_update(
            index_elements=[_topics.c.area_slug, _topics.c.slug],
            set_={"title": title, "intended_area": intended_area},
        ).returning(*_topics.c)
        with self._engine.begin() as conn:
            return dict(conn.execute(stmt).mappings().one())

    def topic(self, topic_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(_topics).where(_topics.c.id == topic_id)).mappings().first()
        return dict(row) if row else None

    def set_topic_artifact(self, topic_id: str, artifact_id: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.update(_topics).where(_topics.c.id == topic_id).values(artifact_id=artifact_id))

    def topic_by_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(_topics).where(_topics.c.artifact_id == artifact_id)).mappings().first()
        return dict(row) if row else None

    def set_topic_moved(self, topic_id: str, moved_to_topic_id: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.update(_topics).where(_topics.c.id == topic_id).values(moved_to_topic_id=moved_to_topic_id))

    def assignments(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.select(_assignments).order_by(_assignments.c.item_id, _assignments.c.audience_key))
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def _artifact_keys(self, *, open_only: bool) -> sa.Subquery:
        pages = sa.select(_topics.c.artifact_id, _areas.c.audience_key).join(
            _areas, _areas.c.slug == _topics.c.area_slug
        )
        spaces = sa.select(_areas.c.artifact_id, _areas.c.audience_key)
        pages = pages.where(_topics.c.artifact_id.is_not(None))
        spaces = spaces.where(_areas.c.artifact_id.is_not(None))
        if open_only:
            pages = pages.where(_topics.c.closed_at.is_(None))
            spaces = spaces.where(_areas.c.closed_at.is_(None))
        return sa.union_all(pages, spaces).subquery()

    def audience_key_of(self, artifact_id: str) -> str | None:
        keys = self._artifact_keys(open_only=True)
        query = sa.select(keys.c.audience_key).where(keys.c.artifact_id == artifact_id).limit(1)
        with self._engine.connect() as conn:
            found = conn.execute(query).scalar()
        return str(found) if found is not None else None

    def open_artifact_keys(self) -> dict[str, str]:
        keys = self._artifact_keys(open_only=True)
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(keys.c.artifact_id, keys.c.audience_key)).all()
        return {str(artifact_id): str(key) for artifact_id, key in rows}

    def open_page_keys(self) -> dict[str, str]:
        query = (
            sa.select(_topics.c.artifact_id, _areas.c.audience_key)
            .join(_areas, _areas.c.slug == _topics.c.area_slug)
            .where(_topics.c.artifact_id.is_not(None), _topics.c.closed_at.is_(None))
        )
        with self._engine.connect() as conn:
            rows = conn.execute(query).all()
        return {str(artifact_id): str(key) for artifact_id, key in rows}

    def artifacts_for_key(self, audience_key: str) -> list[str]:
        keys = self._artifact_keys(open_only=False)
        query = sa.select(keys.c.artifact_id).where(keys.c.audience_key == audience_key)
        with self._engine.connect() as conn:
            return sorted({str(row[0]) for row in conn.execute(query).all()})

    def open_pages_showing_domain(self, audience_key: str, domain_id: str) -> list[str]:
        query = sa.text(
            "SELECT DISTINCT t.artifact_id FROM brain_topics t"
            " JOIN brain_areas a ON a.slug = t.area_slug"
            " JOIN artifacts ar ON ar.id = t.artifact_id"
            " JOIN brain_page_state s ON s.page_id = t.artifact_id"
            " CROSS JOIN LATERAL jsonb_each_text("
            "COALESCE(s.sentences -> CAST(ar.head_version AS text) -> 'items', '{}'::jsonb)) AS shown(item_id, revision)"
            " WHERE a.audience_key = :key AND t.closed_at IS NULL AND ("
            " EXISTS (SELECT 1 FROM memory_item_domains d WHERE d.item_id = shown.item_id AND d.domain_id = :domain"
            f" AND {visible_sql('d')})"
            " OR EXISTS (SELECT 1 FROM memory_item_revisions r WHERE r.item_id = shown.item_id"
            " AND CAST(r.revision AS text) = shown.revision"
            f" AND {visible_sql('r')}"
            " AND r.domain_ids @> jsonb_build_array(CAST(:domain AS text))))"
            " ORDER BY t.artifact_id"
        )
        with self._engine.connect() as conn:
            return [
                str(row[0]) for row in conn.execute(query, with_run({"key": audience_key, "domain": domain_id})).all()
            ]

    def open_pages_showing_items(self, item_ids: list[str]) -> list[str]:
        wanted = sorted({str(i) for i in item_ids})
        if not wanted:
            return []
        query = sa.text(
            "SELECT DISTINCT t.artifact_id FROM brain_topics t"
            " JOIN artifacts ar ON ar.id = t.artifact_id"
            " JOIN brain_page_state s ON s.page_id = t.artifact_id"
            " WHERE t.closed_at IS NULL AND jsonb_exists_any("
            "COALESCE(s.sentences -> CAST(ar.head_version AS text) -> 'items', '{}'::jsonb), CAST(:ids AS text[]))"
            " ORDER BY t.artifact_id"
        )
        with self._engine.connect() as conn:
            return [str(row[0]) for row in conn.execute(query, {"ids": wanted}).all()]

    def clock(self) -> datetime:
        with self._engine.connect() as conn:
            return cast(datetime, conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one())

    def set_closed(self, artifact_id: str, closed: bool, *, closed_before: datetime | None = None) -> bool:
        changed = 0
        with self._engine.begin() as conn:
            for table in (_topics, _areas):
                mine = table.c.artifact_id == artifact_id
                if closed:
                    was_open = sa.select(table.c.id).where(mine, table.c.closed_at.is_(None)).with_for_update()
                    changed += len(conn.execute(was_open).all())
                    conn.execute(sa.update(table).where(mine).values(closed_at=sa.func.clock_timestamp()))
                    continue
                stale: sa.ColumnElement[bool] = table.c.closed_at.is_not(None)
                if closed_before is not None:
                    stale = sa.and_(stale, table.c.closed_at < closed_before)
                changed += conn.execute(sa.update(table).where(mine, stale).values(closed_at=None)).rowcount
        return bool(changed)

    def active_lineage(self, item_ids: list[str]) -> dict[str, set[str]]:
        wanted = sorted({str(i) for i in item_ids})
        found: dict[str, set[str]] = {item_id: set() for item_id in wanted}
        if not wanted:
            return found
        query = sa.text(
            "WITH RECURSIVE lineage(root, id) AS ("
            f" SELECT i.id, i.id FROM memory_items i WHERE i.id = ANY(:ids) AND {visible_sql('i', 'memory_items')}"
            " UNION SELECT l.root, s.id FROM lineage l JOIN memory_items s ON s.replaces_item_id = l.id"
            f" AND {visible_sql('s', 'memory_items')}"
            ") SELECT DISTINCT l.root, l.id FROM lineage l JOIN memory_items m ON m.id = l.id"
            f" AND {visible_sql('m', 'memory_items')} WHERE m.status = 'active'"
        )
        with self._engine.connect() as conn:
            for root, item_id in conn.execute(query, with_run({"ids": wanted})).all():
                found[str(root)].add(str(item_id))
        return found

    def item_pages(self, item_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return {}
        query = (
            sa.select(
                _assignments.c.item_id,
                _topics.c.id.label("topic_id"),
                _areas.c.slug.label("area_slug"),
                _areas.c.audience_key,
                _topics.c.artifact_id,
            )
            .join(_topics, _topics.c.id == _assignments.c.topic_id)
            .join(_areas, _areas.c.slug == _topics.c.area_slug)
            .where(_assignments.c.item_id.in_(wanted))
            .order_by(_assignments.c.item_id, _areas.c.audience_key)
        )
        found: dict[str, list[dict[str, Any]]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(query).mappings().all():
                found.setdefault(str(row["item_id"]), []).append(dict(row))
        return found

    def assign(self, item_id: str, topic_id: str, section_key: str) -> None:
        audience_key = (
            sa.select(_areas.c.audience_key)
            .select_from(_topics.join(_areas, _areas.c.slug == _topics.c.area_slug))
            .where(_topics.c.id == topic_id)
            .scalar_subquery()
        )
        stmt = pg_insert(_assignments).values(
            audience_key=audience_key, item_id=item_id, topic_id=topic_id, section_key=section_key
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[_assignments.c.audience_key, _assignments.c.item_id],
            set_={"topic_id": topic_id, "section_key": section_key, "assigned_at": sa.func.now()},
            where=sa.or_(
                _assignments.c.topic_id != topic_id,
                _assignments.c.section_key != section_key,
            ),
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def unassign(self, item_id: str, audience_key: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.delete(_assignments).where(
                    _assignments.c.item_id == item_id, _assignments.c.audience_key == audience_key
                )
            )

    def assignments_for_topic(self, topic_id: str) -> list[dict[str, Any]]:
        query = sa.select(_assignments).where(_assignments.c.topic_id == topic_id).order_by(_assignments.c.item_id)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def record_restructure(
        self,
        *,
        kind: str,
        from_ids: list[str],
        to_ids: list[str],
        reason: str,
        requested_by_thread_id: str | None = None,
        previous: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        stmt = (
            sa.insert(_restructures)
            .values(
                id=_new_id(),
                kind=kind,
                from_ids=from_ids,
                to_ids=to_ids,
                reason=reason,
                requested_by_thread_id=requested_by_thread_id,
                previous=previous or {},
            )
            .returning(*_restructures.c)
        )
        with self._engine.begin() as conn:
            return dict(conn.execute(stmt).mappings().one())

    def restructure(self, restructure_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(_restructures).where(_restructures.c.id == restructure_id)).mappings().first()
        return dict(row) if row else None

    def restructures(self) -> list[dict[str, Any]]:
        query = sa.select(_restructures).order_by(_restructures.c.applied_at, _restructures.c.id)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def restructure_requested_by(self, thread_id: str) -> dict[str, Any] | None:
        query = (
            sa.select(_restructures)
            .where(_restructures.c.requested_by_thread_id == thread_id, _restructures.c.reverted_at.is_(None))
            .order_by(_restructures.c.applied_at.desc(), _restructures.c.id)
            .limit(1)
        )
        with self._engine.connect() as conn:
            row = conn.execute(query).mappings().first()
        return dict(row) if row else None

    def mark_reverted(self, restructure_id: str) -> bool:
        stmt = (
            sa.update(_restructures)
            .where(_restructures.c.id == restructure_id, _restructures.c.reverted_at.is_(None))
            .values(reverted_at=sa.func.now())
            .returning(_restructures.c.id)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).first() is not None

    def link_comment(
        self,
        *,
        thread_id: str,
        artifact_id: str,
        page_id: str,
        kind: str = "pending",
        item_id: str | None = None,
        signal_id: str | None = None,
    ) -> bool:
        stmt = (
            pg_insert(_links)
            .values(
                thread_id=thread_id,
                artifact_id=artifact_id,
                page_id=page_id,
                kind=kind,
                item_id=item_id,
                signal_id=signal_id,
            )
            .on_conflict_do_nothing(index_elements=[_links.c.thread_id])
            .returning(_links.c.thread_id)
        )
        with self._engine.begin() as conn:
            return conn.execute(stmt).first() is not None

    def comment_link(self, thread_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(_links).where(_links.c.thread_id == thread_id)).mappings().first()
        return dict(row) if row else None

    def comment_links_for_page(self, page_id: str) -> list[dict[str, Any]]:
        query = sa.select(_links).where(_links.c.page_id == page_id).order_by(_links.c.created_at, _links.c.thread_id)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def links_to_settle(self, limit: int) -> list[dict[str, Any]]:
        query = (
            sa.select(_links)
            .where(_links.c.state == "open")
            .order_by(_links.c.last_checked_at.asc().nulls_first(), _links.c.created_at, _links.c.thread_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def touch_link(self, thread_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.update(_links).where(_links.c.thread_id == thread_id).values(last_checked_at=sa.func.now()))

    def mark_link(
        self,
        thread_id: str,
        *,
        signal_id: str | None = None,
        state: str | None = None,
    ) -> None:
        values: dict[str, Any] = {}
        if signal_id is not None:
            values["signal_id"] = signal_id
        if state is not None:
            values["state"] = state
            if state == "replied":
                values["replied_at"] = sa.func.now()
        if not values:
            return
        with self._engine.begin() as conn:
            conn.execute(sa.update(_links).where(_links.c.thread_id == thread_id).values(**values))

    def mark_arranged(self, thread_ids: list[str]) -> None:
        if not thread_ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_links)
                .where(_links.c.thread_id.in_(thread_ids), _links.c.arranged_at.is_(None))
                .values(arranged_at=sa.func.now())
            )

    def page_state(self, page_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(_states).where(_states.c.page_id == page_id)).mappings().first()
        return dict(row) if row else None

    def delete_page_state(self, page_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.delete(_states).where(_states.c.page_id == page_id))

    def save_page_state(
        self,
        key: str,
        *,
        statements_hash: str,
        published_revision: int,
        record: dict[str, Any] | None = None,
    ) -> None:
        values = {"statements_hash": statements_hash, "published_revision": published_revision}
        insert = pg_insert(_states).values(page_id=key, **values)
        update: dict[str, Any] = dict(values)
        if record is not None:
            patch = sa.func.jsonb_build_object(str(published_revision), sa.cast(record, JSONB))
            insert = pg_insert(_states).values(page_id=key, sentences=patch, **values)
            update["sentences"] = _states.c.sentences.op("||")(patch)
        stmt = insert.on_conflict_do_update(index_elements=[_states.c.page_id], set_=update)
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def page_record(self, key: str, revision: int) -> dict[str, Any] | None:
        query = sa.select(_states.c.sentences[str(revision)]).where(_states.c.page_id == key)
        with self._engine.connect() as conn:
            row = conn.execute(query).first()
        if row is None or row[0] is None:
            return None
        return cast(dict[str, Any], row[0])

    def set_link_kind(self, thread_id: str, kind: str, *, state: str | None = None) -> None:
        values: dict[str, Any] = {"kind": kind}
        if state is not None:
            values["state"] = state
            if state == "replied":
                values["replied_at"] = sa.func.now()
        with self._engine.begin() as conn:
            conn.execute(sa.update(_links).where(_links.c.thread_id == thread_id).values(**values))

    def pending_links(self, limit: int) -> list[dict[str, Any]]:
        query = (
            sa.select(_links)
            .where(_links.c.kind == "pending", _links.c.state == "open")
            .order_by(_links.c.last_checked_at.asc().nulls_first(), _links.c.created_at, _links.c.thread_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def structure_links(self) -> list[dict[str, Any]]:
        query = (
            sa.select(_links)
            .where(_links.c.kind == "structure", _links.c.arranged_at.is_(None))
            .order_by(_links.c.created_at, _links.c.thread_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def add_link_items(self, thread_id: str, item_ids: list[str]) -> int:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return 0
        stmt = (
            pg_insert(_link_items)
            .values([{"thread_id": thread_id, "item_id": item_id} for item_id in wanted])
            .on_conflict_do_nothing(index_elements=[_link_items.c.thread_id, _link_items.c.item_id])
            .returning(_link_items.c.item_id)
        )
        with self._engine.begin() as conn:
            return len(conn.execute(stmt).all())

    def link_items(self, thread_id: str) -> list[dict[str, Any]]:
        query = sa.select(_link_items).where(_link_items.c.thread_id == thread_id).order_by(_link_items.c.item_id)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def set_link_item(
        self, thread_id: str, item_id: str, *, signal_id: str | None = None, outcome: str | None = None
    ) -> None:
        values: dict[str, Any] = {}
        if signal_id is not None:
            values["signal_id"] = signal_id
        if outcome is not None:
            values["outcome"] = outcome
        if not values:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_link_items)
                .where(_link_items.c.thread_id == thread_id, _link_items.c.item_id == item_id)
                .values(**values)
            )

    def start_audit_run(self, model: str) -> str:
        run_id = _new_id()
        with self._engine.begin() as conn:
            conn.execute(sa.insert(_audit_runs).values(id=run_id, model=model))
        return run_id

    def record_page_audit(
        self, run_id: str, artifact_id: str, revision: int, findings: dict, claims: int, problems: int
    ) -> None:
        values = {
            "id": _new_id(),
            "run_id": run_id,
            "artifact_id": artifact_id,
            "revision": revision,
            "findings": findings,
            "claims": claims,
            "problems": problems,
        }
        with self._engine.begin() as conn:
            conn.execute(sa.insert(_page_audits).values(**values))

    def finish_audit_run(self, run_id: str, counts: dict) -> None:
        values: dict[str, Any] = {key: int(counts.get(key) or 0) for key in _RUN_COUNTS}
        values["error_rate"] = error_rate(values["pages"], values["pages_with_findings"])
        values["finished_at"] = sa.func.now()
        with self._engine.begin() as conn:
            conn.execute(sa.update(_audit_runs).where(_audit_runs.c.id == run_id).values(**values))

    def audit_candidates(self, limit: int) -> list[dict[str, Any]]:
        last = (
            sa.select(_page_audits.c.artifact_id, sa.func.max(_page_audits.c.created_at).label("audited_at"))
            .group_by(_page_audits.c.artifact_id)
            .subquery()
        )
        layout = _states.c.sentences.op("->")(sa.cast(_states.c.published_revision, sa.String)).op("->>")("layout")
        query = (
            sa.select(
                _topics.c.artifact_id,
                _topics.c.id.label("topic_id"),
                _topics.c.title,
                _areas.c.audience_key,
                _states.c.published_revision.label("revision"),
                last.c.audited_at,
            )
            .join(_areas, _areas.c.slug == _topics.c.area_slug)
            .join(_states, _states.c.page_id == _topics.c.artifact_id)
            .join(_artifacts, _artifacts.c.id == _topics.c.artifact_id)
            .outerjoin(last, last.c.artifact_id == _topics.c.artifact_id)
            .where(
                _artifacts.c.status != TRASHED,
                _artifacts.c.head_version == _states.c.published_revision,
                sa.func.coalesce(layout, "") != FALLBACK_LAYOUT,
            )
            .order_by(last.c.audited_at.asc().nulls_first(), _topics.c.artifact_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def open_audit_findings(self) -> dict[str, list[dict[str, Any]]]:
        query = (
            sa.select(_page_audits)
            .where(_page_audits.c.resolved_at.is_(None), _page_audits.c.problems > 0)
            .order_by(_page_audits.c.artifact_id, _page_audits.c.created_at, _page_audits.c.id)
        )
        found: dict[str, list[dict[str, Any]]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(query).mappings().all():
                found.setdefault(str(row["artifact_id"]), []).append(dict(row))
        return found

    def resolve_audits(self, artifact_id: str, through_revision: int) -> int:
        stmt = (
            sa.update(_page_audits)
            .where(
                _page_audits.c.artifact_id == artifact_id,
                _page_audits.c.revision <= through_revision,
                _page_audits.c.resolved_at.is_(None),
            )
            .values(resolved_at=sa.func.now())
        )
        with self._engine.begin() as conn:
            return int(conn.execute(stmt).rowcount or 0)

    def conflict_comment(self, proposal_id: str) -> dict[str, Any] | None:
        query = sa.select(_conflict_comments).where(_conflict_comments.c.proposal_id == proposal_id)
        with self._engine.connect() as conn:
            row = conn.execute(query).mappings().first()
        return dict(row) if row else None

    def open_conflict_comments(self) -> list[dict[str, Any]]:
        query = (
            sa.select(_conflict_comments)
            .where(_conflict_comments.c.state == "open")
            .order_by(_conflict_comments.c.created_at, _conflict_comments.c.proposal_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(query).mappings().all()]

    def add_conflict_comment(self, *, proposal_id: str, thread_id: str, artifact_id: str, item_id: str) -> bool:
        stmt = (
            pg_insert(_conflict_comments)
            .values(proposal_id=proposal_id, thread_id=thread_id, artifact_id=artifact_id, item_id=item_id)
            .on_conflict_do_nothing(index_elements=["proposal_id"])
        )
        with self._engine.begin() as conn:
            return bool(conn.execute(stmt).rowcount)

    def mark_conflict_comment_replied(self, proposal_id: str) -> None:
        stmt = (
            sa.update(_conflict_comments)
            .where(_conflict_comments.c.proposal_id == proposal_id)
            .values(state="replied", replied_at=sa.func.now())
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def forget_all(self) -> dict[str, int]:
        tables = [
            _page_audits,
            _conflict_comments,
            _link_items,
            _links,
            _states,
            _assignments,
            _restructures,
            _topics,
            _areas,
        ]
        counts: dict[str, int] = {}
        with self._engine.begin() as conn:
            for table in tables:
                counts[table.name] = conn.execute(sa.delete(table)).rowcount
        return counts
