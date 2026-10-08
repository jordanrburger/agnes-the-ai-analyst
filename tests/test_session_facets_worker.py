from datetime import UTC, datetime, timedelta

import pytest

from app.worker.kinds_session_facets import record_from_conversation, run_session_facets
from src.session_analysis.record import PROMPT_VERSION, SIGNALS_PROMPT_VERSION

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


def _enable(monkeypatch, mod, memory=False, **cfg_overrides):
    """Turn the feature on and stub out everything that needs a database."""
    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True} if memory else None)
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

        def rows_for_threads(self, source, thread_ids):
            return {t: self.rows[t] for t in thread_ids if t in self.rows}

        def update_reconciliation(
            self, *, source, thread_id, expected_conversation_end, expected_prompt_version, extracted_at, **verdict
        ):
            row = self.rows.get(thread_id)
            if row is None:
                return False
            # Mirror the real compare-and-set rather than writing blindly, so
            # a test can actually exercise the superseded-row path.
            if (row.get("conversation_end"), row.get("prompt_version")) != (
                expected_conversation_end,
                expected_prompt_version,
            ):
                return False
            row.update(verdict)
            row["extracted_at"] = extracted_at
            return True

    class FakeWatermarks:
        """Name-keyed, because the late-feedback sweep keeps a SECOND
        watermark alongside the main walk's. ``.value`` still means the main
        one, so the walk's own assertions read unchanged."""

        def __init__(self):
            self.values = {}

        @property
        def value(self):
            return self.values.get(mod.WATERMARK_NAME)

        @value.setter
        def value(self, v):
            self.values[mod.WATERMARK_NAME] = v

        @property
        def feedback_value(self):
            return self.values.get(mod.FEEDBACK_WATERMARK_NAME)

        def get(self, name):
            return self.values.get(name)

        def set(self, name, watermark, cursor_id):
            self.values[name] = (watermark, cursor_id)

    class FakeFeedbackRepo:
        def __init__(self):
            self.updated = []  # (session_id, latest_updated_at) pairs
            self.by_session = {}  # session_id -> [feedback rows]
            self.calls = []

        def session_ids_updated_between(self, since, until, *, limit=500, surfaces=None, after=None):
            self.calls.append({"since": since, "until": until, "limit": limit, "after": after})
            rows = [r for r in self.updated if since <= r[1] < until]
            if after is not None:
                rows = [r for r in rows if (r[1], r[0]) > (after[0], after[1])]
            rows.sort(key=lambda r: (r[1], r[0]))
            return rows[:limit]

        def list_for_sessions(self, session_ids):
            return {s: self.by_session[s] for s in session_ids if s in self.by_session}

    facets, marks, feedback = FakeFacetsRepo(), FakeWatermarks(), FakeFeedbackRepo()
    monkeypatch.setattr(mod, "session_facets_repo", lambda: facets)
    monkeypatch.setattr(mod, "export_watermarks_repo", lambda: marks)
    monkeypatch.setattr(mod, "chat_message_feedback_repo", lambda: feedback)
    marks.feedback = feedback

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


def test_memory_capture_runs_once_per_stored_row(monkeypatch):
    import app.worker.kinds_session_facets as mod

    _facets, _marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(2))
    calls = []
    monkeypatch.setattr(mod, "capture_memory_signals", lambda *a, **kw: calls.append(kw.get("deadline")))
    out = run_session_facets({})
    assert out["processed"] == 2
    assert len(calls) == 2


def test_memory_capture_is_skipped_when_upsert_keeps_the_newer_row(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, _marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))
    monkeypatch.setattr(facets, "upsert", lambda row: False)
    calls = []
    monkeypatch.setattr(mod, "capture_memory_signals", lambda *a, **kw: calls.append(1))
    out = run_session_facets({})
    assert out["processed"] == 1
    assert calls == []


def test_a_capture_failure_still_counts_the_conversation_processed(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))

    def _boom(*a, **kw):
        raise RuntimeError("capture blew up")

    monkeypatch.setattr(mod, "capture_memory_signals", _boom)
    out = run_session_facets({})
    assert out["processed"] == 1
    assert "c0" in facets.rows
    assert marks.value == (datetime.fromisoformat("2026-09-01T11:00:00+00:00"), "c0")


