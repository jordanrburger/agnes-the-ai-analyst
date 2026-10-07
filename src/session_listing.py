"""The sessions listing's public vocabulary — what a caller may ask for.

Deliberately not inside either repository. The two backends each hold their
own map from a sort key to the SQL expression that implements it, and those
expressions differ (`tool_calls` is a version-aware `CASE` on both, but the
rest of each map is that dialect's business). The *names* are not a backend
detail: they are the contract `/list`'s `sort` parameter and a saved view's
stored `sort` are written against, so they live somewhere neither backend
owns.

Reaching into `usage_pg._SESSION_SORT_KEYS` to validate a saved view — which
is what this module replaces — coupled the saved-view contract to one
implementation's private name, and to the Postgres one specifically, on a
page that serves both backends.

`tests/db_pg/test_usage_contract.py` asserts both repositories cover exactly
these keys, so a backend cannot quietly grow or lose one.
"""

from __future__ import annotations

#: Columns the sessions listing can be sorted by, newest-first by default.
#: `cost` is deliberately absent — it is computed per row from a Python price
#: table, and sorting on it in SQL would mean restating that table in SQL.
SESSION_SORT_KEYS: tuple[str, ...] = (
    "started_at",
    "uploaded_at",
    "ended_at",
    "tool_calls",
    "tool_errors",
    "active_seconds",
    "username",
    "primary_model",
    "total_tokens",
)

SESSION_SOURCES: tuple[str, ...] = ("chat", "cli", "upload", "telemetry")

SESSION_SOURCE_PATTERN = "^(" + "|".join(SESSION_SOURCES) + ")$"

#: Directions a `sort` may carry, as `<key>:<direction>`.
SESSION_SORT_DIRECTIONS: tuple[str, ...] = ("asc", "desc")

#: The default, matching the page and `/list`'s own `Query` default.
DEFAULT_SESSION_SORT = "started_at:desc"

#: Longest search term `/search` accepts. A saved view carrying a longer `q`
#: would store cleanly and then 422 the moment anybody applied it.
MAX_SEARCH_TERM_LENGTH = 200

#: Shortest search term that is worth scanning transcripts for.
MIN_SEARCH_TERM_LENGTH = 2
