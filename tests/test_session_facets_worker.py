from datetime import datetime, timedelta

from app.worker.kinds_session_facets import record_from_conversation, run_session_facets

_CONV = {
    "thread_id": "c1",
    "source": "web",
    "conversation_start": "2026-09-01T10:00:00+00:00",
    "conversation_end": "2026-09-01T10:05:00+00:00",
    "turn_count": 3,
    "message_count": 6,
    "tool_call_count": 2,
    "total_prompt_tokens": 900,
    "total_completion_tokens": 100,
    "total_cost": 0.02,
    "primary_model": "test-model",
    "last_run_status": "ok",
    "has_error": False,
    "error_types": [],
    "messages_json": [
        {"role": "user", "content": "show me revenue"},
        {"role": "assistant", "content": "Here it is."},
    ],
    "tool_calls_json": [{"tool_name": "query"}, {"tool_name": "query"}],
    "feedback_json": [],
}


def test_record_from_conversation_maps_the_contract():
    rec = record_from_conversation(_CONV)
    assert rec.source == "chat"
    assert rec.thread_id == "c1"
    assert rec.turn_count == 3
    assert rec.tool_names == ("query", "query")
    assert rec.total_tokens == 1000
    assert rec.explicit_feedback_rating is None


def test_positive_feedback_is_carried_through():
    conv = dict(_CONV, feedback_json=[{"verdict": "up"}])
    assert record_from_conversation(conv).explicit_feedback_rating == 1


def test_negative_feedback_wins_when_mixed():
    # A conversation with any thumbs-down is not a clean win; the pessimistic
    # read is the safe one for a quality signal.
    conv = dict(_CONV, feedback_json=[{"verdict": "up"}, {"verdict": "down"}])
    assert record_from_conversation(conv).explicit_feedback_rating == -1


def test_negative_feedback_alone_maps_to_negative_one():
    conv = dict(_CONV, feedback_json=[{"verdict": "down"}])
    assert record_from_conversation(conv).explicit_feedback_rating == -1


def test_unrecognised_or_absent_verdict_yields_no_rating():
    # Neither entry carries a real "up"/"down" verdict -- must fall back to
    # None, never 0 (which would look like an explicit neutral rating and
    # could wrongly satisfy Rule 1's `is not None` gate).
    conv = dict(_CONV, feedback_json=[{"verdict": "shrug"}, {"comment": "no verdict key at all"}])
    assert record_from_conversation(conv).explicit_feedback_rating is None


def test_error_signals_are_carried_through():
    conv = dict(_CONV, last_run_status="error", error_types=["tool_error"])
    rec = record_from_conversation(conv)
    assert rec.has_error is True
    assert rec.error_types == ("tool_error",)


def test_job_no_ops_when_the_feature_is_disabled(monkeypatch):
    import app.worker.kinds_session_facets as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    out = run_session_facets({})
    assert out["status"] == "skipped"
    assert "disabled" in out["reason"]


def test_job_no_ops_when_chat_corpus_is_excluded(monkeypatch):
    import app.worker.kinds_session_facets as mod

    monkeypatch.setattr(
        mod,
        "get_session_analysis_config",
        lambda: {"model": "m", "corpora": ("analyst",), "max_conversations_per_run": 10, "max_concurrent": 2},
    )
    out = run_session_facets({})
    assert out["status"] == "skipped"


def test_job_swallows_requires_postgres_backend(monkeypatch):
    import app.worker.kinds_session_facets as mod
    from src.repository_errors import RequiresPostgresBackend

    monkeypatch.setattr(
        mod,
        "get_session_analysis_config",
        lambda: {"model": "m", "corpora": ("chat",), "max_conversations_per_run": 10, "max_concurrent": 2},
    )

    def _boom():
        raise RequiresPostgresBackend("session_facets")

    monkeypatch.setattr(mod, "session_facets_repo", _boom)
    out = run_session_facets({})
    assert out["status"] == "skipped"
    assert "postgres" in out["reason"].lower()