def test_an_incomplete_capture_holds_the_page(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))
    monkeypatch.setattr(mod, "capture_memory_signals", lambda *a, **kw: mod.CaptureStatus.PENDING)
    out = run_session_facets({})
    assert "c0" in facets.rows
    assert out["budget_exhausted"] is True
    assert marks.value is None


def test_a_cached_conversation_with_a_pending_capture_is_retried_without_re_extraction(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod, memory=True)
    end = datetime.fromisoformat("2026-09-01T10:00:00+00:00")
    facets.cache = {"c0": (end, SIGNALS_PROMPT_VERSION)}
    refs = [{"kind": "user_taught", "subject": "bench", "turn_ids": [0]}]
    monkeypatch.setattr(mod, "pending_captures", lambda source, ids: {"c0": (end, refs)} if "c0" in ids else {})
    retried = []
    monkeypatch.setattr(
        mod,
        "retry_capture",
        lambda record, stored, *a, **kw: retried.append((record.thread_id, stored)) or mod.CaptureStatus.STORED,
    )
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))
    out = run_session_facets({})
    assert retried == [("c0", refs)]
    assert out["signals_recaptured"] == 1
    assert out["processed"] == 0
    assert "c0" not in facets.rows
    assert marks.values[f"session_facets:v{SIGNALS_PROMPT_VERSION}"] == (datetime.fromisoformat("2026-09-01T11:00:00+00:00"), "c0")
    assert marks.value is None


def test_with_memory_on_a_base_version_row_is_re_extracted_with_signals(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod, memory=True)
    facets.cache = {"c0": (datetime.fromisoformat("2026-09-01T10:00:00+00:00"), PROMPT_VERSION)}
    flags = []

    def _tracking(record, extractor, *, model, timeout_s=None, knowledge_signals=False):
        flags.append(knowledge_signals)
        return _real_extract(record, extractor, model=model, timeout_s=timeout_s, knowledge_signals=knowledge_signals)

    _real_extract = mod.extract_facets
    monkeypatch.setattr(mod, "extract_facets", _tracking)
    monkeypatch.setattr(mod, "capture_memory_signals", lambda *a, **kw: None)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))
    out = run_session_facets({})
    assert flags == [True]
    assert out["processed"] == 1
    assert facets.rows["c0"]["prompt_version"] == SIGNALS_PROMPT_VERSION
    assert f"session_facets:v{SIGNALS_PROMPT_VERSION}" in marks.values


def test_with_memory_off_a_signals_version_row_is_not_re_extracted(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    facets.cache = {"c0": (datetime.fromisoformat("2026-09-01T10:00:00+00:00"), SIGNALS_PROMPT_VERSION)}
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))
    out = run_session_facets({})
    assert out["processed"] == 0
    assert out["skipped_cached"] == 1
    assert f"session_facets:v{SIGNALS_PROMPT_VERSION}" not in marks.values
    assert marks.value is not None


def test_a_pending_capture_for_an_older_state_is_not_retried(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, _marks = _enable(monkeypatch, mod)
    end = datetime.fromisoformat("2026-09-01T10:00:00+00:00")
    facets.cache = {"c0": (end, PROMPT_VERSION)}
    older = datetime.fromisoformat("2026-09-01T09:00:00+00:00")
    monkeypatch.setattr(mod, "pending_captures", lambda source, ids: {"c0": (older, [])})
    retried = []
    monkeypatch.setattr(mod, "retry_capture", lambda *a, **kw: retried.append(1))
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))
    out = run_session_facets({})
    assert retried == []
    assert out["signals_recaptured"] == 0


def test_cached_conversations_are_skipped_not_re_extracted(monkeypatch):

    import app.worker.kinds_session_facets as mod

    facets, _marks = _enable(monkeypatch, mod)
    facets.cache = {"c0": (datetime.fromisoformat("2026-09-01T10:00:00+00:00"), PROMPT_VERSION)}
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

    def _tracking(record, extractor, *, model, timeout_s=None, knowledge_signals=False):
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

    def _capture(record, extractor, *, model, timeout_s=None, knowledge_signals=False):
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

    def _permanent(record, extractor, *, model, timeout_s=None, knowledge_signals=False):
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

    def _transient(record, extractor, *, model, timeout_s=None, knowledge_signals=False):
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


