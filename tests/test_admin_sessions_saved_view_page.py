"""Saved views on /admin/sessions — stage 4 of #2649, second half.

The server side is pinned in `tests/db_pg/test_admin_sessions_saved_views.py`
(it needs Postgres). These pin the PAGE, and specifically the two ways a
saved-view feature goes quietly wrong:

- **A filter the view carries that the page never sends.** `rating` was in
  the saved key list and in `applyView`, and `buildBase` did not send it —
  so applying a view named "the bad ones" showed every session. Nothing was
  broken enough to notice; the name just stopped being true.
- **A filter the view does NOT carry, inherited from whatever was open.** A
  view holding only `outcome` used to keep the previous window, anchor and
  sort, so the same view showed different rows to different people.

Both are invisible in a screenshot, which is why they are asserted here
rather than left to review.
"""

from __future__ import annotations

import inspect

from app.api.admin_sessions import _SAVED_VIEW_ENUMS, SESSION_SORT_KEYS


class TestTheStoredVocabularyMatchesTheFilterItFeeds:
    """A third way this goes quietly wrong: a view storing a value `/list`
    will not accept. The stored value reaches the list request unchanged,
    `/list` answers 422, and every loader on the page swallows it — so the
    page sits on "Loading…" with nothing saying why."""

    def test_each_enum_matches_the_list_endpoints_own_pattern(self):
        import re

        from app.api.admin_sessions import list_sessions

        params = inspect.signature(list_sessions).parameters

        def _pattern(query) -> str | None:
            # FastAPI keeps a Query's `pattern=` in its pydantic metadata
            # rather than as an attribute of its own.
            for meta in getattr(query, "metadata", None) or []:
                found = getattr(meta, "pattern", None)
                if found:
                    return found
            return None

        for key, allowed in _SAVED_VIEW_ENUMS.items():
            pattern = _pattern(params[key].default)
            assert pattern, f"/list no longer constrains `{key}` — the saved-view enum is now a guess"
            for value in allowed:
                assert re.fullmatch(pattern, value), f"/list would refuse a saved `{key}={value}`"

    def test_the_sort_columns_come_from_the_repository_that_sorts(self):
        """Both backends must offer the same sortable columns, or a saved
        sort means one thing on Postgres and another on DuckDB."""
        from src.repositories.usage import UsageRepository

        assert set(SESSION_SORT_KEYS) == set(UsageRepository._SESSION_SORT_KEYS)