def _enable(monkeypatch, mod, **cfg_overrides):
    """Turn the feature on and stub out everything that needs a database."""
    cfg = {
        "model": "test-model",
        "corpora": ("chat",),
        "max_conversations_per_run": 10,
        "max_concurrent": 4,
    }
    cfg.update(cfg_overrides)
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: cfg)

    class FakeFacetsRepo:
        def __init__(self):
            self.rows = {}
            self.cache = {}

        def get_cache_keys(self, source):
            return dict(self.cache)

        def upsert(self, row):
            self.rows[row["thread_id"]] = row
            # Mirror the real repo's contract: True == written. Returning None
            # would read as "a newer row was kept" at every call site.
            return True

    class FakeWatermarks:
        def __init__(self):
            self.value = None

        def get(self, name):
            return self.value

        def set(self, name, watermark, cursor_id):
            self.value = (watermark, cursor_id)

    facets, marks = FakeFacetsRepo(), FakeWatermarks()
    monkeypatch.setattr(mod, "session_facets_repo", lambda: facets)
    monkeypatch.setattr(mod, "export_watermarks_repo", lambda: marks)

    class FakeExtractor:
        def extract_json(self, **kwargs):
            return {
                "task_summary": "s",
                "task_label": "l",
                "task_category": "data-analysis",
                "outcome_type": "query-result",
                "task_succeeded": True,
                "failure_type": "",
                "failure_detail": "",
                "improvement_suggestion": "",
                "conversation_completed": True,
                "user_acknowledgment": False,
                "follow_up_question": False,
                "task_completed": True,
                "estimated_satisfaction": 4,
                "user_sentiment": "neutral",
                "task_success_confidence": 0.8,
                "explicit_feedback": "",
            }

    import connectors.llm as llm_mod

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", lambda *_a, **_k: FakeExtractor())
    return facets, marks


def _convs(n):
    return [dict(_CONV, thread_id=f"c{i}", conversation_end=f"2026-09-01T10:{i:02d}:00+00:00") for i in range(n)]


def _page(n):
    """One page as ``_iter_chat_conversations`` really returns it: records
    paired with their ``(last_message_at, id)`` keyset positions.

    The key timestamps are deliberately an HOUR AFTER each record's own
    ``conversation_end`` — the two genuinely diverge in production (a forked
    session bumps ``chat_sessions.last_message_at`` without moving the last
    message's timestamp), and the watermark must follow the key, never the
    record body.
    """
    return [
        (conv, (datetime.fromisoformat(f"2026-09-01T11:{i:02d}:00+00:00"), conv["thread_id"]))
        for i, conv in enumerate(_convs(n))
    ]


def test_tick_processes_a_page_and_advances_the_watermark(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(3))
    out = run_session_facets({})
    assert out["processed"] == 3
    assert set(facets.rows) == {"c0", "c1", "c2"}
    # Watermark points at the LAST conversation of the page, in page order,
    # and carries the KEY's timestamp (11:02) — not the record body's
    # `conversation_end` (10:02).
    assert marks.value == (datetime.fromisoformat("2026-09-01T11:02:00+00:00"), "c2")


def test_cached_conversations_are_skipped_not_re_extracted(monkeypatch):

    import app.worker.kinds_session_facets as mod

    facets, _marks = _enable(monkeypatch, mod)
    facets.cache = {"c0": (datetime.fromisoformat("2026-09-01T10:00:00+00:00"), 1)}
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(3))
    out = run_session_facets({})
    assert out["processed"] == 2
    assert out["skipped_cached"] == 1
    assert "c0" not in facets.rows


def test_watermark_does_not_advance_when_the_budget_runs_out(monkeypatch):
    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(3))
    # Budget already spent before the first conversation is attempted.
    monkeypatch.setattr(mod, "TICK_BUDGET_SECONDS", -1)
    out = run_session_facets({})
    assert out["budget_exhausted"] is True
    assert out["processed"] == 0
    # Critical: advancing here would drop three never-attempted conversations.
    assert marks.value is None


