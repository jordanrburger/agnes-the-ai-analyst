from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_HUMAN = "('approved', 'denied', 'answered', 'dismissed')"
_STATE = (
    "CASE WHEN outcome IS NOT NULL THEN outcome "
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
    "FROM chat_card_facts WHERE raised_at >= :since GROUP BY kind ORDER BY kind"
)
_OUTCOMES = (
    "SELECT kind, state AS outcome, resolved_surface AS surface, count(*) AS cards, "
    f"{_percentile('0.5')} AS median_seconds, {_percentile('0.9')} AS p90_seconds "
    f"FROM (SELECT *, {_STATE} AS state FROM chat_card_facts WHERE raised_at >= :since) cards "
    "GROUP BY kind, state, resolved_surface ORDER BY kind, state, resolved_surface"
)
_PUSHES = (
    "SELECT kind, count(sent_at) AS sent, count(first_opened_at) AS opened FROM push_deliveries "
    "WHERE created_at >= :since AND kind <> 'retract' GROUP BY kind ORDER BY kind"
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
                    "INSERT INTO chat_card_facts (session_id, request_id, kind, raised_at, deadline) "
                    "VALUES (:s, :r, :k, :at, :dl) ON CONFLICT (session_id, request_id) DO UPDATE SET "
                    "raised_at = LEAST(chat_card_facts.raised_at, EXCLUDED.raised_at), "
                    "deadline = COALESCE(chat_card_facts.deadline, EXCLUDED.deadline)"
                ),
                {"s": session_id, "r": request_id, "k": kind, "at": raised_at, "dl": deadline},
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
                        "INSERT INTO chat_card_facts (session_id, request_id, kind, raised_at, deadline) "
                        "VALUES (:s, :r, :k, :raised, :dl) ON CONFLICT (session_id, request_id) DO NOTHING"
                    ),
                    {"s": session_id, "r": request_id, "k": kind, "raised": raised_at, "dl": deadline},
                )
            conn.execute(
                sa.text(
                    "UPDATE chat_card_facts SET outcome = CAST(:o AS varchar), resolved_at = :at, resolved_surface = :surface "
                    "WHERE session_id = :s AND request_id = :r "
                    f"AND (outcome IS NULL OR (outcome = 'ended' AND CAST(:o AS varchar) IN {_HUMAN}))"
                ),
                params,
            )

    def report(self, since: datetime, pushes_since: datetime) -> dict[str, list[dict[str, Any]]]:
        queries = (("kinds", _KINDS, since), ("outcomes", _OUTCOMES, since), ("pushes", _PUSHES, pushes_since))
        with self._engine.connect().execution_options(
            isolation_level="REPEATABLE READ", postgresql_readonly=True
        ) as conn:
            return {
                name: [dict(row) for row in conn.execute(sa.text(query), {"since": start}).mappings()]
                for name, query, start in queries
            }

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
