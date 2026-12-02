from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible_sql, with_run
from src.brain_testing.context import stamp_value

_HUMAN = "('approved', 'denied', 'answered', 'dismissed')"
_STATE = (
    "CASE WHEN outcome IS NOT NULL THEN outcome "
    "WHEN parked_frame IS NOT NULL THEN 'pending' "
    "WHEN COALESCE(deadline, raised_at + interval '30 minutes') + interval '1 minute' < now() THEN 'unknown' "
    "ELSE 'pending' END"
)
_SECONDS = "GREATEST(EXTRACT(EPOCH FROM resolved_at - raised_at)::double precision, 0)"


def _percentile(p: str) -> str:
    return f"percentile_cont({p}) WITHIN GROUP (ORDER BY {_SECONDS}) FILTER (WHERE outcome IN {_HUMAN})"


_KINDS = (
    f"SELECT kind, count(*) AS raised, count(*) FILTER (WHERE outcome IN {_HUMAN}) AS answered_by_people, "
    f"count(*) FILTER (WHERE {_STATE} = 'pending') AS pending, "
    f"count(*) FILTER (WHERE {_STATE} = 'unknown') AS unknown, "
    f"{_percentile('0.5')} AS median_seconds, {_percentile('0.9')} AS p90_seconds "
    f"FROM chat_card_facts WHERE raised_at >= :since AND {visible_sql('chat_card_facts')} "
    "GROUP BY kind ORDER BY kind"
)
_OUTCOMES = (
    "SELECT kind, state AS outcome, resolved_surface AS surface, count(*) AS cards, "
    f"{_percentile('0.5')} AS median_seconds, {_percentile('0.9')} AS p90_seconds "
    f"FROM (SELECT *, {_STATE} AS state FROM chat_card_facts WHERE raised_at >= :since "
    f"AND {visible_sql('chat_card_facts')}) cards "
    "GROUP BY kind, state, resolved_surface ORDER BY kind, state, resolved_surface"
)
_PUSHES = (
    "SELECT kind, count(*) AS sent, count(first_opened_at) AS opened FROM push_deliveries "
    "WHERE sent_at >= :since AND kind <> 'retract' GROUP BY kind ORDER BY kind"
)


class ChatCardFactsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record_raised(
        self, *, session_id: str, request_id: str, kind: str, raised_at: datetime, deadline: datetime | None
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_card_facts (session_id, request_id, kind, raised_at, deadline, test_run_id) "
                    "VALUES (:s, :r, :k, :at, :dl, :run) ON CONFLICT (session_id, request_id) DO UPDATE SET "
                    "raised_at = LEAST(chat_card_facts.raised_at, EXCLUDED.raised_at), "
                    "deadline = COALESCE(chat_card_facts.deadline, EXCLUDED.deadline)"
                ),
                {"s": session_id, "r": request_id, "k": kind, "at": raised_at, "dl": deadline, "run": stamp_value()},
            )

    def record_outcome(
        self,
        *,
        session_id: str,
        request_id: str,
        kind: str,
        outcome: str,
        resolved_at: datetime,
        resolved_surface: str | None,
        raised_at: datetime | None = None,
        deadline: datetime | None = None,
    ) -> None:
        params = {"s": session_id, "r": request_id, "o": outcome, "at": resolved_at, "surface": resolved_surface}
        with self._engine.begin() as conn:
            if raised_at is not None:
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_card_facts (session_id, request_id, kind, raised_at, deadline, test_run_id) "
                        "VALUES (:s, :r, :k, :raised, :dl, :run) ON CONFLICT (session_id, request_id) DO NOTHING"
                    ),
                    {
                        "s": session_id,
                        "r": request_id,
                        "k": kind,
                        "raised": raised_at,
                        "dl": deadline,
                        "run": stamp_value(),
                    },
                )
            conn.execute(
                sa.text(
                    "UPDATE chat_card_facts SET outcome = CAST(:o AS varchar), resolved_at = :at, resolved_surface = :surface "
                    "WHERE session_id = :s AND request_id = :r "
                    f"AND (outcome IS NULL OR (outcome = 'ended' AND CAST(:o AS varchar) IN {_HUMAN}))"
                ),
                params,
            )

    def record_parked(self, *, session_id: str, request_id: str, frame: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_card_facts (session_id, request_id, kind, raised_at, parked_frame, test_run_id) "
                    "VALUES (:s, :r, 'approval', now(), CAST(:f AS jsonb), :run) "
                    "ON CONFLICT (session_id, request_id) DO UPDATE SET parked_frame = EXCLUDED.parked_frame"
                ),
                {"s": session_id, "r": request_id, "f": json.dumps(frame), "run": stamp_value()},
            )

    def parked_cards(self, session_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT parked_frame FROM chat_card_facts WHERE session_id = :s AND outcome IS NULL "
                    f"AND parked_frame IS NOT NULL AND {visible_sql('chat_card_facts')} ORDER BY raised_at"
                ),
                with_run({"s": session_id}),
            ).scalars()
            return [dict(row) for row in rows if isinstance(row, dict)]

    def report(self, since: datetime, pushes_since: datetime) -> dict[str, list[dict[str, Any]]]:
        queries = (
            ("kinds", _KINDS, with_run({"since": since})),
            ("outcomes", _OUTCOMES, with_run({"since": since})),
            ("pushes", _PUSHES, {"since": pushes_since}),
        )
        with self._engine.connect().execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True
        ) as conn:
            return {
                name: [dict(row) for row in conn.execute(sa.text(query), params).mappings()]
                for name, query, params in queries
            }

    def scrub_sessions(self, session_ids: list[str]) -> int:
        if not session_ids:
            return 0
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE chat_card_facts SET parked_frame = NULL "
                    "WHERE session_id = ANY(:ids) AND parked_frame IS NOT NULL"
                ),
                {"ids": list(session_ids)},
            )
        return int(result.rowcount or 0)

    def prune_older_than(self, days: int) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM chat_card_facts WHERE COALESCE(raised_at, resolved_at) "
                    "< CURRENT_TIMESTAMP - (:days * interval '1 day')"
                ),
                {"days": int(days)},
            )
        return int(result.rowcount or 0)
