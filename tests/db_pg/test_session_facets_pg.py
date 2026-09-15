"""Contract test for the PG-only session_facets repository.

PG-first ratchet (A3): brand-new app-state table, no DuckDB half to
parametrize against. Follows ``tests/db_pg/test_memory_detection_runs_pg.py``
— the table is created from ``Base.metadata`` for the single model under
test rather than by running the whole Alembic ladder;
``tests/db_pg/test_alembic_roundtrip.py`` already owns "the migration and
the model agree".
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest


def _make_repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg
    from src.models.session_facets import SessionFacet

    db_pg.dispose()
    engine = db_pg.get_engine()
    SessionFacet.__table__.create(engine, checkfirst=True)

    from src.repositories.session_facets_pg import SessionFacetsPgRepository

    return SessionFacetsPgRepository(engine)


def _row(thread_id: str, **overrides):
    base = {
        "source": "chat",
        "thread_id": thread_id,
        "conversation_start": datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        "conversation_end": datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        "extracted_at": datetime(2026, 9, 2, 0, 0, tzinfo=UTC),
        "model": "test-model",
        "prompt_version": 1,
        "conversation_language": "en",
        "contains_code": False,
        "tools_used": ["query"],
        "tool_count_by_name": {"query": 1},
        "tool_error_count": 0,
        "last_message_role": "assistant",
        "assistant_responded_after_last_tool": True,
        "final_assistant_message_complete": True,
        "is_very_short_conversation": False,
        "is_very_long_conversation": False,
        "abandonment_risk_score": 0.0,
        "task_summary": "summary",
        "task_label": "label",
        "task_category": "data-analysis",
        "outcome_type": "query-result",
        "improvement_suggestion": "",
        "conversation_completed": True,
        "user_acknowledgment": False,
        "follow_up_question": False,
        "task_completed": True,
        "estimated_satisfaction": 4,
        "user_sentiment": "neutral",
        "task_success_confidence": 0.8,
        "explicit_feedback": "",
        "task_succeeded": True,
        "failure_type": "",
        "failure_detail": "",
        "failure_category": None,
        "is_technical_failure": False,
        "success_signal_source": "llm_verdict",
        "turn_count": 3,
        "message_count": 6,
        "tool_call_count": 1,
        "total_tokens": 1000,
        "total_cost": 0.01,
    }
    base.update(overrides)
    return base


def test_upsert_then_read_cache_keys(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("t1"))
    keys = repo.get_cache_keys("chat")
    assert "t1" in keys
    # (conversation_end, prompt_version) — the version half is what makes a
    # deliberate prompt-version bump reprocess instead of silently matching.
    assert keys["t1"] == (datetime(2026, 9, 1, 10, 5, tzinfo=UTC), 1)


def test_cache_key_carries_the_prompt_version_so_a_bump_reprocesses(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("t1", prompt_version=1))
    assert repo.get_cache_keys("chat")["t1"][1] == 1
    repo.upsert(_row("t1", prompt_version=2))
    assert repo.get_cache_keys("chat")["t1"][1] == 2


def test_upsert_is_idempotent_on_source_and_thread(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("t1", task_label="first"))
    repo.upsert(_row("t1", task_label="second"))
    assert repo.count_rows("chat") == 1
    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "second"


def test_same_thread_id_in_two_corpora_does_not_collide(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("shared", source="chat"))
    repo.upsert(_row("shared", source="analyst"))
    assert repo.count_rows(None) == 2


def test_summary_counts_by_category_and_success(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("t1", task_category="data-analysis", task_succeeded=True))
    repo.upsert(_row("t2", task_category="data-analysis", task_succeeded=False,
                     failure_category="technical", is_technical_failure=True,
                     failure_type="tool_error"))
    repo.upsert(_row("t3", task_category="sql-authoring", task_succeeded=True))
    out = repo.summary(since=None, source=None)
    assert out["total"] == 3
    assert out["succeeded"] == 2
    by_cat = {c["task_category"]: c for c in out["by_category"]}
    assert by_cat["data-analysis"]["total"] == 2
    assert by_cat["data-analysis"]["succeeded"] == 1
    by_failure = {f["failure_type"]: f["total"] for f in out["by_failure_type"]}
    assert by_failure["tool_error"] == 1


def test_summary_respects_the_since_window(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    old = datetime.now(UTC) - timedelta(days=90)
    repo.upsert(_row("old", conversation_start=old, conversation_end=old))
    repo.upsert(_row("new"))
    out = repo.summary(since=datetime(2026, 8, 1, tzinfo=UTC), source=None)
    assert out["total"] == 1


_SINCE = datetime(2026, 8, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("offset", "included"),
    [
        (timedelta(0), True),  # exactly on the boundary — the window is inclusive
        (timedelta(microseconds=-1), False),
        (timedelta(microseconds=1), True),
    ],
    ids=["on-boundary", "just-before", "just-after"],
)
def test_the_since_window_boundary_is_inclusive(pg_engine, monkeypatch, offset, included):
    """`summary` filters `conversation_start >= since`. A conversation that
    starts at exactly `since` is IN the window — the admin page's "last 30
    days" selector passes a rounded boundary, so an off-by-one here silently
    drops whatever sits on it."""
    repo = _make_repo(pg_engine, monkeypatch)
    start = _SINCE + offset
    repo.upsert(_row("edge", conversation_start=start, conversation_end=start))
    out = repo.summary(since=_SINCE, source=None)
    assert out["total"] == (1 if included else 0)


def test_list_facets_filters_by_success(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("t1", task_succeeded=True))
    repo.upsert(_row("t2", task_succeeded=False))
    failed = repo.list_facets(source=None, category=None, succeeded=False, limit=10, offset=0)
    assert [r["thread_id"] for r in failed] == ["t2"]


def test_json_columns_round_trip_as_structures(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("t1", tools_used=["a", "b"], tool_count_by_name={"a": 2, "b": 1}))
    row = repo.list_facets(source=None, category=None, succeeded=None, limit=1, offset=0)[0]
    assert row["tools_used"] == ["a", "b"]
    assert row["tool_count_by_name"] == {"a": 2, "b": 1}


def test_daily_trend_buckets_by_day(pg_engine, monkeypatch):
    """The trend the page's sparklines draw, bucketed in SQL."""
    repo = _make_repo(pg_engine, monkeypatch)
    d1 = datetime(2026, 9, 10, 9, 0, tzinfo=UTC)
    d2 = datetime(2026, 9, 11, 9, 0, tzinfo=UTC)
    repo.upsert(_row("a", conversation_start=d1, task_succeeded=True))
    repo.upsert(_row("b", conversation_start=d1, task_succeeded=False))
    repo.upsert(_row("c", conversation_start=d2, task_succeeded=True))

    trend = repo.daily_trend(since=datetime(2026, 9, 1, tzinfo=UTC), source=None)
    assert trend == [
        {"day": "2026-09-10", "total": 2, "succeeded": 1},
        {"day": "2026-09-11", "total": 1, "succeeded": 1},
    ]


