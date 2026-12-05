"""``web_journey_samples`` — client-side web-chat journey timings, on Postgres.

PG-side by necessity, not by preference: this is a Postgres-only table (A3
PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"), so Postgres
is the only backend on which any of this can run at all. There is no DuckDB
sibling to parametrize against, matching ``test_llm_calls_pg.py``'s PG-only
shape.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine_at_head):
    from src.repositories.web_journeys_pg import WebJourneysPgRepository

    return WebJourneysPgRepository(pg_engine_at_head)


def _sample(journey="chat_load", duration_ms=100.0, long_tasks=0, long_task_ms=0.0, layout_shift=0.0):
    return {
        "journey": journey,
        "duration_ms": duration_ms,
        "long_tasks": long_tasks,
        "long_task_ms": long_task_ms,
        "layout_shift": layout_shift,
    }


def test_record_inserts_all_samples(repo):
    assert repo.record([_sample(), _sample(journey="chat_new")]) == 2
    assert repo.record([]) == 0


def test_summary_computes_percentiles_per_journey(repo):
    # 10 samples at 100..1000ms so p50/p75/p95 land on recognizable values.
    repo.record([_sample(duration_ms=float(i * 100)) for i in range(1, 11)])
    since = datetime.now(UTC) - timedelta(days=1)
    rows = repo.summary(since)
    assert len(rows) == 1
    row = rows[0]
    assert row["journey"] == "chat_load"
    assert row["n"] == 10
    assert row["low_sample"] is False
    assert row["p50_ms"] == pytest.approx(550.0)
    assert row["p95_ms"] > row["p75_ms"] > row["p50_ms"]


def test_summary_flags_low_sample_journeys_with_null_percentiles(repo):
    repo.record([_sample(journey="chat_open") for _ in range(3)])
    since = datetime.now(UTC) - timedelta(days=1)
    rows = repo.summary(since)
    assert len(rows) == 1
    row = rows[0]
    assert row["n"] == 3
    assert row["low_sample"] is True
    assert row["p50_ms"] is None
    assert row["p95_ms"] is None


def test_summary_excludes_samples_before_since(repo):
    repo.record([_sample()])
    since = datetime.now(UTC) + timedelta(minutes=1)
    assert repo.summary(since) == []


def test_summary_reports_long_task_and_layout_shift_aggregates(repo):
    repo.record(
        [
            _sample(journey="chat_first_token", long_tasks=1, long_task_ms=60.0, layout_shift=0.01),
            _sample(journey="chat_first_token", long_tasks=3, long_task_ms=200.0, layout_shift=0.05),
            _sample(journey="chat_first_token", long_tasks=2, long_task_ms=120.0, layout_shift=0.02),
            _sample(journey="chat_first_token", long_tasks=0, long_task_ms=0.0, layout_shift=0.0),
            _sample(journey="chat_first_token", long_tasks=5, long_task_ms=300.0, layout_shift=0.08),
        ]
    )
    since = datetime.now(UTC) - timedelta(days=1)
    row = repo.summary(since)[0]
    assert row["low_sample"] is False
    assert row["long_tasks_mean"] == pytest.approx((1 + 3 + 2 + 0 + 5) / 5)
    assert row["long_task_ms_p95"] > 0
    assert row["layout_shift_p75"] > 0


def test_prune_older_than(repo):
    old_cutoff = datetime.now(UTC) - timedelta(days=100)
    repo.record([_sample()])
    # Backdate the row directly since `record()` always stamps "now".
    with repo._engine.begin() as conn:
        import sqlalchemy as sa

        conn.execute(sa.text("UPDATE web_journey_samples SET recorded_at = :ts"), {"ts": old_cutoff})
    repo.record([_sample()])
    assert repo.prune_older_than(90) == 1
    since = datetime.now(UTC) - timedelta(days=365)
    total_n = sum(r["n"] for r in repo.summary(since))
    assert total_n == 1


def _ev(kind, path="/chat", visit="visit0001", **extra):
    return {"kind": kind, "path": path, "visit": visit, **extra}


@pytest.mark.parametrize(
    "path, route",
    [
        ("/", "/"),
        ("/chat", "/chat"),
        ("/chat?x=1#h", "/chat"),
        ("/agents/42", "/agents/:id"),
        ("/artifacts/3f2c9a10-1b2c-4d3e-8f90-123456789abc", "/artifacts/:id"),
        ("/apps/detail/my-app", "/apps/detail/my-app"),
        ("/s/abcDEF123456xyz", "/s/:id"),
    ],
)
def test_route_of(path, route):
    from src.repositories.web_journeys_pg import route_of

    assert route_of(path) == route


def test_events_summary_ranks_a_scripted_visit(repo):
    since = datetime.now(UTC) - timedelta(days=1)
    assert repo.record_events("u1", []) == 0
    repo.record_events(
        "u1",
        [
            _ev("pageview", "/chat", "visit0001"),
            _ev("timing", "/chat", "visit0001", name="page_load", duration_ms=800.0),
            _ev("timing", "/chat", "visit0001", name="page_time", duration_ms=5000.0),
            _ev("pageview", "/agents/7", "visit0001"),
            _ev("action", "/agents/7", "visit0001", name="click", detail="save"),
            _ev("action", "/agents/7", "visit0001", name="rage_click", detail="save"),
            _ev("error", "/agents/7", "visit0001", name="fetch", detail="GET /api/x", status=500),
        ],
    )
    repo.record_events("u2", [_ev("pageview", "/chat", "visit0002")])
    out = repo.events_summary(since, 20)
    pages = {r["route"]: r for r in out["pages"]}
    assert pages["/chat"]["views"] == 2 and pages["/chat"]["users"] == 2
    assert pages["/chat"]["median_time_ms"] == 5000.0
    assert pages["/agents/:id"]["views"] == 1
    exits = {r["route"]: r["visits"] for r in out["exits"]}
    assert exits == {"/agents/:id": 1, "/chat": 1}
    assert out["errors"][0]["message"] == "GET /api/x" and out["errors"][0]["status"] == 500
    assert out["actions"][0]["action"] == "rage_click"
    assert out["load"][0]["route"] == "/chat" and out["load"][0]["p50_ms"] == 800.0


def test_the_same_batch_stored_twice_keeps_one_copy_and_events_without_id_always_store(repo):
    since = datetime.now(UTC) - timedelta(days=1)
    batch = [
        {**_ev("pageview", "/a"), "id": "evt-aaaaaaaa0001"},
        {**_ev("pageview", "/b"), "id": "evt-aaaaaaaa0002"},
        _ev("pageview", "/c"),
    ]
    repo.record_events("u1", batch)
    repo.record_events("u1", batch)
    paths = sorted(r["path"] for r in repo.user_timeline("u1", since))
    assert paths == ["/a", "/b", "/c", "/c"]


def test_user_timeline_is_one_persons_rows_newest_first(repo):
    since = datetime.now(UTC) - timedelta(days=1)
    repo.record_events("u1", [_ev("pageview", "/a"), _ev("pageview", "/b"), _ev("pageview", "/c")])
    repo.record_events("u2", [_ev("pageview", "/other")])
    rows = repo.user_timeline("u1", since)
    assert [r["path"] for r in rows] == ["/c", "/b", "/a"]
    assert repo.user_timeline("nobody", since) == []


def test_prune_older_than_removes_old_web_events(repo):
    import sqlalchemy as sa

    repo.record_events("u1", [_ev("pageview", "/old"), _ev("pageview", "/new")])
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE web_events SET recorded_at = :ts WHERE path = '/old'"),
            {"ts": datetime.now(UTC) - timedelta(days=100)},
        )
    assert repo.prune_older_than(90) == 1
    rows = repo.user_timeline("u1", datetime.now(UTC) - timedelta(days=365))
    assert [r["path"] for r in rows] == ["/new"]


def test_delete_events_for_user_erases_only_that_person(repo):
    event = {"kind": "pageview", "path": "/chat", "visit": "visit-erase-0001"}
    repo.record_events("u-erased", [event, {**event, "route": "/library/{slug}", "path": "/library/finance"}])
    repo.record_events("u-kept", [event])
    assert repo.delete_events_for_user("u-erased") == 2
    since = datetime.now(UTC) - timedelta(days=1)
    assert repo.user_timeline("u-erased", since) == []
    assert len(repo.user_timeline("u-kept", since)) == 1