# ---------------------------------------------------------------------------
# Late-feedback sweep (issue #2542).
#
# A thumb landing after a conversation was extracted moves neither
# `chat_sessions.last_message_at` nor `conversation_end`, so it satisfies
# neither revisit mechanism: the keyset walk has passed the conversation and
# the `(conversation_end, prompt_version)` cache key is unchanged. The sweep
# is the second, feedback-ordered cursor that catches it.
# ---------------------------------------------------------------------------


def _feedback_at(minute: int):
    return datetime.fromisoformat(f"2026-09-01T12:{minute:02d}:00+00:00")


def _stored(facets, thread_id, **overrides):
    """Seed one already-extracted facet row, as the main walk would leave it."""
    row = {
        "source": "chat",
        "thread_id": thread_id,
        "conversation_end": datetime.fromisoformat("2026-09-01T10:05:00+00:00"),
        "prompt_version": 1,
        "extracted_at": datetime.fromisoformat("2026-09-01T10:06:00+00:00"),
        "task_succeeded": True,
        "failure_type": "",
        "failure_detail": "",
        "failure_category": None,
        "is_technical_failure": False,
        "success_signal_source": "llm_verdict",
        "task_summary": "the model's own summary",
    }
    row.update(overrides)
    facets.rows[thread_id] = row
    return row


def test_late_thumbs_down_flips_a_stored_success(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    out = run_session_facets({})

    row = facets.rows["c1"]
    assert out["feedback_refreshed"] == 1
    assert row["task_succeeded"] is False
    assert row["success_signal_source"] == "explicit_feedback"
    assert row["failure_category"] == "behavioral"
    assert row["failure_type"] == "quality_issue"
    # The sweep never saw the transcript, so it must not touch what the model said.
    assert row["task_summary"] == "the model's own summary"


def test_late_thumbs_up_flips_a_stored_failure(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="capability_gap",
        failure_detail="Could not answer.",
        failure_category="behavioral",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "up"}]}

    run_session_facets({})

    row = facets.rows["c1"]
    assert row["task_succeeded"] is True
    assert row["success_signal_source"] == "explicit_feedback"
    assert row["failure_type"] == ""
    assert row["failure_category"] is None


def test_the_sweep_runs_even_when_the_main_page_is_empty(monkeypatch):
    """The steady state IS an empty page — that is exactly when late feedback
    needs sweeping. An early return there would make the whole fix dead code
    on any instance that has caught up with its corpus."""
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    out = run_session_facets({})

    assert out["processed"] == 0
    assert out["feedback_refreshed"] == 1
    assert facets.rows["c1"]["task_succeeded"] is False


def test_a_carried_model_failure_type_survives_a_thumbs_down(monkeypatch):
    """Rule 1's negative branch keeps the model's own failure_type — but only
    when the stored one genuinely IS the model's (`llm_verdict`)."""
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="capability_gap",
        failure_detail="Asked for X, got Y.",
        failure_category="behavioral",
        success_signal_source="llm_verdict",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    run_session_facets({})

    assert facets.rows["c1"]["failure_type"] == "capability_gap"
    assert facets.rows["c1"]["failure_detail"] == "Asked for X, got Y."


def test_a_reconciled_failure_type_is_not_fed_back_as_the_models(monkeypatch):
    """A row decided by Rule 2 stores a TECHNICAL failure_type that the model
    never produced. Feeding it back through Rule 1 — which hardcodes
    `failure_category="behavioral"` — would store the self-contradictory
    `rate_limit_error` / `behavioral` pairing that Rule 5's own
    `_TECHNICAL_FAILURE_TYPES` classification exists to prevent."""
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="rate_limit_error",
        failure_detail="Recorded error (status=error, types=rate_limited).",
        failure_category="technical",
        is_technical_failure=True,
        success_signal_source="recorded_error",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    run_session_facets({})

    row = facets.rows["c1"]
    assert row["failure_type"] == "quality_issue"
    assert row["failure_category"] == "behavioral"
    assert row["is_technical_failure"] is False