def test_daily_trend_respects_the_corpus_filter(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    d = datetime(2026, 9, 10, 9, 0, tzinfo=UTC)
    repo.upsert(_row("a", source="chat", conversation_start=d))
    repo.upsert(_row("b", source="analyst", conversation_start=d))

    chat = repo.daily_trend(since=datetime(2026, 9, 1, tzinfo=UTC), source="chat")
    assert chat == [{"day": "2026-09-10", "total": 1, "succeeded": 1}]


def test_daily_trend_omits_rows_with_no_start(pg_engine, monkeypatch):
    """A conversation with no parseable timestamp cannot sit on a day."""
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("nostart", conversation_start=None))
    assert repo.daily_trend(since=datetime(2026, 9, 1, tzinfo=UTC), source=None) == []


def test_get_cache_key_reads_one_conversation(pg_engine, monkeypatch):
    """The per-session lookup the analyst driver uses."""
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("t1"))
    assert repo.get_cache_key("chat", "t1") == (datetime(2026, 9, 1, 10, 5, tzinfo=UTC), 1)
    assert repo.get_cache_key("chat", "missing") is None
    # Scoped by corpus: the same id in another corpus is a different row.
    assert repo.get_cache_key("analyst", "t1") is None


def test_summary_counts_the_technical_split_from_the_stored_column(pg_engine, monkeypatch):
    """The dashboard must not re-derive "technical" from its own copy of the
    failure-type vocabulary — reconciliation already decided it per row."""
    repo = _make_repo(pg_engine, monkeypatch)
    repo.upsert(_row("ok1", task_succeeded=True))
    repo.upsert(_row("t1", task_succeeded=False, is_technical_failure=True,
                     failure_category="technical", failure_type="tool_error"))
    repo.upsert(_row("b1", task_succeeded=False, is_technical_failure=False,
                     failure_category="behavioral", failure_type="capability_gap"))

    out = repo.summary(since=None, source=None)
    assert out["technical_failures"] == 1
    assert out["behavioral_failures"] == 1
    # A success is neither, however it was classified.
    assert out["technical_failures"] + out["behavioral_failures"] == out["total"] - out["succeeded"]


