from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.session_classification import SessionClassification

_TABLE = SessionClassification.__table__


def _effective() -> Any:
    decided = sa.func.coalesce(_TABLE.c.override_decision, _TABLE.c.decision)
    return sa.case((sa.and_(_TABLE.c.owner_restricted, decided == "normal"), "restricted"), else_=decided)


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

    def effective_decisions(self, source: str, thread_ids: Sequence[str]) -> dict[str, str]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_TABLE.c.thread_id, _effective().label("effective")).where(
                    _TABLE.c.source == source, _TABLE.c.thread_id.in_(ids)
                )
            )
            return {row.thread_id: row.effective for row in rows}

    def analysed_by_owner(self, source: str, thread_ids: Sequence[str], user_id: str) -> set[str]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select thread_id from session_facets "
                    "where source = :source and user_id = :user_id and thread_id = any(:ids)"
                ),
                {"source": source, "user_id": user_id, "ids": ids},
            )
            return {row.thread_id for row in rows}

    def held_back(self, source: str, thread_ids: Sequence[str], fail_safe: bool = False) -> dict[str, str | None]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        effective = _effective()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_TABLE.c.thread_id, _TABLE.c.user_id, effective.label("effective")).where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id.in_(ids),
                )
            ).all()
            known = {row.thread_id for row in rows}
            held = {row.thread_id: row.user_id for row in rows if row.effective != "normal"}
            if fail_safe:
                unclassified = [thread for thread in ids if thread not in known]
                if unclassified:
                    owners = dict(
                        conn.execute(
                            sa.text(
                                "select thread_id, user_id from session_facets "
                                "where source = :source and thread_id = any(:ids)"
                            ),
                            {"source": source, "ids": unclassified},
                        ).all()
                    )
                    held.update({thread: owners.get(thread) for thread in unclassified})
        return held

    def has_pending_not_saved(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.select(
                        sa.exists().where(
                            _effective() == "not_saved", _TABLE.c.purged_at.is_(None), _TABLE.c.user_id.is_not(None)
                        )
                    )
                ).scalar()
            )

    def due_for_purge(
        self, before: datetime, limit: int, after: tuple[datetime, str] | None = None
    ) -> list[dict[str, Any]]:
        effective = _effective()
        due_at = sa.func.greatest(
            _TABLE.c.classified_at, sa.func.coalesce(_TABLE.c.override_at, _TABLE.c.classified_at)
        )
        conditions = [
            effective == "not_saved",
            _TABLE.c.purged_at.is_(None),
            _TABLE.c.user_id.is_not(None),
            due_at < before,
        ]
        if after is not None:
            conditions.append(sa.tuple_(due_at, _TABLE.c.thread_id) > sa.tuple_(after[0], after[1]))
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_TABLE.c.source, _TABLE.c.thread_id, _TABLE.c.user_id, due_at.label("due_at"))
                .where(*conditions)
                .order_by(due_at, _TABLE.c.thread_id)
                .limit(limit)
            )
            return [dict(row) for row in rows.mappings()]

    def scored_page(self, limit: int, after: tuple[str, str] | None = None) -> list[dict[str, Any]]:
        conditions = [
            _TABLE.c.purged_at.is_(None),
            _TABLE.c.override_decision.is_(None),
            _TABLE.c.thresholds_version != 0,
            sa.text("session_classification.scores <> '{}'::jsonb"),
        ]
        if after is not None:
            conditions.append(sa.tuple_(_TABLE.c.source, _TABLE.c.thread_id) > sa.tuple_(after[0], after[1]))
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(
                    _TABLE.c.source,
                    _TABLE.c.thread_id,
                    _TABLE.c.scores,
                    _TABLE.c.decision,
                    _TABLE.c.thresholds_version,
                )
                .where(*conditions)
                .order_by(_TABLE.c.source, _TABLE.c.thread_id)
                .limit(limit)
            )
            return [dict(row) for row in rows.mappings()]

    def redecide(
        self,
        source: str,
        thread_id: str,
        *,
        decision: str,
        thresholds_version: int,
        was_decision: str,
        was_version: int,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(_TABLE)
                .where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id == thread_id,
                    _TABLE.c.decision == was_decision,
                    _TABLE.c.thresholds_version == was_version,
                    _TABLE.c.purged_at.is_(None),
                )
                .values(decision=decision, thresholds_version=thresholds_version)
            )
        return result.rowcount > 0

    def mark_purged(self, source: str, thread_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_TABLE)
                .where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
                .values(purged_at=sa.func.now())
            )

    def report(self, since: datetime, limit: int) -> dict[str, Any]:
        effective = _effective()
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
                    _TABLE.c.owner_restricted,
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

    def set_owner_restricted(self, source: str, thread_id: str, user_id: str, restricted: bool) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.select(_TABLE.c.user_id, _TABLE.c.thresholds_version).where(
                    _TABLE.c.source == source, _TABLE.c.thread_id == thread_id
                )
            ).first()
            if row is None:
                owner = conn.execute(
                    sa.text("select user_id from session_facets where source = :source and thread_id = :thread"),
                    {"source": source, "thread": thread_id},
                ).scalar()
                if owner is None or str(owner) != user_id or not restricted:
                    return False
                conn.execute(
                    pg_insert(_TABLE).values(
                        source=source,
                        thread_id=thread_id,
                        user_id=user_id,
                        decision="restricted",
                        thresholds_version=0,
                        owner_restricted=True,
                    )
                )
                return True
            if row.user_id != user_id:
                return False
            if not restricted and row.thresholds_version == 0:
                conn.execute(sa.delete(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id))
                return True
            conn.execute(
                sa.update(_TABLE)
                .where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
                .values(owner_restricted=restricted)
            )
        return True