def test_a_slow_call_is_cut_at_the_tick_budget(monkeypatch):
    """The remaining budget is too small to support even one round trip, so
    every call in the page is refused before it starts — same as running out
    of budget entirely, never a call left to run to the provider's own worst
    case. The page is held, not lost: a normal-budget tick right after still
    completes it."""
    import time as time_mod

    import app.worker.kinds_session_facets as mod
    import connectors.llm as llm_mod
    from connectors.llm.exceptions import LLMTimeoutError

    _facets, marks = _enable(monkeypatch, mod, max_concurrent=2)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(4))
    monkeypatch.setattr(mod, "TICK_BUDGET_SECONDS", 0.5)

    class SlowExtractor:
        """Honors whatever timeout_s it is given, capped at 2s — simulating
        a provider that actually cuts an in-flight call at our deadline,
        in case a future change ever lets one start under this budget."""

        def extract_json(self, **kwargs):
            time_mod.sleep(min(kwargs.get("timeout_s") or 2.0, 2.0))
            raise LLMTimeoutError("provider cut the call")

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", lambda *_a, **_k: SlowExtractor())

    start = time_mod.monotonic()
    out = run_session_facets({})
    elapsed = time_mod.monotonic() - start

    assert elapsed < 1.5, f"tick took {elapsed}s — a doomed call was allowed to run"
    assert out["budget_exhausted"] is True
    assert out["processed"] == 0
    assert marks.value is None, "a cut tick must not advance past unattempted conversations"

    # The next tick has a normal budget and a well-behaved extractor — the
    # SAME page (the watermark never moved) must now complete cleanly.
    monkeypatch.setattr(mod, "TICK_BUDGET_SECONDS", 240)

    class FastExtractor:
        def extract_json(self, **kwargs):
            return {
                "task_summary": "s",
                "task_label": "l",
                "task_category": "data-analysis",
                "outcome_type": "query-result",
                "task_succeeded": True,
                "failure_type": "",
                "failure_detail": "",
                "improvement_suggestion": "",
                "conversation_completed": True,
                "user_acknowledgment": False,
                "follow_up_question": False,
                "task_completed": True,
                "estimated_satisfaction": 4,
                "user_sentiment": "neutral",
                "task_success_confidence": 0.8,
                "explicit_feedback": "",
            }

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", lambda *_a, **_k: FastExtractor())
    out2 = run_session_facets({})
    assert out2["processed"] == 4
    assert marks.value is not None


def test_no_call_starts_below_the_floor(monkeypatch):
    """The floor must block BEFORE the extractor is ever touched — not merely
    produce the same aggregate outcome as if a call had run and failed."""
    import app.worker.kinds_session_facets as mod
    import connectors.llm as llm_mod

    _facets, marks = _enable(monkeypatch, mod, max_concurrent=2)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(3))
    # Below MIN_CALL_TIMEOUT_SECONDS from the very first attempt.
    monkeypatch.setattr(mod, "TICK_BUDGET_SECONDS", mod.MIN_CALL_TIMEOUT_SECONDS - 1.0)

    calls: list[dict] = []

    class CountingExtractor:
        def extract_json(self, **kwargs):
            calls.append(kwargs)
            return {}

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", lambda *_a, **_k: CountingExtractor())

    out = run_session_facets({})
    assert calls == [], "the extractor must never be invoked below the floor"
    assert out["processed"] == 0
    assert out["budget_exhausted"] is True
    assert marks.value is None


