from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.session_classification import SessionClassification

_TABLE = SessionClassification.__table__


class SessionClassificationPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def upsert(
        self,
        *,
        source: str,
        thread_id: str,
        user_id: str | None,
        scores: Mapping[str, float],
        reasons: Mapping[str, str],
        decision: str,
        thresholds_version: int,
        model: str | None,
        prompt_version: int | None,
        conversation_end: datetime | None,
    ) -> None:
        values = {
            "source": source,
            "thread_id": thread_id,
            "user_id": user_id,
            "scores": dict(scores),
            "reasons": dict(reasons),
            "decision": decision,
            "thresholds_version": thresholds_version,
            "model": model,
            "prompt_version": prompt_version,
            "conversation_end": conversation_end,
            "classified_at": sa.func.now(),
        }
        stmt = pg_insert(_TABLE).values(**values)
        stmt = stmt.on_conflict_do_update(
            index_elements=["source", "thread_id"],
            set_={key: stmt.excluded[key] for key in values if key not in ("source", "thread_id")},
            where=sa.or_(
                _TABLE.c.conversation_end.is_(None),
                stmt.excluded.conversation_end.is_(None),
                stmt.excluded.conversation_end >= _TABLE.c.conversation_end,
            ),
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def get(self, source: str, thread_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.select(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id))
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def rows_for_threads(self, source: str, thread_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(sa.select(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id.in_(ids)))
            return {row["thread_id"]: dict(row) for row in rows.mappings()}

    def held_back(self, source: str, thread_ids: Sequence[str]) -> dict[str, str | None]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        effective = sa.func.coalesce(_TABLE.c.override_decision, _TABLE.c.decision)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_TABLE.c.thread_id, _TABLE.c.user_id).where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id.in_(ids),
                    effective != "normal",
                )
            )
            return {row.thread_id: row.user_id for row in rows}

    def due_for_purge(self, before: datetime, limit: int) -> list[dict[str, Any]]:
        effective = sa.func.coalesce(_TABLE.c.override_decision, _TABLE.c.decision)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_TABLE.c.source, _TABLE.c.thread_id, _TABLE.c.user_id)
                .where(
                    effective == "not_saved",
                    _TABLE.c.purged_at.is_(None),
                    _TABLE.c.classified_at < before,
                )
                .order_by(_TABLE.c.classified_at)
                .limit(limit)
            )
            return [dict(row) for row in rows.mappings()]

    def mark_purged(self, source: str, thread_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_TABLE)
                .where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
                .values(purged_at=sa.func.now())
            )

    def report(self, since: datetime, limit: int) -> dict[str, Any]:
        effective = sa.func.coalesce(_TABLE.c.override_decision, _TABLE.c.decision)
        window = _TABLE.c.classified_at >= since
        with self._engine.connect() as conn:
            counts = {
                row.decision: row.n
                for row in conn.execute(
                    sa.select(effective.label("decision"), sa.func.count().label("n")).where(window).group_by(effective)
                )
            }
            overridden = conn.execute(
                sa.select(sa.func.count()).where(window, _TABLE.c.override_decision.is_not(None))
            ).scalar_one()
            purged = conn.execute(
                sa.select(sa.func.count()).where(window, _TABLE.c.purged_at.is_not(None))
            ).scalar_one()
            held = conn.execute(
                sa.select(
                    _TABLE.c.source,
                    _TABLE.c.thread_id,
                    _TABLE.c.user_id,
                    _TABLE.c.decision,
                    _TABLE.c.scores,
                    _TABLE.c.reasons,
                    _TABLE.c.classified_at,
                    _TABLE.c.override_decision,
                    _TABLE.c.override_by,
                    _TABLE.c.override_at,
                    _TABLE.c.purged_at,
                )
                .where(window, effective != "normal")
                .order_by(_TABLE.c.classified_at.desc())
                .limit(limit)
            ).mappings()
            held_rows = [dict(row) for row in held]
            unclassified = conn.execute(
                sa.text(
                    "select count(*) from session_facets f where f.source = 'analyst' and not exists ("
                    "select 1 from session_classification c where c.source = f.source and c.thread_id = f.thread_id)"
                )
            ).scalar_one()
        return {
            "counts": counts,
            "overridden": overridden,
            "purged": purged,
            "unclassified": unclassified,
            "held": held_rows,
        }

    def set_override(self, source: str, thread_id: str, decision: str | None, by: str) -> bool:
        values = {
            "override_decision": decision,
            "override_by": by if decision else None,
            "override_at": sa.func.now() if decision else None,
        }
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id).values(**values)
            )
        return result.rowcount > 0