def test_a_thread_with_no_stored_facet_row_is_skipped(monkeypatch):
    """Feedback on a conversation with no facets, long past the grace window.

    The sweep has nothing to reconcile and stops waiting for it — the
    conversation is extracted with the feedback folded in whenever the walk
    reaches it. Inside the grace window the cursor is HELD instead, because a
    first extraction may be in flight with a pre-feedback record; see
    ``test_feedback_on_a_not_yet_extracted_conversation_holds_the_cursor``.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    marks.feedback.updated = [("not-yet-extracted", _feedback_at(0))]
    marks.feedback.by_session = {"not-yet-extracted": [{"verdict": "down"}]}

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 0
    assert facets.rows == {}


def test_an_unchanged_verdict_is_not_rewritten(monkeypatch):
    """Feedback that was already reconciled (a comment edit, a re-submitted
    identical verdict) must not burn a write on every tick."""
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    original_extracted_at = datetime.fromisoformat("2026-09-01T10:06:00+00:00")
    _stored(facets, "c1", success_signal_source="explicit_feedback", extracted_at=original_extracted_at)
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "up"}]}

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 0
    assert facets.rows["c1"]["extracted_at"] == original_extracted_at


def test_a_thread_whose_extraction_already_saw_the_feedback_is_not_rewritten(monkeypatch):
    """The redundant case costs nothing, which is why the sweep can scan every id.

    When the extraction's own record carried the feedback, Rule 1 already ran
    inline and the sweep recomputes the SAME verdict — so the equality check
    skips the write. This is what makes skipping this-tick threads
    unnecessary, and skipping them was actively harmful: see
    ``test_feedback_landing_during_this_tick_is_not_lost`` for the thumb that
    arrives between the record read and the scan.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    # This record DOES carry the thumb, unlike `_page`'s default.
    conv = dict(_CONV, thread_id="c0", feedback_json=[{"verdict": "down"}])
    page = [(conv, (datetime.fromisoformat("2026-09-01T11:00:00+00:00"), "c0"))]
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: page)
    marks.feedback.updated = [("c0", _feedback_at(0))]
    marks.feedback.by_session = {"c0": [{"verdict": "down"}]}

    out = run_session_facets({})

    assert out["processed"] == 1
    # Reconciled by the EXTRACTION, so the sweep finds nothing to change.
    assert facets.rows["c0"]["success_signal_source"] == "explicit_feedback"
    assert facets.rows["c0"]["task_succeeded"] is False
    assert out["feedback_refreshed"] == 0