def test_a_call_near_the_deadline_gets_only_the_remainder(monkeypatch):
    """Each call gets the REMAINING tick budget, not the whole thing again:
    recorded timeout_s values must never exceed the budget and must not grow
    across successive calls on the same tick."""
    import time as time_mod

    import app.worker.kinds_session_facets as mod
    import connectors.llm as llm_mod

    budget = 10.0
    _facets, marks = _enable(monkeypatch, mod, max_concurrent=1)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(3))
    monkeypatch.setattr(mod, "TICK_BUDGET_SECONDS", budget)

    recorded: list[float | None] = []

    class RecordingExtractor:
        def extract_json(self, **kwargs):
            recorded.append(kwargs["timeout_s"])
            time_mod.sleep(0.05)
            return {
                "task_summary": "s",
                "task_label": "l",
                "task_category": "data-analysis",
                "outcome_type": "query-result",
                "task_succeeded": True,
                "failure_type": "",
                "failure_detail": "",
                "improvement_suggestion": "",
                "conversation_completed": True,
                "user_acknowledgment": False,
                "follow_up_question": False,
                "task_completed": True,
                "estimated_satisfaction": 4,
                "user_sentiment": "neutral",
                "task_success_confidence": 0.8,
                "explicit_feedback": "",
            }

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", lambda *_a, **_k: RecordingExtractor())

    out = run_session_facets({})

    assert out["processed"] == 3
    assert len(recorded) == 3
    assert all(t is not None and 0 < t <= budget for t in recorded)
    assert recorded == sorted(recorded, reverse=True), f"timeout_s grew across attempts: {recorded}"
    assert marks.value is not None


def test_a_page_whose_last_record_has_no_conversation_end_still_advances(monkeypatch):
    """The permanent-stall case. A session with no message rows left (e.g.
    after retention pruning) exports `conversation_end=None`; the old driver
    derived the watermark from the record body, found nothing to write, and
    re-read the identical page on every tick forever. The keyset position
    exists regardless of the body, so the walk moves on."""
    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)
    page = _page(2)
    page[-1][0]["conversation_end"] = None
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: page)
    run_session_facets({})
    assert marks.value == (datetime.fromisoformat("2026-09-01T11:01:00+00:00"), "c1")


def test_the_stored_cursor_is_handed_back_on_the_next_call(monkeypatch):
    """The watermark round-trip: what `set` persisted must come back as
    `iter_conversations`'s `cursor` (encoded) and `since` on the next tick,
    so the resume uses the same strict keyset `>` clause an in-run page turn
    uses instead of re-reading from a bare timestamp."""
    import app.worker.kinds_session_facets as mod
    from src.conversation_export import decode_cursor

    _facets, marks = _enable(monkeypatch, mod)
    seen: list[dict] = []

    def _fake(**kw):
        seen.append(kw)
        return _page(2) if len(seen) == 1 else []

    monkeypatch.setattr(mod, "_iter_chat_conversations", _fake)

    run_session_facets({})
    # First tick: no watermark yet -> walk from the epoch with no cursor.
    assert seen[0]["cursor"] is None
    assert seen[0]["since"] == mod._EPOCH

    run_session_facets({})
    expected = (datetime.fromisoformat("2026-09-01T11:01:00+00:00"), "c1")
    assert marks.value == expected
    assert seen[1]["since"] == expected[0]
    assert decode_cursor(seen[1]["cursor"]) == expected


def test_the_real_helper_takes_its_keys_from_iter_conversations(monkeypatch):
    """`_iter_chat_conversations` itself (not a stub of it) must return
    `iter_conversations`'s own `keys`, pass the caller's cursor through, and
    lag `until` by the shared SETTLE_WINDOW so a mid-turn conversation is
    left for a later tick rather than extracted (and charged) twice."""
    from datetime import UTC

    import app.worker.kinds_session_facets as mod
    import src.conversation_export as ce

    records = [{"thread_id": "a"}, {"thread_id": "b"}]
    keys = [
        (datetime(2026, 9, 1, 12, 0, tzinfo=UTC), "a"),
        (datetime(2026, 9, 1, 12, 5, tzinfo=UTC), "b"),
    ]
    captured: dict = {}

    def _fake_iter(bundle, **kwargs):
        captured.update(kwargs)
        return records, None, keys

    monkeypatch.setattr(ce, "iter_conversations", _fake_iter)
    monkeypatch.setattr(ce, "ConversationExportRepoBundle", lambda **kw: object())
    monkeypatch.setattr("app.worker.kinds_conversation_export._repo_bundle", dict)

    since = datetime(2026, 8, 1, tzinfo=UTC)
    out = mod._iter_chat_conversations(since=since, cursor="opaque-token", limit=7)

    assert out == list(zip(records, keys))
    assert captured["cursor"] == "opaque-token"
    assert captured["since"] == since
    assert captured["limit"] == 7
    # `until` lags now() by exactly SETTLE_WINDOW (allow a second of slack
    # for the clock read between the call and this assertion).
    lag = datetime.now(UTC) - captured["until"]
    assert ce.SETTLE_WINDOW <= lag < ce.SETTLE_WINDOW + timedelta(seconds=5)


