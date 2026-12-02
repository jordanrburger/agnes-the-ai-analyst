from __future__ import annotations

import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.visibility import visible
from src.corporate_memory.scope import MemoryReader
from src.models.agents import Agent
from src.models.improvement_proposals import ImprovementProposal, ImprovementProposalEvidence
from src.models.memory_items import MemoryItem, MemoryItemLink, MemoryItemRevision
from src.models.memory_signals import MemorySignal

if TYPE_CHECKING:
    from src.corporate_memory.scope_moves import ScopeMovePermit

STATUS_SUBMITTED = "submitted"
STATUS_APPLIED = "applied"
STATUS_NOT_APPLIED = "not_applied"
STATUS_WITHDRAWN = "withdrawn"
TERMINAL_STATUSES = (STATUS_APPLIED, STATUS_NOT_APPLIED, STATUS_WITHDRAWN)
PROMOTION_SOURCE = "promotion"

_links = cast(sa.Table, MemoryItemLink.__table__)
_items = cast(sa.Table, MemoryItem.__table__)
_agents = cast(sa.Table, Agent.__table__)
_revisions = cast(sa.Table, MemoryItemRevision.__table__)
_signals = cast(sa.Table, MemorySignal.__table__)
_proposals = cast(sa.Table, ImprovementProposal.__table__)
_evidence = cast(sa.Table, ImprovementProposalEvidence.__table__)


def new_link_id() -> str:
    return "mil_" + secrets.token_hex(8)


def _curates(reader: MemoryReader) -> bool:
    return reader.user_id is not None or any(callers is None for _, callers in reader.agent_callers)


def promotion_thread(link_id: str) -> str:
    return f"{PROMOTION_SOURCE}:{link_id}"


@dataclass(frozen=True)
class Outcome:
    status: str
    target_kind: str | None = None
    target_action: str | None = None
    target_ref: str | None = None


@dataclass(frozen=True)
class ReconcileResult:
    scanned: int
    settled: int
    cursor: tuple[datetime, str] | None


Settle = Callable[[dict[str, Any] | None, list[dict[str, Any]]], Outcome | None]


class MemoryItemLinksPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, link_id: str, *, permit: ScopeMovePermit, signal_id: str, conn: Connection) -> dict[str, Any]:
        from src.corporate_memory.scope_moves import ScopeMovePermit

        if not isinstance(permit, ScopeMovePermit):
            raise TypeError("a promotion is submitted only through scope_moves")
        row = conn.execute(
            sa.insert(_links)
            .values(id=link_id, personal_item_id=permit.note_id, signal_id=signal_id, status=STATUS_SUBMITTED)
            .returning(*_links.c)
        ).first()
        assert row is not None
        return dict(row._mapping)

    def claim_note(self, permit: ScopeMovePermit, *, conn: Connection) -> None:
        from src.corporate_memory.scope import Scope
        from src.corporate_memory.scope_moves import (
            ScopeMovePermit,
            ScopeMoveRefused,
            live_private,
            live_shared,
            refuse_leaving,
        )

        if not isinstance(permit, ScopeMovePermit):
            raise TypeError("a promotion is submitted only through scope_moves")
        item = conn.execute(
            sa.select(_items).where(_items.c.id == permit.note_id, visible(_items)).with_for_update()
        ).first()
        if item is None:
            raise ScopeMoveRefused(404, "memory_not_found")
        scope = str(
            Scope(
                item.scope_kind, group_id=item.scope_group_id, user_id=item.scope_user_id, agent_id=item.scope_agent_id
            )
        )
        if scope != permit.source:
            raise ScopeMoveRefused(409, "memory_not_shareable")
        if item.status != "active":
            raise ScopeMoveRefused(409, "memory_not_active")
        if not self._still_curates(conn, item, permit.actor_user_id):
            raise ScopeMoveRefused(409, "memory_not_shareable")
        refuse_leaving(
            {
                "scope": scope,
                "source_kind": item.source_kind,
                "source_ref": item.source_ref,
                "private_source_at": item.private_source_at,
            },
            permit.target,
            private_now=lambda note: live_private(note, conn=conn),
            shared_now=lambda note: live_shared(note, conn=conn),
        )

    def _still_curates(self, conn: Connection, item: Any, actor_user_id: str | None) -> bool:
        from app.agents_model import is_admin_manageable_system_agent
        from src.corporate_memory.scope import KIND_AGENT, KIND_AGENT_USER, KIND_USER

        if actor_user_id is None:
            return False
        if item.scope_kind in (KIND_USER, KIND_AGENT_USER):
            return item.scope_user_id == actor_user_id
        if item.scope_kind != KIND_AGENT:
            return False
        agent = conn.execute(
            sa.select(_agents).where(_agents.c.id == item.scope_agent_id).with_for_update(read=True)
        ).first()
        if agent is None:
            return False
        return agent.owner_user_id == actor_user_id or is_admin_manageable_system_agent(dict(agent._mapping))

    def latest_for_items(self, item_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, dict[str, Any]]:
        reader.require_notebook()
        wanted = list(dict.fromkeys(item_ids))
        if not wanted or not _curates(reader):
            return {}
        ranked = (
            sa.select(
                _links,
                sa.func.row_number()
                .over(partition_by=_links.c.personal_item_id, order_by=(_links.c.created_at.desc(), _links.c.id.desc()))
                .label("rank"),
            )
            .join(_items, _items.c.id == _links.c.personal_item_id)
            .where(_links.c.personal_item_id.in_(wanted), visible(_links), reader.item_clause(_items))
            .subquery()
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(ranked).where(ranked.c.rank == 1)).all()
        out = {}
        for row in rows:
            values = dict(row._mapping)
            values.pop("rank", None)
            out[values["personal_item_id"]] = values
        return out

    def lock_submitted(self, item_id: str, *, conn: Connection) -> dict[str, Any] | None:
        row = conn.execute(
            sa.select(_links)
            .where(_links.c.personal_item_id == item_id, _links.c.status == STATUS_SUBMITTED, visible(_links))
            .with_for_update()
        ).first()
        return dict(row._mapping) if row is not None else None

    def lock_submitted_for(self, item_ids: Sequence[str], *, conn: Connection) -> list[dict[str, Any]]:
        if not item_ids:
            return []
        rows = conn.execute(
            sa.select(_links)
            .where(_links.c.personal_item_id.in_(list(item_ids)), _links.c.status == STATUS_SUBMITTED, visible(_links))
            .order_by(_links.c.id)
            .with_for_update()
        ).all()
        return [dict(r._mapping) for r in rows]

    def lock_holders(self, link_id: str, *, conn: Connection) -> list[dict[str, Any]]:
        thread_id = promotion_thread(link_id)
        conn.execute(
            sa.select(_proposals.c.id)
            .where(
                visible(_proposals),
                _proposals.c.id.in_(
                    sa.select(_evidence.c.proposal_id).where(
                        _evidence.c.source == PROMOTION_SOURCE,
                        _evidence.c.thread_id == thread_id,
                        _evidence.c.withdrawn_at.is_(None),
                        visible(_evidence),
                    )
                ),
            )
            .order_by(_proposals.c.id)
            .with_for_update()
        ).all()
        return self._holders(conn, thread_id)

    def _holders(self, conn: Connection, thread_id: str) -> list[dict[str, Any]]:
        created = (
            sa.select(_revisions.c.item_id)
            .where(_revisions.c.proposal_id == _proposals.c.id, visible(_revisions))
            .order_by(_revisions.c.revision)
            .limit(1)
            .correlate(_proposals)
            .scalar_subquery()
        )
        rows = conn.execute(
            sa.select(
                _proposals.c.id,
                _proposals.c.status,
                _proposals.c.action,
                _proposals.c.target_kind,
                _proposals.c.target_id,
                _proposals.c.policy_decision,
                _proposals.c.decided_at,
                created.label("created_item_id"),
            )
            .where(
                visible(_proposals),
                _proposals.c.id.in_(
                    sa.select(_evidence.c.proposal_id).where(
                        _evidence.c.source == PROMOTION_SOURCE,
                        _evidence.c.thread_id == thread_id,
                        _evidence.c.withdrawn_at.is_(None),
                        visible(_evidence),
                    )
                ),
            )
            .order_by(_proposals.c.decided_at.desc().nulls_first(), _proposals.c.id)
        ).all()
        return [dict(r._mapping) for r in rows]

    def reconcile(self, *, after: tuple[datetime, str] | None, limit: int, settle: Settle) -> ReconcileResult:
        page = sa.select(_links).where(_links.c.status == STATUS_SUBMITTED, visible(_links))
        if after is not None:
            page = page.where(
                sa.tuple_(_links.c.created_at, _links.c.id) > sa.tuple_(sa.literal(after[0]), sa.literal(after[1]))
            )
        page = page.order_by(_links.c.created_at, _links.c.id).limit(limit)
        settled = 0
        with self._engine.begin() as conn:
            links = [dict(r._mapping) for r in conn.execute(page.with_for_update(skip_locked=True))]
            for link in links:
                signal = conn.execute(
                    sa.select(_signals).where(_signals.c.id == link["signal_id"], visible(_signals))
                ).first()
                outcome = settle(
                    dict(signal._mapping) if signal is not None else None,
                    self._holders(conn, promotion_thread(link["id"])),
                )
                if outcome is None:
                    continue
                conn.execute(
                    sa.update(_links)
                    .where(_links.c.id == link["id"], _links.c.status == STATUS_SUBMITTED)
                    .values(
                        status=outcome.status,
                        target_kind=outcome.target_kind,
                        target_action=outcome.target_action,
                        target_ref=outcome.target_ref,
                        decided_at=sa.func.now(),
                    )
                )
                settled += 1
        cursor = (links[-1]["created_at"], links[-1]["id"]) if links else None
        return ReconcileResult(scanned=len(links), settled=settled, cursor=cursor)
