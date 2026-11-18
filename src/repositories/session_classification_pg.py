from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.session_classification import (
    SessionClassification,
    SessionClassificationHistory,
    SessionSensitivityState,
)
from src.models.session_classification_chunk import SessionClassificationChunk

_TABLE = SessionClassification.__table__
_CHUNKS = SessionClassificationChunk.__table__
_HISTORY = SessionClassificationHistory.__table__
_STATE = SessionSensitivityState.__table__
ENABLED_SINCE_KEY = "enabled_since"


def _effective() -> Any:
    decided = sa.func.coalesce(_TABLE.c.override_decision, _TABLE.c.decision)
    return sa.case((sa.and_(_TABLE.c.owner_restricted, decided == "normal"), "restrict"), else_=decided)


class SessionClassificationPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def save_rating(
        self,
        source: str,
        thread_id: str,
        *,
        user_id: str | None,
        provider: str | None,
        status: str,
        error: str | None,
        categories: Mapping[str, Any],
        extras: Mapping[str, Any],
        versions: Mapping[str, Any],
        checked: Sequence[Sequence[str]],
        checked_chars: int,
        decision: str,
        last_event_at: datetime | None,
        chunks: Sequence[Mapping[str, Any]],
        thresholds_version: int = 1,
    ) -> None:
        values = {
            "user_id": user_id,
            "provider": provider,
            "status": status,
            "error": error,
            "categories": dict(categories),
            "extras": dict(extras),
            "versions": dict(versions),
            "checked": [list(pair) for pair in checked],
            "checked_chars": checked_chars,
            "decision": decision,
            "thresholds_version": thresholds_version,
            "last_event_at": last_event_at,
            "rated_at": sa.func.now(),
            "classified_at": sa.func.now(),
            "erase_due_at": None,
        }
        if status == "ok":
            values.update(attempts=0, error_mark=False, error=None)
        with self._engine.begin() as conn:
            where = (_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
            previous = conn.execute(sa.select(_TABLE).where(*where).with_for_update()).mappings().first()
            if previous is not None and previous["rated_at"] is not None:
                conn.execute(
                    sa.insert(_HISTORY).values(
                        source=source,
                        thread_id=thread_id,
                        rated_at=previous["rated_at"],
                        provider=previous["provider"],
                        status=previous["status"],
                        categories=previous["categories"],
                        versions=previous["versions"],
                        decision=previous["decision"],
                    )
                )
            stmt = pg_insert(_TABLE).values(source=source, thread_id=thread_id, **values)
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["source", "thread_id"],
                    set_={key: stmt.excluded[key] for key in values},
                )
            )
            conn.execute(sa.delete(_CHUNKS).where(_CHUNKS.c.source == source, _CHUNKS.c.thread_id == thread_id))
            if chunks:
                conn.execute(
                    sa.insert(_CHUNKS),
                    [
                        {
                            "source": source,
                            "thread_id": thread_id,
                            "idx": chunk["idx"],
                            "sha256": chunk["sha256"],
                            "chars": chunk["chars"],
                            "details": dict(chunk.get("details") or {}),
                        }
                        for chunk in chunks
                    ],
                )

    def record_error(
        self,
        source: str,
        thread_id: str,
        *,
        user_id: str | None,
        provider: str | None,
        error: str,
        error_after: int,
    ) -> int:
        stmt = pg_insert(_TABLE).values(
            source=source,
            thread_id=thread_id,
            user_id=user_id,
            provider=provider,
            status="error",
            error=error,
            attempts=1,
            error_mark=1 >= error_after,
            decision="pending",
            thresholds_version=1,
        )
        attempts = _TABLE.c.attempts + 1
        stmt = stmt.on_conflict_do_update(
            index_elements=["source", "thread_id"],
            set_={
                "user_id": sa.func.coalesce(stmt.excluded.user_id, _TABLE.c.user_id),
                "provider": stmt.excluded.provider,
                "status": "error",
                "error": stmt.excluded.error,
                "attempts": attempts,
                "error_mark": sa.or_(_TABLE.c.error_mark, attempts >= error_after),
            },
        ).returning(_TABLE.c.attempts)
        with self._engine.begin() as conn:
            return int(conn.execute(stmt).scalar_one())

    def chunk_details(self, source: str, thread_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(_CHUNKS)
                .where(_CHUNKS.c.source == source, _CHUNKS.c.thread_id == thread_id)
                .order_by(_CHUNKS.c.idx)
            ).mappings()
            return [dict(row) for row in rows]

    def set_erase_due(self, source: str, thread_id: str, at: datetime | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_TABLE)
                .where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id)
                .values(erase_due_at=at)
            )

    def schedule_erase_due(self, hold_days: int) -> int:
        decided = sa.func.coalesce(_TABLE.c.override_decision, _TABLE.c.decision)
        started = sa.func.greatest(
            _TABLE.c.classified_at, sa.func.coalesce(_TABLE.c.override_at, _TABLE.c.classified_at)
        )
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(_TABLE)
                .where(decided == "erase", _TABLE.c.erase_due_at.is_(None), _TABLE.c.purged_at.is_(None))
                .values(erase_due_at=started + timedelta(days=hold_days))
            )
        return result.rowcount

    def drop_provider_details(self, source: str, thread_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(_CHUNKS)
                .where(_CHUNKS.c.source == source, _CHUNKS.c.thread_id == thread_id)
                .values(details={})
            )
            conn.execute(
                sa.update(_TABLE).where(_TABLE.c.source == source, _TABLE.c.thread_id == thread_id).values(extras={})
            )

    def enabled_since(self) -> datetime:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(_STATE)
                .values(key=ENABLED_SINCE_KEY, value=now.isoformat(), updated_at=now)
                .on_conflict_do_nothing(index_elements=["key"])
            )
            value = conn.execute(sa.select(_STATE.c.value).where(_STATE.c.key == ENABLED_SINCE_KEY)).scalar_one()
        return datetime.fromisoformat(value)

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
                            _effective() == "erase", _TABLE.c.purged_at.is_(None), _TABLE.c.user_id.is_not(None)
                        )
                    )
                ).scalar()
            )

    def due_for_purge(
        self, now: datetime, limit: int, after: tuple[datetime, str] | None = None
    ) -> list[dict[str, Any]]:
        due_at = _TABLE.c.erase_due_at
        conditions = [
            _effective() == "erase",
            _TABLE.c.purged_at.is_(None),
            _TABLE.c.user_id.is_not(None),
            due_at <= now,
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
            _TABLE.c.provider == "builtin",
            _TABLE.c.categories != sa.text("'{}'::jsonb"),
        ]
        if after is not None:
            conditions.append(sa.tuple_(_TABLE.c.source, _TABLE.c.thread_id) > sa.tuple_(after[0], after[1]))
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.select(
                    _TABLE.c.source,
                    _TABLE.c.thread_id,
                    _TABLE.c.categories,
                    _TABLE.c.versions,
                    _TABLE.c.decision,
                    _TABLE.c.rated_at,
                    _TABLE.c.last_event_at,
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
        was_decision: str,
        was_rated_at: datetime | None,
        erase_after: timedelta,
        categories: Mapping[str, Any] | None = None,
        versions: Mapping[str, Any] | None = None,
    ) -> bool:
        values: dict[str, Any] = {"decision": decision}
        if decision != "erase":
            values["erase_due_at"] = None
        elif was_decision != "erase":
            values["erase_due_at"] = _TABLE.c.last_event_at + erase_after
        if categories is not None:
            values["categories"] = dict(categories)
        if versions is not None:
            values["versions"] = dict(versions)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(_TABLE)
                .where(
                    _TABLE.c.source == source,
                    _TABLE.c.thread_id == thread_id,
                    _TABLE.c.decision == was_decision,
                    _TABLE.c.rated_at.is_not_distinct_from(was_rated_at),
                    _TABLE.c.purged_at.is_(None),
                )
                .values(**values)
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
                    _TABLE.c.categories,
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
            "erase_due_at": None,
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
                        decision="restrict",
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