def test_concurrency_is_bounded_by_the_configured_maximum(monkeypatch):
    import threading

    import app.worker.kinds_session_facets as mod

    _enable(monkeypatch, mod, max_concurrent=2)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(6))

    live = 0
    peak = 0
    lock = threading.Lock()
    real_extract = mod.extract_facets

    def _tracking(record, extractor, *, model, timeout_s=None):
        nonlocal live, peak
        with lock:
            live += 1
            peak = max(peak, live)
        try:
            return real_extract(record, extractor, model=model, timeout_s=timeout_s)
        finally:
            with lock:
                live -= 1

    monkeypatch.setattr(mod, "extract_facets", _tracking)
    run_session_facets({})
    assert peak <= 2


def test_an_empty_page_is_a_clean_no_op(monkeypatch):
    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    out = run_session_facets({})
    assert out["processed"] == 0
    assert marks.value is None


def test_tool_names_use_the_real_tool_name_key():
    # Real `tool_calls_json` entries key the tool name as `tool_name`, per
    # `src/conversation_export.py::_tool_calls_from_parts`. A record built
    # from the wrong key ("name") always falls back to "unknown" here.
    conv = dict(
        _CONV,
        tool_calls_json=[
            {"tool_name": "query_data", "is_error": False},
            {"tool_name": "get_tables", "is_error": True},
        ],
    )
    rec = record_from_conversation(conv)
    assert rec.tool_names == ("query_data", "get_tables")
    assert rec.tool_call_count == 2
    assert rec.tool_error_count == 1


def test_interrupted_conversation_without_an_error_type_still_reports_has_error():
    # A real chat conversation can be `last_run_status="incomplete"` with an
    # empty `error_types` list (the ledger row's `error_type` column can be
    # NULL for a status other than "error" -- see
    # `src/repositories/llm_calls_pg.py::statuses_for_sessions`), while the
    # conversation-export record still carries the platform's own
    # `has_error=True`. `ConversationRecord.has_error` is a computed
    # property with no lever but `error_types`/`last_run_status`, so the
    # driver must fold `conv["has_error"]` into one of those two fields for
    # reconcile.py's Rule 2 to see it. The synthesized token reuses
    # `app/api/broker.py`'s own vocabulary for this exact situation (a
    # stream that returned 200 but never reached a stop reason), not an
    # invented string.
    conv = dict(_CONV, last_run_status="incomplete", has_error=True, error_types=[])
    rec = record_from_conversation(conv)
    assert rec.has_error is True
    assert rec.last_run_status == "incomplete"
    assert rec.error_types == ("stream_incomplete",)


def test_has_error_false_from_source_does_not_synthesize_an_error_type():
    conv = dict(_CONV, last_run_status="ok", has_error=False, error_types=[])
    rec = record_from_conversation(conv)
    assert rec.has_error is False
    assert rec.error_types == ()


def test_recovered_session_is_not_forced_into_a_technical_failure():
    # `has_error` is `bool_or(status <> 'ok')` over the WHOLE session, while
    # `last_run_status` is only the most recent call's status. A session
    # that errored mid-way and then recovered has `has_error=True` but
    # `last_run_status="ok"` -- the old (too broad) guard synthesized
    # `error_types=("recorded:ok",)` for exactly this case, which forced
    # `ConversationRecord.has_error` true and, downstream, forced
    # `reconcile.py`'s Rule 2 to mark a successfully-completed conversation
    # a technical failure. It must not.
    conv = dict(_CONV, last_run_status="ok", has_error=True, error_types=[])
    rec = record_from_conversation(conv)
    assert rec.has_error is False
    assert rec.error_types == ()

    from src.session_analysis.deterministic import compute_deterministic
    from src.session_analysis.reconcile import LlmFacets, reconcile

    llm = LlmFacets(
        task_summary="s",
        task_label="l",
        task_category="data-analysis",
        outcome_type="query-result",
        task_succeeded=True,
        failure_type="",
        failure_detail="",
        improvement_suggestion="",
        conversation_completed=True,
        user_acknowledgment=False,
        follow_up_question=False,
        task_completed=True,
        estimated_satisfaction=4,
        user_sentiment="neutral",
        task_success_confidence=0.8,
        explicit_feedback="",
    )
    out = reconcile(rec, compute_deterministic(rec), llm)
    assert out.task_succeeded is True
    assert out.success_signal_source != "recorded_error"


