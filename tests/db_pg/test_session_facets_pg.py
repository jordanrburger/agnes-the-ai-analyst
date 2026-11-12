from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.repositories.session_facets_pg import UNPLACED
from tests.db_pg._conversation_paths import place


def _make_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    engine = db_pg.get_engine()

    from src.repositories.session_facets_pg import SessionFacetsPgRepository

    return SessionFacetsPgRepository(engine)


def _place(repo, placements: dict[str, str | None]) -> dict:
    return place(repo._engine, {("chat", thread_id): name for thread_id, name in placements.items()})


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


def test_upsert_then_read_cache_keys(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1"))
    repo.upsert(_row("t2"))
    keys = repo.get_cache_keys("chat", ["t1", "missing"])
    assert set(keys) == {"t1"}
    # (conversation_end, prompt_version) — the version half is what makes a
    # deliberate prompt-version bump reprocess instead of silently matching.
    assert keys["t1"] == (datetime(2026, 9, 1, 10, 5, tzinfo=UTC), 1)


def test_cache_key_carries_the_prompt_version_so_a_bump_reprocesses(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", prompt_version=1))
    assert repo.get_cache_keys("chat", ["t1"])["t1"][1] == 1
    repo.upsert(_row("t1", prompt_version=2))
    assert repo.get_cache_keys("chat", ["t1"])["t1"][1] == 2


def test_upsert_is_idempotent_on_source_and_thread(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", task_label="first"))
    repo.upsert(_row("t1", task_label="second"))
    assert repo.count_rows("chat") == 1
    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "second"


def test_same_thread_id_in_two_corpora_does_not_collide(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("shared", source="chat"))
    repo.upsert(_row("shared", source="analyst"))
    assert repo.count_rows(None) == 2


def test_summary_counts_by_category_and_success(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", task_succeeded=True))
    repo.upsert(
        _row(
            "t2",
            task_succeeded=False,
            failure_category="technical",
            is_technical_failure=True,
            failure_type="tool_error",
        )
    )
    repo.upsert(_row("t3", task_succeeded=True))
    repo.upsert(_row("t4", task_succeeded=True))
    _place(repo, {"t1": "Data analysis", "t2": "Data analysis", "t3": "SQL authoring", "t4": None})
    out = repo.summary(since=None, source=None)
    assert out["total"] == 4
    assert out["succeeded"] == 3
    by_cat = {c["category_name"]: c for c in out["by_category"]}
    assert by_cat["Data analysis"]["total"] == 2
    assert by_cat["Data analysis"]["succeeded"] == 1
    assert by_cat["Data analysis"]["theme_name"] == "Analytics"
    assert by_cat[None]["total"] == 1
    by_theme = {t["theme_name"]: t["total"] for t in out["by_theme"]}
    assert by_theme == {"Analytics": 3, None: 1}
    by_failure = {f["failure_type"]: f["total"] for f in out["by_failure_type"]}
    assert by_failure["tool_error"] == 1


def test_summary_respects_the_since_window(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    now = datetime.now(UTC)
    old, new = now - timedelta(days=90), now - timedelta(days=1)
    repo.upsert(_row("old", conversation_start=old, conversation_end=old))
    repo.upsert(_row("new", conversation_start=new, conversation_end=new))
    out = repo.summary(since=now - timedelta(days=30), source=None)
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
def test_the_since_window_boundary_is_inclusive(pg_engine_at_head, monkeypatch, offset, included):
    """`summary` filters `conversation_start >= since`. A conversation that
    starts at exactly `since` is IN the window — the admin page's "last 30
    days" selector passes a rounded boundary, so an off-by-one here silently
    drops whatever sits on it."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    start = _SINCE + offset
    repo.upsert(_row("edge", conversation_start=start, conversation_end=start))
    out = repo.summary(since=_SINCE, source=None)
    assert out["total"] == (1 if included else 0)


def test_list_facets_filters_by_success(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", task_succeeded=True))
    repo.upsert(_row("t2", task_succeeded=False))
    failed = repo.list_facets(source=None, category=None, succeeded=False, limit=10, offset=0)
    assert [r["thread_id"] for r in failed] == ["t2"]


def test_json_columns_round_trip_as_structures(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", tools_used=["a", "b"], tool_count_by_name={"a": 2, "b": 1}))
    row = repo.list_facets(source=None, category=None, succeeded=None, limit=1, offset=0)[0]
    assert row["tools_used"] == ["a", "b"]
    assert row["tool_count_by_name"] == {"a": 2, "b": 1}


def test_daily_trend_buckets_by_day(pg_engine_at_head, monkeypatch):
    """The trend the page's sparklines draw, bucketed in SQL."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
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


def test_daily_trend_respects_the_corpus_filter(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    d = datetime(2026, 9, 10, 9, 0, tzinfo=UTC)
    repo.upsert(_row("a", source="chat", conversation_start=d))
    repo.upsert(_row("b", source="analyst", conversation_start=d))

    chat = repo.daily_trend(since=datetime(2026, 9, 1, tzinfo=UTC), source="chat")
    assert chat == [{"day": "2026-09-10", "total": 1, "succeeded": 1}]


def test_daily_trend_omits_rows_with_no_start(pg_engine_at_head, monkeypatch):
    """A conversation with no parseable timestamp cannot sit on a day."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("nostart", conversation_start=None))
    assert repo.daily_trend(since=datetime(2026, 9, 1, tzinfo=UTC), source=None) == []


def test_get_cache_key_reads_one_conversation(pg_engine_at_head, monkeypatch):
    """The per-session lookup the analyst driver uses."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1"))
    assert repo.get_cache_key("chat", "t1") == (datetime(2026, 9, 1, 10, 5, tzinfo=UTC), 1)
    assert repo.get_cache_key("chat", "missing") is None
    # Scoped by corpus: the same id in another corpus is a different row.
    assert repo.get_cache_key("analyst", "t1") is None


def test_summary_counts_the_technical_split_from_the_stored_column(pg_engine_at_head, monkeypatch):
    """The dashboard must not re-derive "technical" from its own copy of the
    failure-type vocabulary — reconciliation already decided it per row."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("ok1", task_succeeded=True))
    repo.upsert(
        _row(
            "t1",
            task_succeeded=False,
            is_technical_failure=True,
            failure_category="technical",
            failure_type="tool_error",
        )
    )
    repo.upsert(
        _row(
            "b1",
            task_succeeded=False,
            is_technical_failure=False,
            failure_category="behavioral",
            failure_type="capability_gap",
        )
    )

    out = repo.summary(since=None, source=None)
    assert out["technical_failures"] == 1
    assert out["behavioral_failures"] == 1
    # A success is neither, however it was classified.
    assert out["technical_failures"] + out["behavioral_failures"] == out["total"] - out["succeeded"]


def test_summary_headline_counts_leave_probes_out(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("ok", task_succeeded=True))
    repo.upsert(_row("failed", task_succeeded=False, failure_type="capability_gap"))
    repo.upsert(_row("probe_ok", task_succeeded=True, is_probe=True))
    repo.upsert(_row("probe_broke", task_succeeded=False, is_technical_failure=True, is_probe=True))

    out = repo.summary(since=None, source=None)
    assert (out["total"], out["probes"]) == (2, 2)
    assert out["succeeded"] == 1
    assert out["technical_failures"] == 0
    assert out["technical_failures"] + out["behavioral_failures"] == out["total"] - out["succeeded"]


def test_a_correct_refusal_leaves_the_rates_and_clears_when_feedback_decides(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("ok", task_succeeded=True))
    repo.upsert(_row("gap", task_succeeded=False, failure_type="capability_gap"))
    repo.upsert(_row("refused", task_succeeded=False, failure_type="capability_gap"))
    repo.upsert(_row("broke", task_succeeded=False, is_technical_failure=True))
    repo.upsert(_row("thumbed", task_succeeded=False, success_signal_source="explicit_feedback"))

    pending = {row["thread_id"]: row["extracted_at"] for row in repo.pending_correct_refusal_checks(10)}
    assert set(pending) == {"gap", "refused"}
    cutover = max(pending.values()) + timedelta(seconds=1)
    assert repo.pending_correct_refusal_checks(10, extracted_since=cutover) == []
    stale = pending["refused"] - timedelta(hours=1)
    assert not repo.mark_correct_refusal("chat", "refused", True, extracted_at=stale)
    assert repo.mark_correct_refusal("chat", "refused", True, extracted_at=pending["refused"])
    assert repo.mark_correct_refusal("chat", "gap", False, extracted_at=pending["gap"])
    assert not repo.mark_correct_refusal("chat", "refused", False, extracted_at=pending["refused"])
    assert repo.pending_correct_refusal_checks(10) == []

    out = repo.summary(since=None, source=None)
    assert (out["total"], out["succeeded"], out["correct_refusals"]) == (4, 1, 1)

    def failed(refusal: bool) -> list[dict]:
        return repo.list_facets(
            source=None, category=None, succeeded=False, limit=10, offset=0, correct_refusal=refusal
        )

    assert [r["thread_id"] for r in failed(True)] == ["refused"]
    assert {r["thread_id"] for r in failed(False)} == {"gap", "broke", "thumbed"}

    stored = failed(True)[0]
    assert repo.update_reconciliation(
        source="chat",
        thread_id="refused",
        expected_conversation_end=stored["conversation_end"],
        expected_prompt_version=stored["prompt_version"],
        extracted_at=datetime(2026, 9, 3, tzinfo=UTC),
        task_succeeded=False,
        failure_type="capability_gap",
        failure_detail="",
        failure_category=None,
        is_technical_failure=False,
        success_signal_source="explicit_feedback",
        feedback_seen_at=datetime(2026, 9, 3, tzinfo=UTC),
    )
    assert repo.summary(since=None, source=None)["correct_refusals"] == 0


def test_a_slower_older_extraction_cannot_overwrite_a_newer_one(pg_engine_at_head, monkeypatch):
    """Two jobs can be in flight over one corpus — the queue dedupes a PENDING
    key, not a running one — and each reads and extracts independently, so
    completion order is not read order.

    Job A reads a thread ending 10:00; a turn lands; job B reads and stores the
    10:05 version; A finishes last. Without the guard A's stale facets are
    stored PERMANENTLY, because B already advanced the watermark past that
    conversation and nothing revisits it.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    newer = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)
    older = datetime(2026, 9, 1, 10, 0, tzinfo=UTC)

    assert repo.upsert(_row("t1", conversation_end=newer, task_label="the 10:05 read")) is True
    assert repo.upsert(_row("t1", conversation_end=older, task_label="the 10:00 read")) is False

    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "the 10:05 read"


def test_a_prompt_version_bump_still_rewrites_at_the_same_conversation_end(pg_engine_at_head, monkeypatch):
    """The guard is `>=`, never `>`.

    A prompt-version bump re-extracts at the SAME conversation_end, and that
    rewrite is the entire point of the bump. A `>` guard would silently turn
    every backfill into a no-op while the cache key kept reporting the
    conversation as stale — an unbounded paid loop that writes nothing.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    end = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)
    repo.upsert(_row("t1", conversation_end=end, prompt_version=1, task_label="v1"))

    assert repo.upsert(_row("t1", conversation_end=end, prompt_version=2, task_label="v2")) is True
    assert repo.get_cache_keys("chat", ["t1"])["t1"][1] == 2
    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "v2"


def test_null_conversation_end_policy(pg_engine_at_head, monkeypatch):
    """`conversation_end` is genuinely absent for a chat session whose last
    records carry no timestamp, so the comparison has to define both nulls.

    A stored NULL is overwritten by anything — any observation beats none. An
    incoming NULL never overwrites a stored timestamp: it cannot be shown to
    be newer, and treating it as newer would let the least informative
    extraction win.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    end = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)

    repo.upsert(_row("stored_null", conversation_end=None, task_label="nothing known"))
    assert repo.upsert(_row("stored_null", conversation_end=end, task_label="a real timestamp")) is True

    repo.upsert(_row("stored_real", conversation_end=end, task_label="a real timestamp"))
    assert repo.upsert(_row("stored_real", conversation_end=None, task_label="nothing known")) is False

    rows = {
        r["thread_id"]: r for r in repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    }
    assert rows["stored_null"]["task_label"] == "a real timestamp"
    assert rows["stored_real"]["task_label"] == "a real timestamp"


def test_an_older_prompt_generation_cannot_replace_a_newer_one_at_the_same_end(pg_engine_at_head, monkeypatch):
    """A facet row has TWO freshness dimensions, and `conversation_end` alone
    does not order them.

    Across a prompt rollout two writers at the SAME `conversation_end` are
    running DIFFERENT prompts. Worker A (v1) and worker B (v2) both read the
    10:05 state; B stores v2 and advances the version-scoped
    `session_facets:v2` watermark; A lands last. Guarding on
    `conversation_end` alone accepts A's v1 write and it stays permanently,
    because nothing at v2 revisits that conversation.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    end = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)

    assert repo.upsert(_row("t1", conversation_end=end, prompt_version=2, task_label="v2")) is True
    assert repo.upsert(_row("t1", conversation_end=end, prompt_version=1, task_label="v1")) is False

    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "v2"
    assert repo.get_cache_keys("chat", ["t1"])["t1"][1] == 2


def test_a_newer_conversation_state_wins_over_a_newer_prompt_version(pg_engine_at_head, monkeypatch):
    """The pair is compared LEXICOGRAPHICALLY: `conversation_end` first.

    A v1 extraction of the 10:10 state is more current than a v2 extraction of
    the 10:05 state — the conversation itself moved on, and the stored facets
    would otherwise describe a conversation that no longer exists.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    older = datetime(2026, 9, 1, 10, 5, tzinfo=UTC)
    newer = datetime(2026, 9, 1, 10, 10, tzinfo=UTC)

    repo.upsert(_row("t1", conversation_end=older, prompt_version=2, task_label="v2 of 10:05"))
    assert repo.upsert(_row("t1", conversation_end=newer, prompt_version=1, task_label="v1 of 10:10")) is True

    rows = repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    assert rows[0]["task_label"] == "v1 of 10:10"


# -- Stage-1 audit ------------------------------------------------------


def test_audit_counts_low_confidence_verdicts(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("sure", task_success_confidence=0.95))
    repo.upsert(_row("unsure", task_success_confidence=0.2))
    repo.upsert(_row("borderline", task_success_confidence=0.59))

    a = repo.audit(since=None, source=None)
    assert a["total"] == 3
    assert a["low_confidence"] == 2
    # The threshold travels with the number so the page can state which one
    # it used rather than implying a universal truth.
    assert a["low_confidence_below"] == repo.LOW_CONFIDENCE_BELOW


def test_audit_flags_a_row_that_contradicts_itself(pg_engine_at_head, monkeypatch):
    """A verdict disagreeing with the sentiment the SAME extraction produced."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("ok", task_succeeded=True, user_sentiment="positive"))
    repo.upsert(_row("succeeded_but_angry", task_succeeded=True, user_sentiment="frustrated"))
    repo.upsert(_row("succeeded_but_unhappy", task_succeeded=True, user_sentiment="neutral", estimated_satisfaction=1))
    repo.upsert(_row("failed_but_delighted", task_succeeded=False, user_sentiment="positive"))
    repo.upsert(_row("one_turn_angry", task_succeeded=True, user_sentiment="frustrated", turn_count=1))

    assert repo.audit(since=None, source=None)["contradictions"] == 2
    by_sentiment = {r["user_sentiment"]: r["total"] for r in repo.summary(since=None, source=None)["by_sentiment"]}
    assert by_sentiment == {"positive": 2, "frustrated": 1, "neutral": 1}
    assert repo.count_facets(source=None, category=None, succeeded=None, sentiment="frustrated") == 1


def test_audit_does_not_count_rule_1_working_as_a_contradiction(pg_engine_at_head, monkeypatch):
    """Reconciliation Rule 1 is SUPPOSED to override the model.

    A thumbs-down on a conversation the model read as positive is the
    feature working — the highest-precedence signal beating a weaker one.
    Counting it as a defect would make the audit worse the better
    reconciliation gets, and would put the design's headline behaviour at the
    top of a list labelled "problems".
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(
        _row(
            "thumbed_down",
            task_succeeded=False,
            user_sentiment="positive",
            success_signal_source="explicit_feedback",
        )
    )
    assert repo.audit(since=None, source=None)["contradictions"] == 0


def test_an_external_outcome_overriding_the_model_is_not_a_contradiction(pg_engine_at_head, monkeypatch):
    """Same reasoning one rung down (autonomous-coding-agents §G): a PR that
    was reverted after a conversation that read as a happy success is the
    external-outcome rung working, not the row disagreeing with itself."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(
        _row(
            "reverted",
            task_succeeded=False,
            user_sentiment="positive",
            success_signal_source="external_outcome",
        )
    )
    assert repo.audit(since=None, source=None)["contradictions"] == 0


def test_audit_counts_unplaced_conversations_and_missing_labels(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("placed", task_label="Fix a join"))
    repo.upsert(_row("misc", task_label="Something else"))
    repo.upsert(_row("unassigned", task_label="Not yet assigned"))
    repo.upsert(_row("nameless", task_label="   ", task_summary=""))
    repo.upsert(_row("probe", is_probe=True))

    assert repo.audit(since=None, source=None)["unplaced"] == 0

    _place(repo, {"placed": "SQL", "misc": None, "nameless": "Docs"})
    a = repo.audit(since=None, source=None)
    assert a["unplaced"] == 2
    assert a["unlabelled"] == 1


def test_audit_counts_verdicts_resting_only_on_the_model(pg_engine_at_head, monkeypatch):
    """Not a defect — the difference between a measured success rate and a
    guessed one, which is what makes the headline number readable."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("guessed", success_signal_source="llm_verdict"))
    repo.upsert(_row("measured", success_signal_source="explicit_feedback"))
    repo.upsert(_row("recorded", success_signal_source="recorded_error"))

    assert repo.audit(since=None, source=None)["verdict_only"] == 1


def test_flagged_filter_returns_exactly_what_the_audit_counted(pg_engine_at_head, monkeypatch):
    """Clicking a number must land on that many rows.

    The filter and the audit share one definition precisely so this holds; a
    page whose drill-through disagrees with its own headline is worse than
    one with no drill-through.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("clean", task_success_confidence=0.9))
    repo.upsert(_row("low_conf", task_success_confidence=0.1))
    repo.upsert(_row("contradiction", task_succeeded=True, user_sentiment="frustrated"))
    repo.upsert(_row("unplaced"))
    _place(repo, {"clean": "SQL", "low_conf": "SQL", "contradiction": "SQL", "unplaced": None})

    a = repo.audit(since=None, source=None)
    flagged_total = repo.count_facets(source=None, category=None, succeeded=None, flag="any")
    rows = repo.list_facets(source=None, category=None, succeeded=None, limit=50, offset=0, flag="any")
    # The audit reports the UNION directly, so the table and the number the
    # page prints beside it are the same quantity — not a sum of overlapping
    # counts that would over-report whenever one row trips two checks.
    assert a["flagged"] == flagged_total == len(rows) == 3
    assert "clean" not in {r["thread_id"] for r in rows}


def test_each_audit_check_opens_exactly_its_own_rows(pg_engine_at_head, monkeypatch):
    """Every card drills through to the rows behind THAT check.

    A single unioned table cannot answer "which conversations are
    unplaced" once a row is also low-confidence, so each check is
    selectable on its own — using the same condition the count came from.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("clean", task_success_confidence=0.9))
    repo.upsert(_row("low_conf", task_success_confidence=0.1))
    repo.upsert(_row("contra", task_succeeded=True, user_sentiment="frustrated", task_success_confidence=0.9))
    repo.upsert(_row("misc", task_success_confidence=0.9))
    repo.upsert(_row("nameless", task_label="  ", task_summary="", task_success_confidence=0.9))
    _place(repo, {"clean": "SQL", "low_conf": "SQL", "contra": "SQL", "misc": None, "nameless": "SQL"})

    a = repo.audit(since=None, source=None)
    for check, expected in (
        ("low_confidence", a["low_confidence"]),
        ("contradiction", a["contradictions"]),
        ("unplaced", a["unplaced"]),
        ("unlabelled", a["unlabelled"]),
    ):
        got = repo.count_facets(source=None, category=None, succeeded=None, flag=check)
        assert got == expected, f"{check}: card says {expected}, drill-through returns {got}"


def test_the_unplaced_row_opens_only_its_own_conversations(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    for thread_id in ("placed1", "placed2", "misc", "unassigned"):
        repo.upsert(_row(thread_id))
    repo.upsert(_row("probe", is_probe=True))
    _place(repo, {"placed1": "SQL", "placed2": "Docs", "misc": None})

    cats = {c["category_name"]: c["total"] for c in repo.summary(None, None)["by_category"]}
    n = repo.count_facets(source=None, category=UNPLACED, succeeded=None)
    rows = repo.list_facets(source=None, category=UNPLACED, succeeded=None, limit=50, offset=0)
    assert n == len(rows) == cats[None] == repo.audit(since=None, source=None)["unplaced"] == 2
    assert {r["thread_id"] for r in rows} == {"misc", "unassigned"}


def test_the_category_filter_matches_by_id_or_name(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    for i in range(5):
        repo.upsert(_row(f"sql{i}"))
    repo.upsert(_row("docs"))
    ids = _place(repo, {**{f"sql{i}": "SQL authoring" for i in range(5)}, "docs": "Docs"})["categories"]

    for value in (ids["SQL authoring"], "sql authoring"):
        n = repo.count_facets(source=None, category=value, succeeded=None)
        rows = repo.list_facets(source=None, category=value, succeeded=None, limit=50, offset=0)
        assert n == len(rows) == 5
        assert {r["category_name"] for r in rows} == {"SQL authoring"}


def test_tool_usage_sums_the_per_conversation_maps(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("a", tool_count_by_name={"query": 3, "schema": 1}))
    repo.upsert(_row("b", tool_count_by_name={"query": 2, "catalog": 4}))
    repo.upsert(_row("c", tool_count_by_name={}))

    usage = {r["tool"]: r["calls"] for r in repo.tool_usage(since=None, source=None)}
    assert usage == {"query": 5, "catalog": 4, "schema": 1}
    assert [r["tool"] for r in repo.tool_usage(since=None, source=None)][0] == "query"


def test_by_category_carries_cost_and_breakage(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("a", total_tokens=1000, tool_error_count=2))
    repo.upsert(_row("b", total_tokens=500, tool_error_count=1))
    _place(repo, {"a": "SQL", "b": "SQL"})

    cat = next(c for c in repo.summary(None, None)["by_category"] if c["category_name"] == "SQL")
    assert cat["tokens"] == 1500
    assert cat["tool_errors"] == 3


def test_by_category_reports_cost_separately_from_tokens(pg_engine_at_head, monkeypatch):
    """Token volume is not spend. Model prices differ, so a category can be
    the largest by tokens and not the most expensive — reporting one and
    labelling it the other would mislead exactly the operator trying to
    decide what to turn off.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("a", total_tokens=1000, total_cost=0.01))
    repo.upsert(_row("b", total_tokens=500, total_cost=0.25))
    _place(repo, {"a": "SQL", "b": "SQL"})

    cat = next(c for c in repo.summary(None, None)["by_category"] if c["category_name"] == "SQL")
    assert cat["tokens"] == 1500
    assert round(cat["cost"], 4) == 0.26


def test_every_row_says_why_it_was_flagged(pg_engine_at_head, monkeypatch):
    """The page must not re-derive the checks in JavaScript.

    It did, and it only knew two of the four: a row selected by `unlabelled`
    reached the flagged table with an empty Flags cell, so the audit showed a
    conversation without saying why it was there. The server evaluates the
    same conditions it counted with and names them per row.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("clean", task_success_confidence=0.9))
    repo.upsert(_row("nameless", task_success_confidence=0.9, task_summary="  ", task_label=""))
    repo.upsert(_row("misc", task_success_confidence=0.9))
    repo.upsert(_row("both", task_success_confidence=0.05))
    _place(repo, {"clean": "SQL", "nameless": "SQL", "misc": None})

    by_id = {
        r["thread_id"]: r["flags"]
        for r in repo.list_facets(source=None, category=None, succeeded=None, limit=50, offset=0)
    }
    assert by_id["clean"] == []
    assert by_id["nameless"] == ["unlabelled"]
    assert by_id["misc"] == ["unplaced"]
    assert sorted(by_id["both"]) == ["low_confidence", "unplaced"]


def test_flags_agree_with_the_filter_that_selected_the_row(pg_engine_at_head, monkeypatch):
    """Whatever check a row is fetched by must appear in its own flags —
    otherwise the table contradicts the card the operator just clicked."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("lc", task_success_confidence=0.1))
    repo.upsert(_row("un", task_success_confidence=0.9, task_label="", task_summary=""))
    repo.upsert(_row("uc", task_success_confidence=0.9))
    _place(repo, {"lc": "SQL", "un": "SQL", "uc": None})

    for check in ("low_confidence", "unlabelled", "unplaced"):
        rows = repo.list_facets(source=None, category=None, succeeded=None, limit=50, offset=0, flag=check)
        assert rows, f"{check} selected nothing"
        for r in rows:
            assert check in r["flags"], f"{r['thread_id']} fetched by {check} but does not report it"


def test_a_single_opposing_signal_is_a_contradiction_either_way(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("failed_but_positive", task_succeeded=False, user_sentiment="positive"))
    repo.upsert(_row("succeeded_but_negative", task_succeeded=True, user_sentiment="negative"))
    repo.upsert(_row("succeeded_but_angry", task_succeeded=True, user_sentiment="frustrated"))
    repo.upsert(_row("fine", task_succeeded=True, user_sentiment="positive"))
    repo.upsert(_row("fairly_failed", task_succeeded=False, user_sentiment="frustrated"))
    repo.upsert(_row("silent_success", task_succeeded=True, user_sentiment="no_reaction"))

    assert repo.audit(since=None, source=None)["contradictions"] == 3
    flagged = {
        r["thread_id"]
        for r in repo.list_facets(source=None, category=None, succeeded=None, limit=50, offset=0, flag="contradiction")
    }
    assert flagged == {"failed_but_positive", "succeeded_but_negative", "succeeded_but_angry"}


# ---------------------------------------------------------------------------
# The late-feedback sweep's two reads/writes.
# ---------------------------------------------------------------------------


def test_rows_for_threads_returns_only_the_asked_for_threads(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1"))
    repo.upsert(_row("t2"))
    repo.upsert(_row("t3"))

    rows = repo.rows_for_threads("chat", ["t1", "t3", "missing"])

    assert set(rows) == {"t1", "t3"}
    assert rows["t1"]["success_signal_source"] == "llm_verdict"


def test_rows_for_threads_is_scoped_to_the_corpus(pg_engine_at_head, monkeypatch):
    """``thread_id`` alone is not the key — an analyst session and a chat
    thread can carry the same id, and the sweep is chat-only."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("shared-id"))
    repo.upsert(_row("shared-id", source="analyst"))

    rows = repo.rows_for_threads("chat", ["shared-id"])

    assert list(rows) == ["shared-id"]
    assert rows["shared-id"]["source"] == "chat"


def test_rows_for_threads_short_circuits_on_an_empty_list(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    assert repo.rows_for_threads("chat", []) == {}


def test_update_reconciliation_rewrites_only_the_verdict_columns(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", task_summary="the original summary", task_category="sql-authoring"))

    written = repo.update_reconciliation(
        source="chat",
        thread_id="t1",
        expected_conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        expected_prompt_version=1,
        extracted_at=datetime(2026, 9, 3, 0, 0, tzinfo=UTC),
        task_succeeded=False,
        failure_type="quality_issue",
        failure_detail="User rated the answer negatively.",
        failure_category="behavioral",
        is_technical_failure=False,
        success_signal_source="explicit_feedback",
    )

    assert written is True
    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["task_succeeded"] is False
    assert row["failure_type"] == "quality_issue"
    assert row["success_signal_source"] == "explicit_feedback"
    assert row["extracted_at"] == datetime(2026, 9, 3, 0, 0, tzinfo=UTC)
    # The LLM-extracted facets are NOT the sweep's to rewrite: it never saw
    # the transcript. This is the whole reason it is a targeted UPDATE and
    # not a read-modify-upsert of the full row.
    assert row["task_summary"] == "the original summary"
    assert row["task_category"] == "sql-authoring"


def test_update_reconciliation_refuses_a_superseded_row(pg_engine_at_head, monkeypatch):
    """A fresh extraction landed between the sweep's read and its write.

    The sweep read a row at one ``(conversation_end, prompt_version)`` and
    decided a verdict from it; if the stored row has moved on, that verdict
    was computed against a row that no longer exists and must not be applied.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1"))
    # The conversation gained a turn and was re-extracted.
    repo.upsert(_row("t1", conversation_end=datetime(2026, 9, 1, 10, 9, tzinfo=UTC)))

    written = repo.update_reconciliation(
        source="chat",
        thread_id="t1",
        expected_conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        expected_prompt_version=1,
        extracted_at=datetime(2026, 9, 3, 0, 0, tzinfo=UTC),
        task_succeeded=False,
        failure_type="quality_issue",
        failure_detail="d",
        failure_category="behavioral",
        is_technical_failure=False,
        success_signal_source="explicit_feedback",
    )

    assert written is False
    assert repo.rows_for_threads("chat", ["t1"])["t1"]["task_succeeded"] is True


def test_update_reconciliation_matches_a_null_conversation_end(pg_engine_at_head, monkeypatch):
    """``conversation_end`` is genuinely NULL for a session with no timestamped
    messages. ``= NULL`` is never true, so the guard must compare with
    ``IS NOT DISTINCT FROM`` or such a row could never be swept at all."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", conversation_end=None))

    written = repo.update_reconciliation(
        source="chat",
        thread_id="t1",
        expected_conversation_end=None,
        expected_prompt_version=1,
        extracted_at=datetime(2026, 9, 3, 0, 0, tzinfo=UTC),
        task_succeeded=True,
        failure_type="",
        failure_detail="",
        failure_category=None,
        is_technical_failure=False,
        success_signal_source="explicit_feedback",
    )

    assert written is True
    assert repo.rows_for_threads("chat", ["t1"])["t1"]["success_signal_source"] == "explicit_feedback"


def test_update_reconciliation_on_a_missing_row_is_false_not_an_error(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    assert (
        repo.update_reconciliation(
            source="chat",
            thread_id="never-extracted",
            expected_conversation_end=None,
            expected_prompt_version=1,
            extracted_at=datetime(2026, 9, 3, 0, 0, tzinfo=UTC),
            task_succeeded=True,
            failure_type="",
            failure_detail="",
            failure_category=None,
            is_technical_failure=False,
            success_signal_source="explicit_feedback",
        )
        is False
    )


def test_upsert_does_not_downgrade_an_explicit_feedback_verdict(pg_engine_at_head, monkeypatch):
    """A concurrent extraction that never saw the feedback must not win.

    Extraction A reads a conversation at 10:00 with no feedback and starts its
    LLM call. A thumb lands at 10:01. The sweep reconciles the row to
    `explicit_feedback` and advances its cursor past 10:01. A then finishes
    and upserts at the SAME `(conversation_end, prompt_version)` — which the
    freshness guard accepts, because equal versions pass its `>=` test — and
    replaces every verdict column with its pre-feedback result. Nothing
    repairs the row afterwards: feedback moves neither freshness field, and
    the sweep's watermark is already past the update.

    Rule 1's precedence is what settles this, expressed at the storage layer:
    at one conversation state and one prompt generation, a verdict backed by a
    real user thumb outranks one inferred without it.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1"))
    assert repo.update_reconciliation(
        source="chat",
        thread_id="t1",
        expected_conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        expected_prompt_version=1,
        extracted_at=datetime(2026, 9, 2, 1, 0, tzinfo=UTC),
        task_succeeded=False,
        failure_type="quality_issue",
        failure_detail="User rated the answer negatively.",
        failure_category="behavioral",
        is_technical_failure=False,
        success_signal_source="explicit_feedback",
        feedback_seen_at=datetime(2026, 9, 2, 0, 59, tzinfo=UTC),
    )

    # The slow extraction lands last, carrying the pre-feedback verdict — and
    # having seen no feedback at all.
    written = repo.upsert(_row("t1", task_succeeded=True, success_signal_source="llm_verdict"))

    assert written is True, "its facets are still written"
    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["task_succeeded"] is False
    assert row["success_signal_source"] == "explicit_feedback"


def test_upsert_may_still_write_its_own_explicit_feedback_verdict(pg_engine_at_head, monkeypatch):
    """The guard is about DOWNGRADES, not about freezing the row.

    An extraction that DID see the feedback reconciles Rule 1 itself and
    stores `explicit_feedback` too — that write must still land, or a
    re-extraction of a thumbed conversation could never refresh its facets.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", task_succeeded=False, success_signal_source="explicit_feedback"))

    written = repo.upsert(
        _row(
            "t1",
            task_succeeded=False,
            success_signal_source="explicit_feedback",
            task_summary="a fresher extraction of the same state",
        )
    )

    assert written is True
    assert repo.rows_for_threads("chat", ["t1"])["t1"]["task_summary"] == "a fresher extraction of the same state"


def test_a_newer_prompt_generation_still_overrides_explicit_feedback(pg_engine_at_head, monkeypatch):
    """A PROMPT_VERSION bump must rewrite everything — that is its whole point.

    The downgrade guard is scoped to an equal freshness pair, so it must not
    block a newer generation from replacing the row.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", task_succeeded=False, success_signal_source="explicit_feedback"))

    written = repo.upsert(_row("t1", prompt_version=2, task_succeeded=True, success_signal_source="llm_verdict"))

    assert written is True
    assert repo.rows_for_threads("chat", ["t1"])["t1"]["success_signal_source"] == "llm_verdict"


def test_a_newer_extraction_keeps_the_user_verdict_but_updates_its_facets(pg_engine_at_head, monkeypatch):
    """The equal-pair guard is not enough on its own.

    An extraction can already be running on a LATER conversation state when
    the thumb arrives. It carries a pre-feedback record, but its newer
    `conversation_end` takes the freshness guard's first branch and is
    accepted unconditionally — restoring the model's verdict after the sweep
    wrote Rule 1, with the feedback cursor already past it.

    The newer transcript facets are genuinely fresher and must land. Only the
    six verdict columns are held back, and only when the incoming row is NOT
    itself feedback-derived: an extraction that saw the thumb reconciles Rule
    1 inline and writes `explicit_feedback` too, so it is unaffected.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(
        _row(
            "t1",
            task_succeeded=False,
            success_signal_source="explicit_feedback",
            feedback_seen_at=datetime(2026, 9, 2, 9, 0, tzinfo=UTC),
        )
    )

    written = repo.upsert(
        _row(
            "t1",
            conversation_end=datetime(2026, 9, 1, 10, 9, tzinfo=UTC),
            task_succeeded=True,
            failure_type="",
            failure_category=None,
            success_signal_source="llm_verdict",
            task_summary="the continued conversation",
        )
    )

    assert written is True, "the newer state must land"
    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["task_summary"] == "the continued conversation", "fresher facets applied"
    assert row["conversation_end"] == datetime(2026, 9, 1, 10, 9, tzinfo=UTC)
    # ...but the user's own verdict survives.
    assert row["task_succeeded"] is False
    assert row["success_signal_source"] == "explicit_feedback"


def test_a_newer_extraction_that_saw_the_feedback_writes_its_verdict(pg_engine_at_head, monkeypatch):
    """The hold-back must not freeze a legitimately feedback-derived update."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(
        _row(
            "t1",
            task_succeeded=False,
            failure_type="quality_issue",
            success_signal_source="explicit_feedback",
        )
    )

    repo.upsert(
        _row(
            "t1",
            conversation_end=datetime(2026, 9, 1, 10, 9, tzinfo=UTC),
            task_succeeded=True,
            failure_type="",
            success_signal_source="explicit_feedback",
        )
    )

    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["task_succeeded"] is True, "an up-thumb on the newer state must apply"
    assert row["failure_type"] == ""


def test_a_newer_generation_still_replaces_a_user_verdict_outright(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1", task_succeeded=False, success_signal_source="explicit_feedback"))

    repo.upsert(
        _row(
            "t1",
            conversation_end=datetime(2026, 9, 1, 10, 9, tzinfo=UTC),
            prompt_version=2,
            task_succeeded=True,
            success_signal_source="llm_verdict",
        )
    )

    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["success_signal_source"] == "llm_verdict"
    assert row["task_succeeded"] is True


def test_an_older_feedback_snapshot_cannot_replace_a_newer_verdict(pg_engine_at_head, monkeypatch):
    """Two `explicit_feedback` verdicts still need ordering between them.

    Extraction A snapshots a thumbs-DOWN, then blocks in its LLM call. The
    user flips to thumbs-UP. The sweep stores the success and advances its
    cursor. A finishes and writes — and its row also says
    `success_signal_source="explicit_feedback"`, so a guard comparing only
    that field accepts it and restores the withdrawn failure permanently.

    Ordering is what the row stores: `feedback_seen_at`, the newest feedback
    each writer actually observed. A verdict computed from older feedback
    never replaces one computed from newer.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    down_at = datetime(2026, 9, 2, 9, 0, tzinfo=UTC)
    up_at = datetime(2026, 9, 2, 9, 5, tzinfo=UTC)

    # A read the thumbs-down, but the sweep's thumbs-up lands first.
    repo.upsert(_row("t1", task_succeeded=False, success_signal_source="explicit_feedback", feedback_seen_at=down_at))
    assert repo.update_reconciliation(
        source="chat",
        thread_id="t1",
        expected_conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        expected_prompt_version=1,
        extracted_at=datetime(2026, 9, 2, 9, 6, tzinfo=UTC),
        task_succeeded=True,
        failure_type="",
        failure_detail="",
        failure_category=None,
        is_technical_failure=False,
        success_signal_source="explicit_feedback",
        feedback_seen_at=up_at,
    )

    # Now A finishes, carrying the stale thumbs-down.
    repo.upsert(
        _row(
            "t1",
            task_succeeded=False,
            failure_type="quality_issue",
            success_signal_source="explicit_feedback",
            feedback_seen_at=down_at,
            task_summary="A's own summary",
        )
    )

    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["task_succeeded"] is True, "the withdrawn thumbs-down must not come back"
    assert row["feedback_seen_at"] == up_at
    # A's non-verdict facets are still fresher than nothing and do land.
    assert row["task_summary"] == "A's own summary"


def test_an_extraction_that_saw_newer_feedback_wins(pg_engine_at_head, monkeypatch):
    """The ordering must work in both directions, not just freeze the row."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    old = datetime(2026, 9, 2, 9, 0, tzinfo=UTC)
    new = datetime(2026, 9, 2, 9, 5, tzinfo=UTC)

    repo.upsert(_row("t1", task_succeeded=False, success_signal_source="explicit_feedback", feedback_seen_at=old))
    repo.upsert(_row("t1", task_succeeded=True, success_signal_source="explicit_feedback", feedback_seen_at=new))

    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["task_succeeded"] is True
    assert row["feedback_seen_at"] == new


def test_update_reconciliation_refuses_an_older_feedback_snapshot(pg_engine_at_head, monkeypatch):
    """Two sweeps can race each other, not just a sweep and an extraction.

    Sweep A reads a thumbs-down and stalls. The user flips to thumbs-up, sweep
    B reads that and stores success. A then finishes: the conversation has not
    changed, so A's compare-and-set on `(conversation_end, prompt_version)`
    still matches and it restores the withdrawn failure. Ordering by the
    feedback version each sweep saw is what settles it — the same rule
    `upsert` uses, applied to this writer too.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1"))
    down_at = datetime(2026, 9, 2, 9, 0, tzinfo=UTC)
    up_at = datetime(2026, 9, 2, 9, 5, tzinfo=UTC)

    def _reconcile(succeeded: bool, seen_at):
        return repo.update_reconciliation(
            source="chat",
            thread_id="t1",
            expected_conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
            expected_prompt_version=1,
            extracted_at=datetime(2026, 9, 2, 9, 6, tzinfo=UTC),
            task_succeeded=succeeded,
            failure_type="" if succeeded else "quality_issue",
            failure_detail="",
            failure_category=None if succeeded else "behavioral",
            is_technical_failure=False,
            success_signal_source="explicit_feedback",
            feedback_seen_at=seen_at,
        )

    assert _reconcile(True, up_at) is True
    assert _reconcile(False, down_at) is False, "the stalled sweep must not restore the old thumb"

    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["task_succeeded"] is True
    assert row["feedback_seen_at"] == up_at


def test_update_reconciliation_accepts_a_newer_feedback_snapshot(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("t1"))
    common = dict(
        source="chat",
        thread_id="t1",
        expected_conversation_end=datetime(2026, 9, 1, 10, 5, tzinfo=UTC),
        expected_prompt_version=1,
        extracted_at=datetime(2026, 9, 2, 9, 6, tzinfo=UTC),
        failure_type="",
        failure_detail="",
        failure_category=None,
        is_technical_failure=False,
        success_signal_source="explicit_feedback",
    )
    assert repo.update_reconciliation(
        **common, task_succeeded=False, feedback_seen_at=datetime(2026, 9, 2, 9, 0, tzinfo=UTC)
    )
    assert repo.update_reconciliation(
        **common, task_succeeded=True, feedback_seen_at=datetime(2026, 9, 2, 9, 5, tzinfo=UTC)
    )
    assert repo.rows_for_threads("chat", ["t1"])["t1"]["task_succeeded"] is True


def test_a_prompt_upgrade_replaces_the_model_but_not_a_newer_verdict(pg_engine_at_head, monkeypatch):
    """Prompt version and feedback version are independent clocks.

    A v2 extraction reads the conversation before a thumbs-down and blocks in
    its LLM call. The sweep applies the thumb to the stored v1 row and moves
    on. The v2 extraction then lands: it is a newer GENERATION, which orders
    the model's facets — but it says nothing about whose feedback snapshot is
    newer, and its own is older. Letting the prompt bump disable the verdict
    guard restored the withdrawn success permanently.
    """
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    old_feedback = datetime(2026, 9, 2, 9, 0, tzinfo=UTC)
    new_feedback = datetime(2026, 9, 2, 9, 5, tzinfo=UTC)

    repo.upsert(
        _row(
            "t1",
            task_succeeded=False,
            failure_type="quality_issue",
            failure_category="behavioral",
            success_signal_source="explicit_feedback",
            feedback_seen_at=new_feedback,
        )
    )

    repo.upsert(
        _row(
            "t1",
            prompt_version=2,
            task_succeeded=True,
            failure_type="",
            failure_category=None,
            success_signal_source="llm_verdict",
            feedback_seen_at=old_feedback,
            task_summary="what v2 made of it",
        )
    )

    row = repo.rows_for_threads("chat", ["t1"])["t1"]
    assert row["prompt_version"] == 2, "the generation bump lands"
    assert row["task_summary"] == "what v2 made of it", "and rewrites the model's facets"
    # ...but not a verdict derived from newer feedback than it saw.
    assert row["task_succeeded"] is False
    assert row["success_signal_source"] == "explicit_feedback"
    assert row["feedback_seen_at"] == new_feedback


def test_a_prompt_upgrade_that_saw_the_same_feedback_rewrites_the_verdict(pg_engine_at_head, monkeypatch):
    """A bump must still be able to re-decide — that is the point of a bump."""
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    seen = datetime(2026, 9, 2, 9, 0, tzinfo=UTC)

    repo.upsert(_row("t1", task_succeeded=False, success_signal_source="explicit_feedback", feedback_seen_at=seen))
    repo.upsert(
        _row(
            "t1",
            prompt_version=2,
            task_succeeded=True,
            success_signal_source="explicit_feedback",
            feedback_seen_at=seen,
        )
    )

    assert repo.rows_for_threads("chat", ["t1"])["t1"]["task_succeeded"] is True


def _run(engine, session_id: str, kind: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_runs (id, agent_id, owner_user_id, trigger_kind, prompt, session_id, status, "
                "started_at) VALUES (:id, 'a1', 'u1', :kind, 'p', :session, 'succeeded', now())"
            ),
            {"id": f"{session_id}:{kind}", "kind": kind, "session": session_id},
        )


def test_started_by_comes_from_the_recorded_runs(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    for thread in ("scheduled", "replied", "token", "typed", "unrecorded"):
        repo.upsert(_row(thread))
    repo.upsert(_row("laptop", source="analyst"))
    _run(repo._engine, "scheduled", "schedule")
    _run(repo._engine, "replied", "schedule")
    _run(repo._engine, "replied", "chat")
    _run(repo._engine, "token", "api")
    _run(repo._engine, "typed", "chat")
    _run(repo._engine, "laptop", "schedule")

    rows = repo.list_facets(source=None, category=None, succeeded=None, limit=50, offset=0, with_started_by=True)
    assert {r["thread_id"]: r["started_by"] for r in rows} == {
        "scheduled": "automated",
        "replied": "person",
        "token": "api",
        "typed": "person",
        "unrecorded": "person",
        "laptop": "person",
    }
    assert repo.count_facets(source=None, category=None, succeeded=None, started_by="automated") == 1


def test_summary_separates_automated_conversations_from_the_rates(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(_row("scheduled", task_succeeded=False, failure_type="abrupt_termination"))
    repo.upsert(_row("typed", task_succeeded=True))
    _run(repo._engine, "scheduled", "schedule")
    _run(repo._engine, "typed", "chat")

    everyone = repo.summary(since=None, source=None)
    people = repo.summary(since=None, source=None, started_by="person")
    assert (everyone["total"], everyone["succeeded"]) == (2, 1)
    assert (people["total"], people["succeeded"]) == (1, 1)
    assert repo.daily_trend(since=datetime(2026, 1, 1, tzinfo=UTC), source=None, started_by="automated")[0]["total"] == 1
    audience = repo.audience(since=None, source=None, started_by="person")
    assert {r["started_by"]: r["total"] for r in audience["by_started_by"]} == {"person": 1, "automated": 1}


def test_the_person_filter_lists_no_scores_and_honours_private_marks(pg_engine_at_head, monkeypatch):
    repo = _make_repo(pg_engine_at_head, monkeypatch)
    with repo._engine.begin() as conn:
        for user in ("open", "hidden"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:i, :e, :n)"),
                {"i": user, "e": f"{user}@example.com", "n": user.title()},
            )
    repo.upsert(_row("visible", user_id="open"))
    repo.upsert(_row("marked", user_id="hidden"))
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface, private_since) "
                "VALUES ('marked', 'hidden@example.com', 'web', now())"
            )
        )

    assert repo.audience(since=None, source=None)["by_person"] == [{"user_id": "open", "name": "Open"}]
    assert repo.count_facets(source=None, category=None, succeeded=None, user_id="hidden") == 0
