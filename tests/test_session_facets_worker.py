from datetime import datetime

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


def test_tick_processes_a_page_and_advances_the_watermark(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: iter(_convs(3)))
    out = run_session_facets({})
    assert out["processed"] == 3
    assert set(facets.rows) == {"c0", "c1", "c2"}
    # Watermark points at the LAST conversation of the page, in page order.
    assert marks.value[1] == "c2"


def test_cached_conversations_are_skipped_not_re_extracted(monkeypatch):

    import app.worker.kinds_session_facets as mod

    facets, _marks = _enable(monkeypatch, mod)
    facets.cache = {"c0": datetime.fromisoformat("2026-09-01T10:00:00+00:00")}
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: iter(_convs(3)))
    out = run_session_facets({})
    assert out["processed"] == 2
    assert out["skipped_cached"] == 1
    assert "c0" not in facets.rows


def test_watermark_does_not_advance_when_the_budget_runs_out(monkeypatch):
    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: iter(_convs(3)))
    # Budget already spent before the first conversation is attempted.
    monkeypatch.setattr(mod, "TICK_BUDGET_SECONDS", -1)
    out = run_session_facets({})
    assert out["budget_exhausted"] is True
    assert out["processed"] == 0
    # Critical: advancing here would drop three never-attempted conversations.
    assert marks.value is None


def test_concurrency_is_bounded_by_the_configured_maximum(monkeypatch):
    import threading

    import app.worker.kinds_session_facets as mod

    _enable(monkeypatch, mod, max_concurrent=2)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: iter(_convs(6)))

    live = 0
    peak = 0
    lock = threading.Lock()
    real_extract = mod.extract_facets

    def _tracking(record, extractor, *, model):
        nonlocal live, peak
        with lock:
            live += 1
            peak = max(peak, live)
        try:
            return real_extract(record, extractor, model=model)
        finally:
            with lock:
                live -= 1

    monkeypatch.setattr(mod, "extract_facets", _tracking)
    run_session_facets({})
    assert peak <= 2


def test_an_empty_page_is_a_clean_no_op(monkeypatch):
    import app.worker.kinds_session_facets as mod

    _facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: iter([]))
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