def test_a_slower_older_extraction_cannot_overwrite_a_newer_one(pg_engine, monkeypatch):
    """Two jobs can be in flight over one corpus — the queue dedupes a PENDING
    key, not a running one — and each reads and extracts independently, so
    completion order is not read order.

    Job A reads a thread ending 10:00; a turn lands; job B reads and stores the
    10:05 version; A finishes last. Without the guard A's stale facets are
    stored PERMANENTLY, because B already advanced the watermark past that
    conversation and nothing revisits it.
    """
    repo = _make_repo(pg_engine, monkeypatch)
    newer = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)
    older = datetime(2026, 9, 1, 10, 0, tzinfo=UTC)

    assert repo.upsert(_row("t1", conversation_end=newer, task_label="the 10:05 read")) is True
    assert repo.upsert(_row("t1", conversation_end=older, task_label="the 10:00 read")) is False

    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "the 10:05 read"


def test_a_prompt_version_bump_still_rewrites_at_the_same_conversation_end(pg_engine, monkeypatch):
    """The guard is `>=`, never `>`.

    A prompt-version bump re-extracts at the SAME conversation_end, and that
    rewrite is the entire point of the bump. A `>` guard would silently turn
    every backfill into a no-op while the cache key kept reporting the
    conversation as stale — an unbounded paid loop that writes nothing.
    """
    repo = _make_repo(pg_engine, monkeypatch)
    end = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)
    repo.upsert(_row("t1", conversation_end=end, prompt_version=1, task_label="v1"))

    assert repo.upsert(_row("t1", conversation_end=end, prompt_version=2, task_label="v2")) is True
    assert repo.get_cache_keys("chat")["t1"][1] == 2
    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "v2"


def test_null_conversation_end_policy(pg_engine, monkeypatch):
    """`conversation_end` is genuinely absent for a chat session whose last
    records carry no timestamp, so the comparison has to define both nulls.

    A stored NULL is overwritten by anything — any observation beats none. An
    incoming NULL never overwrites a stored timestamp: it cannot be shown to
    be newer, and treating it as newer would let the least informative
    extraction win.
    """
    repo = _make_repo(pg_engine, monkeypatch)
    end = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)

    repo.upsert(_row("stored_null", conversation_end=None, task_label="nothing known"))
    assert repo.upsert(_row("stored_null", conversation_end=end, task_label="a real timestamp")) is True

    repo.upsert(_row("stored_real", conversation_end=end, task_label="a real timestamp"))
    assert repo.upsert(_row("stored_real", conversation_end=None, task_label="nothing known")) is False

    rows = {
        r["thread_id"]: r
        for r in repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    }
    assert rows["stored_null"]["task_label"] == "a real timestamp"
    assert rows["stored_real"]["task_label"] == "a real timestamp"


def test_an_older_prompt_generation_cannot_replace_a_newer_one_at_the_same_end(pg_engine, monkeypatch):
    """A facet row has TWO freshness dimensions, and `conversation_end` alone
    does not order them.

    Across a prompt rollout two writers at the SAME `conversation_end` are
    running DIFFERENT prompts. Worker A (v1) and worker B (v2) both read the
    10:05 state; B stores v2 and advances the version-scoped
    `session_facets:v2` watermark; A lands last. Guarding on
    `conversation_end` alone accepts A's v1 write and it stays permanently,
    because nothing at v2 revisits that conversation.
    """
    repo = _make_repo(pg_engine, monkeypatch)
    end = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)

    assert repo.upsert(_row("t1", conversation_end=end, prompt_version=2, task_label="v2")) is True
    assert repo.upsert(_row("t1", conversation_end=end, prompt_version=1, task_label="v1")) is False

    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "v2"
    assert repo.get_cache_keys("chat")["t1"][1] == 2


def test_a_newer_conversation_state_wins_over_a_newer_prompt_version(pg_engine, monkeypatch):
    """The pair is compared LEXICOGRAPHICALLY: `conversation_end` first.

    A v1 extraction of the 10:10 state is more current than a v2 extraction of
    the 10:05 state — the conversation itself moved on, and the stored facets
    would otherwise describe a conversation that no longer exists.
    """
    repo = _make_repo(pg_engine, monkeypatch)
    older = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)
    newer = datetime(2026, 9, 1, 10, 10, tzinfo=UTC)

    repo.upsert(_row("t1", conversation_end=older, prompt_version=2, task_label="v2 of 10:05"))
    assert repo.upsert(_row("t1", conversation_end=newer, prompt_version=1, task_label="v1 of 10:10")) is True

    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "v1 of 10:10"
