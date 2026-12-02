from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.visibility import visible
from src.corporate_memory.scope import KIND_AGENT, KIND_AGENT_USER, KIND_USER, MemoryReader, Scope

if TYPE_CHECKING:
    from src.corporate_memory.scope_moves import ScopeMovePermit
from src.models.agents import Agent
from src.models.memory_items import MemoryItem, MemoryItemRevision
from src.models.memory_signals import MemorySignal
from src.models.user_memory_settings import UserMemorySetting

NOTE_PROVENANCE = "note"
NOTE_KINDS = (KIND_USER, KIND_AGENT, KIND_AGENT_USER)
STATUS_RETIRED = "retired"
STATUS_ARCHIVED = "archived"
NOTE_SIGNAL_ORIGINS = ("personal_capture", "agent_capture")
PERSONAL_SIGNAL_ORIGINS = ("personal_capture", "personal_decline")

_PROVENANCE_COLUMNS = (
    "origin",
    "reason",
    "observed_at",
    "source_session_id",
    "source_turn_id",
    "source_message_id",
    "captured_signal_id",
    "client",
    "client_session_id",
)

Rows = list[dict[str, Any]]
Ids = list[str]

_items = cast(sa.Table, MemoryItem.__table__)
_revisions = cast(sa.Table, MemoryItemRevision.__table__)
_agents = cast(sa.Table, Agent.__table__)
_signals = cast(sa.Table, MemorySignal.__table__)
_settings = cast(sa.Table, UserMemorySetting.__table__)


def _revision_id() -> str:
    return "mrev_" + secrets.token_hex(8)


def _stored_status(status: str | None) -> str | None:
    return STATUS_RETIRED if status == STATUS_ARCHIVED else status


def _shown_status(status: str) -> str:
    return STATUS_ARCHIVED if status == STATUS_RETIRED else status


def _notebook_key(row: Any) -> str:
    if row.scope_kind == KIND_USER:
        return f"user:{row.scope_user_id}"
    return f"agent:{row.scope_agent_id}"


def _same_notebook(row: Any, items: sa.Table) -> sa.ColumnElement[bool]:
    if row.scope_kind == KIND_USER:
        return sa.and_(items.c.scope_kind == KIND_USER, items.c.scope_user_id == row.scope_user_id)
    return sa.and_(items.c.scope_kind.in_((KIND_AGENT, KIND_AGENT_USER)), items.c.scope_agent_id == row.scope_agent_id)


def _lock(conn: Connection, key: str) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('memory-notes:' || :key))"), {"key": key})


def _notes_select() -> sa.Select:
    current = _revisions.alias("r")
    first = _revisions.alias("f")
    agent = _agents.alias("a")
    default = (
        sa.select(_agents.c.id)
        .where(
            _items.c.scope_kind == KIND_USER,
            _agents.c.owner_user_id == _items.c.scope_user_id,
            _agents.c.is_default.is_(True),
        )
        .order_by(_agents.c.deleted_at.is_(None).desc(), _agents.c.created_at)
        .limit(1)
        .correlate(_items)
        .scalar_subquery()
    )
    return (
        sa.select(
            _items.c.id,
            sa.case((_items.c.scope_kind == KIND_USER, default), else_=_items.c.scope_agent_id).label("agent_id"),
            sa.case((_items.c.scope_kind == KIND_USER, _items.c.scope_user_id), else_=agent.c.owner_user_id).label(
                "owner_user_id"
            ),
            current.c.statement.label("content"),
            _items.c.status,
            current.c.source_session_id,
            current.c.source_turn_id,
            current.c.source_message_id,
            _items.c.created_at,
            _items.c.activated_at,
            _items.c.retired_at.label("archived_at"),
            current.c.origin,
            current.c.reason,
            _items.c.replaces_item_id.label("replaces_id"),
            first.c.created_by.label("written_by_user_id"),
            _items.c.shared_at,
            current.c.captured_signal_id,
            _items.c.auto_applied_at,
            current.c.observed_at,
            current.c.client,
            current.c.client_session_id,
            current.c.scope,
            _items.c.scope_kind,
            _items.c.scope_user_id,
            _items.c.scope_agent_id,
            _items.c.current_revision,
            _items.c.source_kind,
            _items.c.source_ref,
            _items.c.private_source_at,
        )
        .select_from(
            _items.join(
                current,
                sa.and_(
                    current.c.item_id == _items.c.id,
                    current.c.revision == _items.c.current_revision,
                    visible(current),
                ),
            )
            .join(first, sa.and_(first.c.item_id == _items.c.id, first.c.revision == 1, visible(first)))
            .outerjoin(agent, agent.c.id == _items.c.scope_agent_id)
        )
        .where(_items.c.scope_kind.in_(NOTE_KINDS), visible(_items))
    )