def test_extractor_config_merges_pinned_model_onto_the_ai_block(monkeypatch):
    import app.worker.kinds_session_facets as mod

    monkeypatch.setattr(
        "app.instance_config.load_instance_config",
        lambda **_kwargs: {"ai": {"provider": "anthropic", "api_key": "test-key", "model": "default-model"}},
    )
    ai_config = mod._resolve_ai_config("pinned-model")
    assert ai_config == {"provider": "anthropic", "api_key": "test-key", "model": "pinned-model"}


def test_extractor_config_is_none_without_an_ai_block(monkeypatch):
    import app.worker.kinds_session_facets as mod

    # No `ai:` block in instance config -> `_resolve_ai_config` must return
    # None (never a bare `{"model": ...}` dict), so
    # `create_extractor_from_env_or_config` takes its env-var fallback path
    # instead of `create_extractor`'s config branch, which raises
    # unconditionally without a `provider`/`api_key`.
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda **_kwargs: {})
    assert mod._resolve_ai_config("pinned-model") is None


def test_pool_threads_inherit_the_worker_s_llm_context(monkeypatch):
    """`job_id` must survive into the ledger rows the pool threads produce.

    The worker runtime binds `job_id` before calling the handler; a
    ThreadPoolExecutor thread otherwise starts with a fresh context, so
    `extract_facets` would merge its workload labels onto an empty one and
    every row would lose its originating job.
    """
    import app.worker.kinds_session_facets as mod
    from src.observability.llm_context import current_llm_context, llm_context

    _enable(monkeypatch, mod, max_concurrent=3)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(3))

    seen: list[str | None] = []
    real_extract = mod.extract_facets

    def _capture(record, extractor, *, model, timeout_s=None):
        seen.append(current_llm_context().job_id)
        return real_extract(record, extractor, model=model, timeout_s=timeout_s)

    monkeypatch.setattr(mod, "extract_facets", _capture)

    with llm_context(job_id="j-123"):
        run_session_facets({})

    assert seen, "no extractions ran"
    assert set(seen) == {"j-123"}, f"job_id lost in pool threads: {seen}"


def _failing_extractor(exc):
    class Boom:
        _model = "test-model"

        def extract_json(self, **kwargs):
            raise exc

    return Boom()


def test_a_permanent_failure_does_not_pin_the_page_forever(monkeypatch):
    """A conversation that can never succeed must not stall the whole corpus.

    Holding the watermark for a transient failure is right. Holding it for a
    refusal or an unparseable response is not: that record fails identically
    on every tick, so the page it sits on is re-read forever and nothing
    behind it is ever fetched. One lost conversation beats all of them.
    """
    import app.worker.kinds_session_facets as mod
    from connectors.llm.exceptions import LLMRefusalError
    from src.session_analysis.extract import FacetExtractionError

    _facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(2))

    def _permanent(record, extractor, *, model, timeout_s=None):
        raise FacetExtractionError("nope") from LLMRefusalError("refused")

    monkeypatch.setattr(mod, "extract_facets", _permanent)
    out = run_session_facets({})

    assert out["failed"] == 2
    assert marks.value is not None, "a permanent failure pinned the watermark"


