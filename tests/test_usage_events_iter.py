"""``src.usage_events`` walks a window page by page with the keyset cursor."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.usage_events import collect_server_events, iter_server_events


class _Repo:
    def __init__(self, n):
        t0 = datetime(2026, 9, 1, tzinfo=UTC)
        self.rows = [{"id": f"e{i:04d}", "occurred_at": t0 + timedelta(seconds=i), "props": {"n": i}} for i in range(n)]
        self.calls = []

    def list_server_events(self, event_type, since, *, limit=20000, after=None):
        self.calls.append(after)
        rows = self.rows if after is None else [r for r in self.rows if (r["occurred_at"], r["id"]) > after]
        return rows[:limit]


def test_iter_walks_every_page_and_stops_on_a_short_one():
    repo = _Repo(7)
    got = list(iter_server_events(repo, "x", datetime(2026, 1, 1, tzinfo=UTC), page_size=3))
    assert [r["props"]["n"] for r in got] == list(range(7))
    assert repo.calls == [None, (repo.rows[2]["occurred_at"], "e0002"), (repo.rows[5]["occurred_at"], "e0005")]


def test_iter_on_an_exact_page_multiple_asks_once_more_and_stops():
    repo = _Repo(6)
    assert len(list(iter_server_events(repo, "x", datetime(2026, 1, 1, tzinfo=UTC), page_size=3))) == 6
    assert len(repo.calls) == 3, "a full last page needs one more empty page to prove it was the last"


def test_collect_reports_truncation():
    repo = _Repo(10)
    events, truncated = collect_server_events(repo, "x", datetime(2026, 1, 1, tzinfo=UTC), max_events=4, page_size=3)
    assert [r["props"]["n"] for r in events] == [0, 1, 2, 3] and truncated is True
    events, truncated = collect_server_events(repo, "x", datetime(2026, 1, 1, tzinfo=UTC), max_events=100, page_size=3)
    assert len(events) == 10 and truncated is False