def test_the_sweep_advances_its_own_watermark_not_the_main_one(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    run_session_facets({})

    assert marks.value is None, "the sweep must not touch the main walk's watermark"
    assert marks.feedback_value is not None
    # Window exhausted -> jump to `until`, with the no-keyset sentinel.
    assert marks.feedback_value[1] == "-"


def test_a_full_feedback_page_resumes_from_the_last_scanned_row(monkeypatch):
    """A feedback burst wider than the cap must resume from the last id
    actually scanned, not jump to `until` and drop the remainder."""
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    monkeypatch.setattr(mod, "FEEDBACK_SWEEP_LIMIT", 2)
    for i in range(4):
        _stored(facets, f"c{i}")
    marks.feedback.updated = [(f"c{i}", _feedback_at(i)) for i in range(4)]
    marks.feedback.by_session = {f"c{i}": [{"verdict": "down"}] for i in range(4)}

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 2
    assert marks.feedback_value == (_feedback_at(1), "c1")
    assert facets.rows["c2"]["task_succeeded"] is True, "past the cap, untouched this tick"

    # Next tick resumes strictly past the stored keyset position.
    out = run_session_facets({})
    assert out["feedback_refreshed"] == 2
    assert facets.rows["c2"]["task_succeeded"] is False
    assert facets.rows["c3"]["task_succeeded"] is False


def test_the_sweep_is_skipped_when_the_feature_is_off(monkeypatch):
    import app.worker.kinds_session_facets as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    assert run_session_facets({})["status"] == "skipped"


def test_feedback_landing_during_this_tick_is_not_lost(monkeypatch):
    """The race the sweep's watermark would otherwise step straight over.

    The main walk reads a conversation's record at 10:00 (no feedback), the
    thumb lands at 10:01 while the LLM call is still running, and the
    extraction stores a success at 10:02. The sweep then scans that 10:01
    feedback — and if it skipped the thread merely because this tick had
    extracted it, it would still advance its watermark past 10:01. Nothing
    revisits the conversation after that: `conversation_end` never moved, so
    the walk skips it as already done, and the next sweep window opens after
    the feedback it just stepped over. The stale verdict would be permanent
    — exactly the defect this whole sweep exists to fix, re-entering through
    a one-tick window.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    # The record carries NO feedback: this is the page read before the thumb.
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))
    marks.feedback.updated = [("c0", _feedback_at(0))]
    marks.feedback.by_session = {"c0": [{"verdict": "down"}]}

    out = run_session_facets({})

    assert out["processed"] == 1, "the main walk still extracted it"
    assert out["feedback_refreshed"] == 1, "and the sweep still reconciled it"
    assert facets.rows["c0"]["task_succeeded"] is False
    assert facets.rows["c0"]["success_signal_source"] == "explicit_feedback"


def test_repeated_feedback_keeps_the_models_failure_diagnosis(monkeypatch):
    """A second feedback event must not degrade a specific diagnosis.

    Once Rule 1 has carried the model's `capability_gap` onto a row, the
    row's `success_signal_source` reads `explicit_feedback` — so a
    provenance test that trusts only `llm_verdict` would treat the model's
    own failure_type as untrusted on the NEXT event (a comment edit bumps
    `updated_at` without any verdict change) and overwrite it with the
    generic `quality_issue` fallback. A fresh extraction would have kept
    `capability_gap`, so the sweep would drift away from the walk with every
    repeat.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="capability_gap",
        failure_detail="Asked for X, got Y.",
        failure_category="behavioral",
        success_signal_source="explicit_feedback",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    run_session_facets({})

    assert facets.rows["c1"]["failure_type"] == "capability_gap"
    assert facets.rows["c1"]["failure_detail"] == "Asked for X, got Y."


def test_a_derived_technical_type_is_still_not_trusted_as_the_models(monkeypatch):
    """The widened provenance test must not also start trusting rules 2/3.

    Guards the other side of the fix above: a row decided by Rule 2 stores a
    failure_type reconciliation DERIVED, and feeding it back through Rule 1
    would store `rate_limit_error` / `behavioral`.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="rate_limit_error",
        failure_category="technical",
        is_technical_failure=True,
        success_signal_source="recorded_error",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    run_session_facets({})

    assert facets.rows["c1"]["failure_type"] == "quality_issue"
    assert facets.rows["c1"]["is_technical_failure"] is False


def test_a_reversal_restores_the_models_own_diagnosis(monkeypatch):
    """Thumbs-up then thumbs-down must not degrade to the generic fallback.

    A positive rating deliberately CLEARS `failure_type`/`failure_detail` —
    a row reading `task_succeeded=True` while still labelled `capability_gap`
    is self-contradictory. But that erases the only copy of the model's
    diagnosis, so a later negative rating had nothing to carry forward and
    stored `quality_issue`, while a fresh extraction — which still holds the
    LLM's own facets — would restore `capability_gap`.

    The row now keeps the model's raw output in its own columns, untouched by
    reconciliation, so the two paths agree however many times the verdict
    flips.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=True,
        failure_type="",
        failure_detail="",
        failure_category=None,
        success_signal_source="explicit_feedback",
        llm_failure_type="capability_gap",
        llm_failure_detail="Unsupported operation.",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    run_session_facets({})

    assert facets.rows["c1"]["failure_type"] == "capability_gap"
    assert facets.rows["c1"]["failure_detail"] == "Unsupported operation."


def test_a_row_predating_the_raw_columns_falls_back_to_provenance(monkeypatch):
    """Rows extracted before the migration carry NULL there.

    They must still reconcile — from the stored reconciled fields, exactly as
    before — rather than every legacy row degrading to `quality_issue` on the
    first sweep after deploy.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="capability_gap",
        failure_detail="Asked for X, got Y.",
        failure_category="behavioral",
        success_signal_source="llm_verdict",
        llm_failure_type=None,
        llm_failure_detail=None,
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    run_session_facets({})

    assert facets.rows["c1"]["failure_type"] == "capability_gap"


def test_a_failed_compare_and_set_is_retried_against_the_new_row(monkeypatch):
    """A re-extraction that moved the row on had not necessarily SEEN the thumb.

    Extraction A reads the conversation before the feedback lands, then stores
    a NEWER `conversation_end` while the sweep is mid-flight. The sweep's
    compare-and-set — pinned to the row it read — fails. Treating that as
    "the fresh row already reconciled it" is the false assumption: A never saw
    the thumb, and a newer `conversation_end` sails through `upsert`'s guard
    (the equal-pair downgrade rule does not apply), so the stale verdict
    stands. The sweep re-reads and reconciles against the new pair instead.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    moved = {"done": False}
    real_rows_for_threads = facets.rows_for_threads

    def _move_once(source, thread_ids):
        rows = real_rows_for_threads(source, thread_ids)
        snapshot = {t: dict(r) for t, r in rows.items()}
        if not moved["done"]:
            # A lands between the read and the write, with a NEWER state.
            moved["done"] = True
            for t in rows:
                facets.rows[t]["conversation_end"] = datetime.fromisoformat("2026-09-01T10:09:00+00:00")
        return snapshot

    facets.rows_for_threads = _move_once

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 1, "the retry must land on the new row"
    assert facets.rows["c1"]["task_succeeded"] is False
    assert facets.rows["c1"]["success_signal_source"] == "explicit_feedback"


def test_an_unresolvable_row_holds_the_feedback_watermark(monkeypatch):
    """Never step past a thumb that was not actually applied.

    If the row keeps moving under the sweep, the feedback position stays
    unresolved — and advancing the cursor past it would lose it for good,
    because feedback moves neither freshness field and no later walk revisits
    an unchanged conversation.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    real_rows_for_threads = facets.rows_for_threads

    def _always_move(source, thread_ids):
        rows = real_rows_for_threads(source, thread_ids)
        snapshot = {t: dict(r) for t, r in rows.items()}
        for t in rows:
            prev = facets.rows[t]["conversation_end"]
            facets.rows[t]["conversation_end"] = prev + timedelta(minutes=1)
        return snapshot

    facets.rows_for_threads = _always_move

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 0
    assert marks.feedback_value is None, "the cursor must not step past an unapplied thumb"


def test_a_row_the_extraction_already_reconciled_is_resolved_not_held(monkeypatch):
    """The benign case must not hold the cursor forever.

    When the re-extraction DID see the feedback, the new row already carries
    the same verdict — that is resolved, not unresolved, so the sweep advances
    normally.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    real_rows_for_threads = facets.rows_for_threads

    def _move_and_reconcile(source, thread_ids):
        rows = real_rows_for_threads(source, thread_ids)
        snapshot = {t: dict(r) for t, r in rows.items()}
        for t in rows:
            if facets.rows[t]["success_signal_source"] != "explicit_feedback":
                facets.rows[t].update(
                    conversation_end=datetime.fromisoformat("2026-09-01T10:09:00+00:00"),
                    task_succeeded=False,
                    failure_type="quality_issue",
                    failure_detail="User rated the answer negatively.",
                    failure_category="behavioral",
                    is_technical_failure=False,
                    success_signal_source="explicit_feedback",
                )
        return snapshot

    facets.rows_for_threads = _move_and_reconcile

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 0, "nothing to write — the extraction already did it"
    assert marks.feedback_value is not None, "and the cursor still advances"


def test_the_feedback_window_lags_now_so_in_flight_commits_are_not_skipped(monkeypatch):
    """`updated_at` is the transaction's START time, not its commit time.

    `chat_message_feedback.upsert` stamps `updated_at` from PostgreSQL's
    `current_timestamp`, which is fixed at transaction start. A transaction
    can therefore carry an `updated_at` earlier than a freshly-read `now()`
    while still being invisible to this sweep's SELECT snapshot — and if the
    cursor then advanced to that `now()`, the row would belong to no window
    at all and the thumb would be lost.

    So the window's upper bound lags real time. Anything stamped before it
    started long enough ago to have committed.
    """
    import app.worker.kinds_session_facets as mod

    assert mod.FEEDBACK_VISIBILITY_LAG > timedelta(0)

    seen = {}
    _facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])

    real_query = marks.feedback.session_ids_updated_between

    def _capture(since, until, **kw):
        seen["until"] = until
        return real_query(since, until, **kw)

    marks.feedback.session_ids_updated_between = _capture
    run_session_facets({})

    lag = datetime.now(UTC) - seen["until"]
    assert lag >= mod.FEEDBACK_VISIBILITY_LAG
    # The cursor parks at that same lagged bound, so the next window starts
    # exactly where this one stopped — no gap for a late commit to fall into.
    assert marks.feedback_value == (seen["until"], "-")


