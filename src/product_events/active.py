from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

ACTIVE_WEEK_SQL = """
SELECT instance,
       to_char(occurred_at AT TIME ZONE 'UTC', 'IYYY-IW') AS iso_week,
       COUNT(DISTINCT person_id)                          AS active_people
FROM {table}
WHERE actor_kind = 'person' AND person_id IS NOT NULL
  AND (   (event = 'chat.answer_ended' AND ok)
       OR  event IN ('artifact.created', 'artifact.edited')
       OR (event = 'agent.run_ended' AND ok AND trigger IN ('manual', 'chat', 'api'))
       OR (event = 'session.ended' AND (attrs->>'turns')::int >= 1)
       OR (event = 'tool.called' AND coalesce(attrs->>'reported_by', 'server') = 'server'))
GROUP BY 1, 2
"""

_PERSON_RUN_TRIGGERS = frozenset({"manual", "chat", "api"})


def _turns_at_least_one(attrs: Mapping[str, Any]) -> bool:
    turns = attrs.get("turns")
    if isinstance(turns, bool) or not isinstance(turns, (int, float)):
        return False
    return turns >= 1


def _reported_by_server(attrs: Mapping[str, Any]) -> bool:
    reported_by = attrs.get("reported_by")
    return (reported_by if reported_by is not None else "server") == "server"


def is_active_event(row: Mapping[str, Any]) -> bool:
    if row.get("actor_kind") != "person" or not row.get("person_id"):
        return False
    event = row.get("event")
    attrs = row.get("attrs") or {}
    answered = row.get("ok") is True
    if event == "chat.answer_ended":
        return answered
    if event in ("artifact.created", "artifact.edited"):
        return True
    if event == "agent.run_ended":
        return answered and row.get("trigger") in _PERSON_RUN_TRIGGERS
    if event == "session.ended":
        return _turns_at_least_one(attrs)
    if event == "tool.called":
        return _reported_by_server(attrs)
    return False


def is_active_week(events: Iterable[Mapping[str, Any]]) -> bool:
    return any(is_active_event(event) for event in events)


def _iso_week(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%G-%V")


def active_people_by_week(events: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], int]:
    people: dict[tuple[str, str], set[str]] = {}
    for event in events:
        if not is_active_event(event):
            continue
        key = (str(event["instance"]), _iso_week(event["occurred_at"]))
        people.setdefault(key, set()).add(str(event["person_id"]))
    return {key: len(members) for key, members in people.items()}