def test_a_transient_failure_still_holds_the_page(monkeypatch):
    """The other half: a rate limit deserves another tick."""
    import app.worker.kinds_session_facets as mod
    from connectors.llm.exceptions import LLMRateLimitError
    from src.session_analysis.extract import FacetExtractionError

    _facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(2))

    def _transient(record, extractor, *, model, timeout_s=None):
        raise FacetExtractionError("slow down") from LLMRateLimitError("429")

    monkeypatch.setattr(mod, "extract_facets", _transient)
    out = run_session_facets({})

    assert out["budget_exhausted"] is True
    assert marks.value is None, "a transient failure advanced past the conversation"


def test_a_recovered_conversation_does_not_inherit_historical_error_types():
    """`error_types` is session-wide; `last_run_status` is the newest call.

    A conversation that errored mid-way and then recovered arrives with
    status "ok" AND a populated error_types. Passing those through makes
    `has_error` true and hands a recovered conversation to Rule 2 as a
    technical failure, understating the success rate.
    """
    conv = dict(_CONV, last_run_status="ok", error_types=["rate_limited", "tool_error"])
    rec = record_from_conversation(conv)
    assert rec.error_types == ()
    assert rec.has_error is False


def test_an_unrecovered_conversation_keeps_its_error_types():
    conv = dict(_CONV, last_run_status="error", error_types=["tool_error"])
    rec = record_from_conversation(conv)
    assert rec.error_types == ("tool_error",)
    assert rec.has_error is True


def test_the_watermark_is_not_rewound_by_an_older_page(monkeypatch):
    """Two overlapping handlers must not let the slower one undo the faster."""
    from datetime import datetime

    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)
    # Someone else already advanced well past this page.
    newer = datetime.fromisoformat("2026-09-01T23:00:00+00:00")
    marks.value = (newer, "c999")
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(2))

    run_session_facets({})
    assert marks.value == (newer, "c999"), "an older page rewound the watermark"


def test_the_watermark_name_is_scoped_to_the_prompt_version():
    """A prompt bump must re-walk the chat corpus, not just future rows.

    The cache key includes prompt_version, but this driver only ever looks
    at conversations PAST its watermark — so a stale row behind that point
    is never re-fetched. Versioning the sink name makes a bump name a
    watermark that does not exist yet, restarting the walk.
    """
    import app.worker.kinds_session_facets as mod
    from src.session_analysis.record import PROMPT_VERSION

    assert mod.WATERMARK_NAME == f"session_facets:v{PROMPT_VERSION}"


def test_an_equal_timestamp_with_a_lower_id_does_not_rewind_the_watermark(monkeypatch):
    """The keyset is `(last_message_at, id)`, and the guard must compare BOTH.

    `list_completed_between` orders `last_message_at ASC, id ASC`, so two
    pages can end at the same timestamp with different ids. A guard that
    tested only the timestamp accepted `(10:00, "a")` over a stored
    `(10:00, "z")` — rewinding the cursor across every row between them, which
    later ticks then re-walk and re-charge for any that fail.

    `export_watermarks_repo.get` states the same rule from the other side: "a
    bare timestamp is not a safe resume point on its own".
    """
    from datetime import datetime

    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)

    same_ts = datetime.fromisoformat("2026-09-01T11:00:00+00:00")
    # Stored cursor is at the HIGH id for that timestamp.
    marks.value = (same_ts, "zzz")
    # This page ends at the SAME timestamp but a LOWER id.
    conv = _convs(1)[0]
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [(conv, (same_ts, "aaa"))])

    run_session_facets({})
    assert marks.value == (same_ts, "zzz"), "a lower id at an equal timestamp rewound the watermark"


def test_an_equal_timestamp_with_a_higher_id_still_advances(monkeypatch):
    """The mirror of the test above: the guard must not become so strict that
    it refuses genuine forward progress within one timestamp. A busy instance
    can legitimately close several conversations in the same second."""
    from datetime import datetime

    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)

    same_ts = datetime.fromisoformat("2026-09-01T11:00:00+00:00")
    marks.value = (same_ts, "aaa")
    conv = _convs(1)[0]
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [(conv, (same_ts, "zzz"))])

    run_session_facets({})
    assert marks.value == (same_ts, "zzz"), "forward progress within one timestamp was refused"