def _shape(row: Any) -> dict[str, Any]:
    out = dict(row._mapping)
    out["status"] = _shown_status(out["status"])
    return out


class MemoryNotesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def _target(self, conn: Connection, id: str, reader: MemoryReader, *, for_update: bool = False) -> Any:
        reader.require_notebook()
        stmt = sa.select(_items).where(
            _items.c.id == id, _items.c.scope_kind.in_(NOTE_KINDS), reader.item_clause(_items)
        )
        if for_update:
            stmt = stmt.with_for_update()
        return conn.execute(stmt).first()

    def _current_revision(self, conn: Connection, item: Any) -> Any:
        return conn.execute(
            sa.select(_revisions).where(
                _revisions.c.item_id == item.id,
                _revisions.c.revision == item.current_revision,
                visible(_revisions),
            )
        ).first()

    def _add_revision(self, conn: Connection, item: Any, *, now: datetime, **changes: Any) -> None:
        current = self._current_revision(conn, item)
        values = {
            "title": current.title,
            "statement": current.statement,
            "entities": current.entities,
            "scope": current.scope,
            "domain_ids": current.domain_ids,
            "proposal_id": None,
            "created_by": current.created_by,
            **{name: getattr(current, name) for name in _PROVENANCE_COLUMNS},
            **changes,
        }
        conn.execute(
            sa.insert(_revisions).values(
                id=_revision_id(), item_id=item.id, revision=item.current_revision + 1, created_at=now, **values
            )
        )
        conn.execute(
            sa.update(_items)
            .where(_items.c.id == item.id)
            .values(current_revision=item.current_revision + 1, updated_at=now)
        )

    def create(
        self,
        *,
        id: str,
        scope: str,
        content: str,
        status: str,
        created_by: str | None,
        reader: MemoryReader,
        origin: str | None = None,
        reason: str | None = None,
        replaces_id: str | None = None,
        source_session_id: str | None = None,
        source_turn_id: str | None = None,
        source_message_id: str | None = None,
        captured_signal_id: str | None = None,
        auto_applied_at: datetime | None = None,
        observed_at: datetime | None = None,
        client: str | None = None,
        client_session_id: str | None = None,
        source_kind: str | None = None,
        source_ref: dict[str, Any] | None = None,
        private_source: bool = False,
    ) -> None:
        parsed = Scope.parse(scope)
        if parsed.kind not in NOTE_KINDS or not reader.admits(scope):
            raise ValueError("a note is written into a notebook its writer can read")
        reader.require_notebook()
        with self._engine.begin() as conn:
            notebook = f"user:{parsed.user_id}" if parsed.kind == KIND_USER else f"agent:{parsed.agent_id}"
            if status == "active" and replaces_id:
                _lock(conn, notebook)
            now = datetime.now(UTC)
            conn.execute(
                sa.insert(_items).values(
                    id=id,
                    status=_stored_status(status),
                    current_revision=1,
                    provenance=NOTE_PROVENANCE,
                    verification="unverified",
                    legacy_required=False,
                    created_at=now,
                    updated_at=now,
                    activated_at=now if status == "active" else None,
                    retired_at=now if status in (STATUS_ARCHIVED, STATUS_RETIRED, "suggested") else None,
                    replaces_item_id=replaces_id,
                    auto_applied_at=auto_applied_at,
                    shared_at=now if parsed.kind == KIND_AGENT else None,
                    source_kind=source_kind,
                    source_ref=source_ref,
                    private_source_at=now if private_source else None,
                    **parsed.columns(),
                )
            )
            conn.execute(
                sa.insert(_revisions).values(
                    id=_revision_id(),
                    item_id=id,
                    revision=1,
                    title="",
                    statement=content,
                    entities=[],
                    scope=str(parsed),
                    domain_ids=[],
                    proposal_id=None,
                    created_by=created_by,
                    created_at=now,
                    origin=origin,
                    reason=reason,
                    observed_at=observed_at or now,
                    source_session_id=source_session_id,
                    source_turn_id=source_turn_id,
                    source_message_id=source_message_id,
                    captured_signal_id=captured_signal_id,
                    client=client,
                    client_session_id=client_session_id,
                )
            )
            if status == "active" and replaces_id:
                item = conn.execute(sa.select(_items).where(_items.c.id == id, visible(_items))).first()
                self._retire_lineage(conn, item, replaced=replaces_id, now=now)

    def get(self, id: str, *, reader: MemoryReader) -> dict[str, Any] | None:
        reader.require_notebook()
        with self._engine.connect() as conn:
            row = conn.execute(_notes_select().where(_items.c.id == id, reader.item_clause(_items))).first()
        return _shape(row) if row else None

    def list(self, *, reader: MemoryReader, status: str | None = None) -> Rows:
        reader.require_notebook()
        stmt = _notes_select().where(reader.item_clause(_items))
        if status is not None:
            stmt = stmt.where(_items.c.status == _stored_status(status))
        with self._engine.connect() as conn:
            rows = conn.execute(stmt.order_by(_items.c.created_at.desc(), _items.c.id.desc())).all()
        return [_shape(row) for row in rows]

    def list_active(self, *, reader: MemoryReader) -> Rows:
        return self.list(reader=reader, status="active")

    def count_recent(self, *, reader: MemoryReader, since: datetime) -> int:
        reader.require_notebook()
        stmt = sa.select(sa.func.count()).where(
            _items.c.scope_kind.in_(NOTE_KINDS), reader.item_clause(_items), _items.c.created_at > since
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def count_pending(self, *, reader: MemoryReader) -> int:
        reader.require_notebook()
        stmt = sa.select(sa.func.count()).where(
            _items.c.scope_kind.in_(NOTE_KINDS), reader.item_clause(_items), _items.c.status == "pending"
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def list_for_sessions(self, session_ids: Ids, *, reader: MemoryReader) -> dict[str, Rows]:
        if not session_ids:
            return {}
        reader.require_export(session_ids)
        first = _revisions.alias("f")
        current = _revisions.alias("r")
        stmt = (
            sa.select(
                _items.c.id,
                first.c.source_session_id,
                first.c.source_turn_id,
                _items.c.status,
                sa.func.length(current.c.statement).label("content_length"),
            )
            .select_from(
                _items.join(first, sa.and_(first.c.item_id == _items.c.id, first.c.revision == 1, visible(first))).join(
                    current,
                    sa.and_(
                        current.c.item_id == _items.c.id,
                        current.c.revision == _items.c.current_revision,
                        visible(current),
                    ),
                )
            )
            .where(
                _items.c.scope_kind.in_(NOTE_KINDS),
                first.c.source_session_id.in_(list(session_ids)),
                visible(_items),
            )
            .order_by(first.c.source_session_id, _items.c.created_at, _items.c.id)
        )
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).all()
        out: dict[str, Rows] = {}
        for row in rows:
            shaped = _shape(row)
            out.setdefault(shaped["source_session_id"], []).append(shaped)
        return out

    def approve(self, id: str, *, reader: MemoryReader, content: str | None = None) -> None:
        with self._engine.begin() as conn:
            item = self._target(conn, id, reader)
            if item is None:
                return
            _lock(conn, _notebook_key(item))
            now = datetime.now(UTC)
            activated = conn.execute(
                sa.update(_items)
                .where(_items.c.id == id, _items.c.status == "pending")
                .values(status="active", activated_at=now, updated_at=now, auto_applied_at=None)
                .returning(_items)
            ).first()
            if activated is None:
                return
            if content is not None:
                self._add_revision(conn, activated, now=now, statement=content)
            if activated.replaces_item_id:
                self._retire_lineage(conn, activated, replaced=activated.replaces_item_id, now=now)

    def revert(self, id: str, *, reader: MemoryReader) -> None:
        with self._engine.begin() as conn:
            self._revert_with_lineage(conn, id, reader)

    def undo(self, id: str, *, reader: MemoryReader) -> bool:
        with self._engine.begin() as conn:
            if not self._revert_with_lineage(conn, id, reader):
                return False
            self._archive(conn, id)
        return True

    def archive(self, id: str, *, reader: MemoryReader, revision: int | None = None) -> bool:
        with self._engine.begin() as conn:
            item = self._target(conn, id, reader, for_update=revision is not None)
            if item is None:
                return False
            if revision is not None and (item.current_revision != revision or item.status != "active"):
                return False
            self._archive(conn, id)
        return True

    def restore(self, id: str, *, reader: MemoryReader) -> bool:
        with self._engine.begin() as conn:
            item = self._target(conn, id, reader)
            if item is None:
                return False
            _lock(conn, _notebook_key(item))
            now = datetime.now(UTC)
            descendants = self._lineage_cte(
                item, start=sa.select(_items.c.id).where(_items.c.replaces_item_id == id, visible(_items))
            )
            active_descendant = sa.exists().where(
                _items.c.id.in_(sa.select(descendants.c.id)), _items.c.status == "active", visible(_items)
            )
            restored = conn.execute(
                sa.update(_items)
                .where(_items.c.id == id, _items.c.status == STATUS_RETIRED, ~active_descendant)
                .values(status="active", activated_at=now, retired_at=None, updated_at=now)
                .returning(_items)
            ).first()
            if restored is not None and restored.replaces_item_id:
                self._retire_lineage(conn, restored, replaced=restored.replaces_item_id, now=now)
        return restored is not None

    def update_content(self, id: str, content: str, *, reader: MemoryReader) -> bool:
        with self._engine.begin() as conn:
            item = self._target(conn, id, reader, for_update=True)
            if item is None or item.status != "active":
                return False
            self._add_revision(conn, item, now=datetime.now(UTC), statement=content)
        return True

    def rescope(self, id: str, *, permit: ScopeMovePermit, reader: MemoryReader) -> bool:
        from src.corporate_memory.scope_moves import ScopeMovePermit, refuse_leaving

        if not isinstance(permit, ScopeMovePermit) or permit.note_id != id:
            raise ValueError("a note changes scope only through scope_moves")
        scope = Scope.parse(permit.target)
        with self._engine.begin() as conn:
            item = self._target(conn, id, reader, for_update=True)
            if item is None:
                return False
            current = Scope(item.scope_kind, user_id=item.scope_user_id, agent_id=item.scope_agent_id)
            if str(current) != permit.source:
                return False
            if scope.kind not in (KIND_AGENT, KIND_AGENT_USER) or scope.agent_id != item.scope_agent_id:
                raise ValueError("a note changes scope only between its agent's two scopes")
            shared = scope.kind == KIND_AGENT
            if shared:
                refuse_leaving(
                    {
                        "scope": str(current),
                        "source_kind": item.source_kind,
                        "private_source_at": item.private_source_at,
                    },
                    permit.target,
                )
            now = datetime.now(UTC)
            self._add_revision(conn, item, now=now, scope=str(scope))
            if not shared:
                conn.execute(
                    sa.update(_revisions)
                    .where(_revisions.c.item_id == id, _revisions.c.scope == f"agent:{item.scope_agent_id}")
                    .values(scope=str(scope))
                )
            conn.execute(
                sa.update(_items)
                .where(_items.c.id == id)
                .values(shared_at=(item.shared_at or now) if shared else None, updated_at=now, **scope.columns())
            )
        return True

    def move_agent_notes_on(self, conn: Connection, *, agent_id: str, user_id: str) -> dict[str, int]:
        from src.corporate_memory.personal_capture import near_duplicate
        from src.repositories.improvement_proposals_pg import normalise_statement

        target = Scope(KIND_USER, user_id=user_id)
        _lock(conn, str(target))
        _lock(conn, f"agent:{agent_id}")
        current = _revisions.alias("r")
        kept = [
            str(text or "")
            for (text,) in conn.execute(
                sa.select(current.c.statement)
                .select_from(
                    _items.join(
                        current,
                        sa.and_(
                            current.c.item_id == _items.c.id,
                            current.c.revision == _items.c.current_revision,
                            visible(current),
                        ),
                    )
                )
                .where(
                    _items.c.scope_kind == KIND_USER,
                    _items.c.scope_user_id == user_id,
                    _items.c.status == "active",
                    visible(_items),
                )
            )
        ]

        def known(statement: str) -> bool:
            wanted = normalise_statement(statement)
            return any(normalise_statement(text) == wanted or near_duplicate(statement, text) for text in kept)

        rows = conn.execute(
            sa.select(_items)
            .where(
                _items.c.scope_agent_id == agent_id,
                sa.or_(
                    _items.c.scope_kind == KIND_AGENT,
                    sa.and_(_items.c.scope_kind == KIND_AGENT_USER, _items.c.scope_user_id == user_id),
                ),
                visible(_items),
            )
            .order_by(_items.c.created_at, _items.c.id)
            .with_for_update()
        ).all()
        moved = duplicates = 0
        now = datetime.now(UTC)
        for item in rows:
            statement = str(self._current_revision(conn, item).statement or "")
            duplicate = item.status == "active" and known(statement)
            self._add_revision(conn, item, now=now, scope=str(target))
            values: dict[str, Any] = {"updated_at": now, "shared_at": None, **target.columns()}
            if duplicate:
                values.update(status=STATUS_RETIRED, retired_at=now)
                duplicates += 1
            else:
                moved += 1
                if item.status == "active":
                    kept.append(statement)
            conn.execute(sa.update(_items).where(_items.c.id == item.id).values(**values))
        return {"moved": moved, "duplicates": duplicates}

    def pin_private(self, id: str, *, reader: MemoryReader) -> bool:
        with self._engine.begin() as conn:
            item = self._target(conn, id, reader, for_update=True)
            if item is None:
                return False
            if item.private_source_at is None:
                now = datetime.now(UTC)
                conn.execute(sa.update(_items).where(_items.c.id == id).values(private_source_at=now, updated_at=now))
            from src.corporate_memory.promotion import retract_undecided

            retract_undecided([id], conn)
        return True

    def restamp_source(self, id: str, source_ref: dict[str, Any], *, reader: MemoryReader) -> bool:
        with self._engine.begin() as conn:
            item = self._target(conn, id, reader, for_update=True)
            if item is None or item.source_kind is None:
                return False
            conn.execute(
                sa.update(_items).where(_items.c.id == id).values(source_ref=source_ref, updated_at=datetime.now(UTC))
            )
        return True

    def erase(self, id: str, *, reader: MemoryReader) -> bool:
        with self._engine.begin() as conn:
            if self._target(conn, id, reader) is None:
                return False
            self._erase_items(conn, [id])
        return True

    def erase_many(self, ids: Ids, *, reader: MemoryReader, conn: Connection) -> int:
        held = [id for id in dict.fromkeys(ids) if self._target(conn, id, reader, for_update=True) is not None]
        self._erase_items(conn, held)
        return len(held)

    def erase_agent(self, agent_id: str) -> int:
        with self._engine.begin() as conn:
            ids = list(
                conn.execute(
                    sa.select(_items.c.id).where(
                        _items.c.scope_kind.in_((KIND_AGENT, KIND_AGENT_USER)),
                        _items.c.scope_agent_id == agent_id,
                        visible(_items),
                    )
                ).scalars()
            )
            self._erase_items(conn, ids)
        return len(ids)

    def erase_user(self, user_id: str, *, forget_setting: bool = False) -> dict[str, int]:
        with self._engine.begin() as conn:
            ids = list(
                conn.execute(
                    sa.select(_items.c.id).where(
                        _items.c.scope_kind.in_((KIND_USER, KIND_AGENT_USER)),
                        _items.c.scope_user_id == user_id,
                        visible(_items),
                    )
                ).scalars()
            )
            self._erase_items(conn, ids)
            signals = conn.execute(
                sa.delete(_signals).where(
                    sa.or_(
                        sa.and_(_signals.c.origin.in_(PERSONAL_SIGNAL_ORIGINS), _signals.c.owner_user_id == user_id),
                        sa.and_(_signals.c.origin == "agent_capture", _signals.c.user_id == user_id),
                    )
                )
            ).rowcount
            if forget_setting:
                conn.execute(sa.delete(_settings).where(_settings.c.user_id == user_id))
        return {"notes": len(ids), "signals": int(signals or 0)}

    def summary_for_user(self, user_id: str) -> dict[str, Any]:
        mine = sa.and_(
            _items.c.scope_kind.in_((KIND_USER, KIND_AGENT_USER)), _items.c.scope_user_id == user_id, visible(_items)
        )
        stmt = sa.select(
            sa.func.count().filter(_items.c.status == "active"),
            sa.func.count().filter(_items.c.status == "pending"),
            sa.func.count().filter(_items.c.status.in_((STATUS_RETIRED, "suggested"))),
            sa.func.max(_items.c.created_at),
        ).where(mine)
        with self._engine.connect() as conn:
            active, waiting, retired, last_write = conn.execute(stmt).one()
        return {
            "active": int(active or 0),
            "waiting": int(waiting or 0),
            "retired": int(retired or 0),
            "last_write": last_write.isoformat() if last_write is not None else None,
        }

    def auto_captured_personal_before(self, cutoff: datetime, *, reader: MemoryReader) -> Rows:
        reader.require_personal_dispatch()
        current = _revisions.alias("r")
        first = _revisions.alias("f")
        stmt = (
            sa.select(
                _items.c.id,
                _items.c.scope_kind,
                _items.c.scope_user_id.label("owner_user_id"),
                _items.c.scope_agent_id,
                _items.c.current_revision.label("revision"),
                current.c.statement.label("content"),
            )
            .select_from(
                _items.join(
                    current,
                    sa.and_(
                        current.c.item_id == _items.c.id,
                        current.c.revision == _items.c.current_revision,
                        visible(current),
                    ),
                )
                .join(first, sa.and_(first.c.item_id == _items.c.id, first.c.revision == 1, visible(first)))
                .join(_signals, sa.and_(_signals.c.id == first.c.captured_signal_id, visible(_signals)))
            )
            .where(
                _items.c.scope_kind.in_((KIND_USER, KIND_AGENT_USER)),
                _items.c.status == "active",
                _items.c.created_at < cutoff,
                first.c.origin == "observed",
                _signals.c.origin == "personal_capture",
                visible(_items),
            )
            .order_by(_items.c.created_at, _items.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]

    def _erase_items(self, conn: Connection, ids: Ids) -> None:
        if not ids:
            return
        from src.corporate_memory.promotion import retract_undecided

        retract_undecided(list(ids), conn)
        conn.execute(
            sa.delete(_signals).where(_signals.c.origin.in_(NOTE_SIGNAL_ORIGINS), _signals.c.capture_id.in_(ids))
        )
        conn.execute(sa.delete(_items).where(_items.c.id.in_(ids)))

    def _archive(self, conn: Connection, id: str) -> None:
        now = datetime.now(UTC)
        conn.execute(
            sa.update(_items).where(_items.c.id == id).values(status=STATUS_RETIRED, retired_at=now, updated_at=now)
        )

    def _lineage_cte(self, item: Any, *, start: sa.Select) -> sa.CTE:
        lineage = start.cte("lineage", recursive=True)
        step = (
            sa.select(_items.c.id)
            .join(lineage, _items.c.replaces_item_id == lineage.c.id)
            .where(_same_notebook(item, _items), visible(_items))
        )
        return lineage.union(step)

    def _retire_lineage(self, conn: Connection, item: Any, *, replaced: str, now: datetime) -> None:
        lineage = self._lineage_cte(item, start=sa.select(sa.cast(sa.literal(replaced), sa.String).label("id")))
        conn.execute(
            sa.update(_items)
            .where(
                _same_notebook(item, _items),
                _items.c.status == "active",
                _items.c.id != item.id,
                _items.c.id.in_(sa.select(lineage.c.id)),
            )
            .values(status=STATUS_RETIRED, retired_at=now, updated_at=now)
        )

    def _revert_with_lineage(self, conn: Connection, id: str, reader: MemoryReader) -> bool:
        item = self._target(conn, id, reader)
        if item is None:
            return False
        _lock(conn, _notebook_key(item))
        prior = conn.execute(
            sa.select(_items.c.activated_at)
            .where(_items.c.id == id, _items.c.status == "active", visible(_items))
            .with_for_update()
        ).first()
        if prior is None:
            return False
        conn.execute(
            sa.update(_items)
            .where(_items.c.id == id)
            .values(status="pending", activated_at=None, updated_at=datetime.now(UTC))
        )
        if item.replaces_item_id and prior.activated_at is not None:
            lineage = self._lineage_cte(
                item, start=sa.select(sa.cast(sa.literal(item.replaces_item_id), sa.String).label("id"))
            )
            conn.execute(
                sa.update(_items)
                .where(
                    _same_notebook(item, _items),
                    _items.c.status == STATUS_RETIRED,
                    _items.c.id != id,
                    _items.c.retired_at == prior.activated_at,
                    _items.c.id.in_(sa.select(lineage.c.id)),
                )
                .values(status="active", retired_at=None)
            )
        return True


def mark_suggested(conn: Connection, id: str, *, content: str | None) -> None:
    item = conn.execute(sa.select(_items).where(_items.c.id == id, visible(_items))).first()
    if item is None:
        return
    now = datetime.now(UTC)
    if content is not None:
        MemoryNotesPgRepository(conn.engine)._add_revision(conn, item, now=now, statement=content)
    conn.execute(sa.update(_items).where(_items.c.id == id).values(status="suggested", retired_at=now, updated_at=now))


def pending_note_for_suggestion(conn: Connection, id: str, *, owner_user_id: str) -> Any:
    notes = _notes_select().subquery()
    row = conn.execute(
        sa.select(notes.c.id, notes.c.agent_id, notes.c.source_session_id, notes.c.source_turn_id).where(
            notes.c.id == id,
            notes.c.status == "pending",
            notes.c.owner_user_id == owner_user_id,
            notes.c.written_by_user_id == owner_user_id,
        )
    ).first()
    if row is None:
        return None
    from src.corporate_memory.scope_moves import (
        ORGANISATION_REVIEW,
        PERSONAL_REPO,
        REPOSITORY_DERIVED_NOTE,
        ScopeMoveRefused,
        refuse_leaving,
    )

    locked = conn.execute(
        sa.select(_items.c.id, _items.c.source_kind, _items.c.source_ref, _items.c.private_source_at)
        .where(_items.c.id == id, _items.c.status == "pending", visible(_items))
        .with_for_update()
    ).first()
    if locked is None:
        return None
    if locked.source_kind == PERSONAL_REPO:
        raise ScopeMoveRefused(422, REPOSITORY_DERIVED_NOTE)
    refuse_leaving(
        {
            "scope": None,
            "owner_user_id": owner_user_id,
            "source_kind": locked.source_kind,
            "source_ref": locked.source_ref,
            "private_source_at": locked.private_source_at,
        },
        ORGANISATION_REVIEW,
    )
    return row