def test_the_extraction_stamps_the_feedback_version_its_record_carried(monkeypatch):
    """Without the stamp, nothing can order this verdict against the sweep's."""
    import app.worker.kinds_session_facets as mod

    facets, _marks = _enable(monkeypatch, mod)
    conv = dict(
        _CONV,
        thread_id="c0",
        feedback_json=[
            {"verdict": "down", "updated_at": "2026-09-01T12:00:00+00:00"},
            {"verdict": "down", "updated_at": "2026-09-01T12:30:00+00:00"},
        ],
    )
    page = [(conv, (datetime.fromisoformat("2026-09-01T11:00:00+00:00"), "c0"))]
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: page)

    run_session_facets({})

    assert facets.rows["c0"]["feedback_seen_at"] == datetime.fromisoformat("2026-09-01T12:30:00+00:00")


def test_a_conversation_with_no_feedback_stamps_nothing(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, _marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))

    run_session_facets({})

    assert facets.rows["c0"]["feedback_seen_at"] is None


def test_the_sweep_stamps_the_snapshot_it_reconciled_from(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down", "updated_at": "2026-09-01T12:00:00+00:00"}]}

    run_session_facets({})

    assert facets.rows["c1"]["feedback_seen_at"] == datetime.fromisoformat("2026-09-01T12:00:00+00:00")


def test_the_version_stamp_falls_back_to_created_at(monkeypatch):
    """Feedback exported before `updated_at` was carried still orders."""
    import app.worker.kinds_session_facets as mod

    assert mod._feedback_seen_at([{"verdict": "up", "created_at": "2026-09-01T12:00:00+00:00"}]) == (
        datetime.fromisoformat("2026-09-01T12:00:00+00:00")
    )
    assert mod._feedback_seen_at([]) is None
    assert mod._feedback_seen_at([{"verdict": "up"}]) is None


def test_the_sweep_runs_even_when_the_extractor_cannot_be_built(monkeypatch):
    """Reconciling late feedback needs Postgres, not an LLM.

    An instance can hold facet rows and later lose its provider credentials.
    Building the extractor first meant the whole tick aborted before the
    sweep — so a thumb on an old conversation could never be applied, despite
    needing no model call at all.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    import connectors.llm as llm_mod

    def _boom(*_a, **_k):
        raise RuntimeError("no provider credentials")

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", _boom)

    with pytest.raises(RuntimeError, match="no provider credentials"):
        run_session_facets({})

    # The sweep ran to completion FIRST, and its writes are committed —
    # re-raising afterwards reports the outage without discarding that work.
    assert facets.rows["c1"]["task_succeeded"] is False
    assert facets.rows["c1"]["success_signal_source"] == "explicit_feedback"


def test_an_extractor_failure_still_fails_the_job(monkeypatch):
    """The sweep running on is not a licence to swallow the outage.

    The worker marks any RETURNED result completed — only a raised exception
    reaches job-failure monitoring. Reporting the error in the result dict
    instead would turn a dead provider into a silently healthy job.
    """
    import app.worker.kinds_session_facets as mod

    _facets, _marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: _page(1))

    import connectors.llm as llm_mod

    def _boom(*_a, **_k):
        raise RuntimeError("no provider credentials")

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", _boom)

    with pytest.raises(RuntimeError, match="no provider credentials"):
        run_session_facets({})


def test_an_older_sweep_does_not_rewind_the_feedback_cursor(monkeypatch):
    """Two handlers can overlap; completion order is not cursor order.

    The main walk already guards its watermark this way. Without the same
    guard here a stalled sweep replays a window every tick, and recurring
    overlap can stop the cursor advancing at all.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down"}]}

    # This handler reads its start position, then a later-started sweep
    # finishes first and records progress past it — mid-flight, exactly as an
    # overlapping manual and scheduled job would.
    ahead = datetime.now(UTC) + timedelta(hours=1)
    real_list = marks.feedback.list_for_sessions

    def _overtake(session_ids):
        marks.values[mod.FEEDBACK_WATERMARK_NAME] = (ahead, "-")
        return real_list(session_ids)

    marks.feedback.list_for_sessions = _overtake

    run_session_facets({})

    assert marks.feedback_value == (ahead, "-"), "an older handler rewound the cursor"


def test_feedback_on_a_not_yet_extracted_conversation_holds_the_cursor(monkeypatch):
    """A first extraction can already be in flight when the thumb lands.

    Job A reads the conversation with no feedback and starts its LLM call. The
    thumb arrives. The sweep scans it, finds NO facet row yet, and — treating
    "nothing to reconcile" as done — advances past the thumb. A then inserts
    its pre-feedback verdict as the row's first version, which no cursor ever
    revisits. Recent feedback with no row is unresolved, not resolved.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    recent = datetime.now(UTC) - mod.FEEDBACK_VISIBILITY_LAG - timedelta(seconds=30)
    marks.feedback.updated = [("not-yet-extracted", recent)]
    marks.feedback.by_session = {"not-yet-extracted": [{"verdict": "down"}]}

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 0
    assert facets.rows == {}
    assert marks.feedback_value is None, "the cursor must wait for the extraction to land"


def test_an_old_thumb_with_no_row_stops_holding_the_cursor(monkeypatch):
    """The wait is bounded, or one conversation stalls every later thumb.

    A conversation whose extraction permanently fails would otherwise pin the
    feedback cursor for good — the same "one poisoned conversation stops the
    corpus" failure the main walk refuses to accept. Past the grace window the
    sweep gives up on it and moves on.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    stale = datetime.now(UTC) - mod.PENDING_EXTRACTION_GRACE - timedelta(minutes=5)
    marks.feedback.updated = [("never-extractable", stale)]
    marks.feedback.by_session = {"never-extractable": [{"verdict": "down"}]}

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 0
    assert facets.rows == {}
    assert marks.feedback_value is not None, "the cursor must not stall forever"


def test_a_matching_verdict_still_advances_the_freshness_stamp(monkeypatch):
    """"Same verdict" is not the same as "same feedback".

    A stored thumbs-down carries stamp 10:00. An extraction snapshots a
    temporary thumbs-up at 10:05 and stalls. The user reverts to thumbs-down
    at 10:10. The sweep sees the failure already stored and — comparing only
    the six verdict fields — returns, leaving 10:00 recorded. The stalled
    10:05 extraction then clears the repository's freshness guard (10:05 >
    10:00) and stores success, although the current feedback is down.

    Skipping is only safe when the verdict AND the feedback version are both
    current.
    """
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="quality_issue",
        failure_detail="User rated the answer negatively.",
        failure_category="behavioral",
        success_signal_source="explicit_feedback",
        feedback_seen_at=datetime.fromisoformat("2026-09-01T10:00:00+00:00"),
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {
        "c1": [{"verdict": "down", "updated_at": "2026-09-01T10:10:00+00:00"}]
    }

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 1, "the stamp had to be advanced"
    assert facets.rows["c1"]["feedback_seen_at"] == datetime.fromisoformat("2026-09-01T10:10:00+00:00")
    assert facets.rows["c1"]["task_succeeded"] is False


def test_a_fully_current_row_is_still_not_rewritten(monkeypatch):
    """Verdict and stamp both current — nothing to do, no write."""
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    seen = datetime.fromisoformat("2026-09-01T10:10:00+00:00")
    original = datetime.fromisoformat("2026-09-01T10:06:00+00:00")
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="quality_issue",
        failure_detail="User rated the answer negatively.",
        failure_category="behavioral",
        success_signal_source="explicit_feedback",
        feedback_seen_at=seen,
        extracted_at=original,
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [{"verdict": "down", "updated_at": seen.isoformat()}]}

    out = run_session_facets({})

    assert out["feedback_refreshed"] == 0
    assert facets.rows["c1"]["extracted_at"] == original
