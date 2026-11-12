"""Repository for ``user_journey_state`` (v92).

Per-user onboarding "journey" state — the backend foundation for the
chat-driven onboarding flow. Mirrors the prototype's ``JOURNEY_DEFAULT``
shape: a handful of booleans tracking which onboarding milestones a user
has hit, plus a running count of successful answers.

Modeled on ``src/repositories/user_stack_subscriptions.py``.
"""

from __future__ import annotations

from typing import Any

import duckdb

#: Canonical default state — returned verbatim when a user has no row yet.
JOURNEY_DEFAULT: dict[str, Any] = {
    "first_asked": False,
    "stack_setup_done": False,
    "explored_stack": False,
    "catalog_discovered": False,
    "use_anywhere": False,
    "agent_created": False,
    "onboarded": False,
    "successful_answers": 0,
}

_BOOL_FIELDS = (
    "first_asked",
    "stack_setup_done",
    "explored_stack",
    "catalog_discovered",
    "use_anywhere",
    "agent_created",
    "onboarded",
)
_INT_FIELDS = ("successful_answers",)
_ALL_FIELDS = _BOOL_FIELDS + _INT_FIELDS


def _changed_columns(fields: dict[str, Any]) -> str:
    return ", ".join([*(f"{name} = EXCLUDED.{name}" for name in _ALL_FIELDS if name in fields), "updated_at = now()"])


class UserJourneyRepository:
    def __init__(self, conn: duckdb.DuckDBPyConnection):
        self.conn = conn

    def get(self, user_id: str) -> dict[str, Any]:
        """Return the user's journey state, or the defaults if no row exists."""
        row = self.conn.execute(
            "SELECT first_asked, stack_setup_done, explored_stack, "
            "catalog_discovered, use_anywhere, agent_created, onboarded, successful_answers "
            "FROM user_journey_state WHERE user_id = ?",
            [user_id],
        ).fetchone()
        if row is None:
            return dict(JOURNEY_DEFAULT)
        return {
            "first_asked": bool(row[0]),
            "stack_setup_done": bool(row[1]),
            "explored_stack": bool(row[2]),
            "catalog_discovered": bool(row[3]),
            "use_anywhere": bool(row[4]),
            "agent_created": bool(row[5]),
            "onboarded": bool(row[6]),
            "successful_answers": int(row[7]),
        }

    def update(self, user_id: str, **fields: Any) -> dict[str, Any]:
        """Partial upsert — only the passed fields change; unknown keys are
        rejected. Returns the resulting full state."""
        unknown = set(fields) - set(_ALL_FIELDS)
        if unknown:
            raise ValueError(f"Unknown journey field(s): {sorted(unknown)}")

        row = {**JOURNEY_DEFAULT, **fields}
        self.conn.execute(
            f"INSERT INTO user_journey_state (user_id, {', '.join(_ALL_FIELDS)}, updated_at) "
            f"VALUES (?, {', '.join('?' for _ in _ALL_FIELDS)}, now()) "
            f"ON CONFLICT (user_id) DO UPDATE SET {_changed_columns(fields)}",
            [user_id, *(row[name] for name in _ALL_FIELDS)],
        )
        return self.get(user_id)

    def reset(self, user_id: str) -> None:
        """Drop the user's journey row, reverting them to defaults."""
        self.conn.execute("DELETE FROM user_journey_state WHERE user_id = ?", [user_id])
