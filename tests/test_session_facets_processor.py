import json
from pathlib import Path

import pytest

from services.session_pipeline.contract import ProcessorResult
from services.session_processors.facets import FacetsProcessor, record_from_turns
from src.corporate_memory.fast_path import windows
from src.session_analysis.deterministic import compute_deterministic

_LLM_PAYLOAD = {
    "task_summary": "Wanted a revenue breakdown.",
    "task_label": "Break down revenue",
    "task_category": "data-analysis",
    "outcome_type": "query-result",
    "task_succeeded": True,
    "failure_type": "",
    "failure_detail": "",
    "improvement_suggestion": "",
    "conversation_completed": True,
    "user_acknowledgment": True,
    "follow_up_question": False,
    "task_completed": True,
    "user_sentiment": "positive",
    "task_success_confidence": 0.9,
    "explicit_feedback": "",
}


class FakeExtractor:
    def __init__(self):
        self.calls = 0
        self.timeouts = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        self.timeouts.append(timeout_s)
        return dict(_LLM_PAYLOAD)


class FakeRepo:
    def __init__(self, cache=None):
        self.rows = {}
        self.cache = cache or {}

    def get_cache_keys(self, source):
        return dict(self.cache)

    def get_cache_key(self, source, thread_id):
        return self.cache.get(thread_id)

    def upsert(self, row):
        self.rows[(row["source"], row["thread_id"])] = row
        # Mirror the real repo's contract: True == written.
        return True


def _write_session(tmp_path: Path, name: str = "sess.jsonl") -> Path:
    turns = [
        {
            "type": "user",
            "timestamp": "2026-09-01T10:00:00Z",
            "sessionId": "s1",
            "message": {"role": "user", "content": "break down revenue"},
        },
        {
            "type": "assistant",
            "timestamp": "2026-09-01T10:01:00Z",
            "sessionId": "s1",
            "message": {
                "role": "assistant",
                "model": "test-model",
                "content": [{"type": "text", "text": "Here is the breakdown."}],
            },
        },
    ]
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(t) for t in turns), encoding="utf-8")
    return path


def test_record_from_turns_filters_non_conversational_events():
    """Finding 1: progress/system/summary events must never become a
    Message — they routinely number in the dozens per session and previously
    inflated message_count and corrupted last_message_role."""
    turns = [
        {"type": "system"},
        {"type": "user", "message": {"role": "user", "content": "hi"}},
        {"type": "progress"},
        {"type": "progress"},
        {"type": "assistant", "message": {"role": "assistant", "content": "hello."}},
        {"type": "summary"},
        {"type": "file-history-snapshot"},
        {"type": "queue-operation"},
        {"type": "attachment", "timestamp": "2026-09-01T10:02:00Z", "attachment": {"type": "file"}},
        {"type": "last-prompt", "lastPrompt": "hi"},
        {"type": "cost-state", "message": {"content": "state"}},
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert rec.message_count == 2
    assert rec.messages[-1].role == "assistant"
    assert rec.messages[-1].content == "hello."


def test_record_from_turns_keeps_messages_queued_while_the_assistant_was_busy():
    def queued(prompt, **fields):
        return {
            "type": "attachment",
            "attachment": {"type": "queued_command", "commandMode": "prompt", "prompt": prompt, **fields},
        }

    turns = [
        {"type": "user", "message": {"role": "user", "content": "fix the build"}},
        {"type": "assistant", "message": {"role": "assistant", "content": "working on it"}},
        queued("It didn't work", origin={"kind": "human"}),
        queued("try again", origin={"kind": "human"}),
        queued(
            '<cross-session-message from="x" from-name="Coordinator">OK to query</cross-session-message>',
            origin={"kind": "peer"},
            isMeta=True,
        ),
        queued("<task-notification>done</task-notification>", origin={"kind": "task-notification"}),
        queued("<system-reminder>note</system-reminder>", origin={"kind": "human"}),
        queued("Background task completed", origin={"kind": "task-notification"}),
        queued("<bash-stdout>ok</bash-stdout>", origin={"kind": "human"}),
        queued("<table><tr><td>1</td></tr></table> why does this fail?", origin={"kind": "human"}),
        {
            "type": "attachment",
            "attachment": {"type": "queued_command", "commandMode": "task-notification", "prompt": "x"},
        },
        {"type": "user", "message": {"role": "user", "content": "try again"}},
        {"type": "assistant", "message": {"role": "assistant", "content": "fixed."}},
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert [(m.role, m.content) for m in rec.messages] == [
        ("user", "fix the build"),
        ("assistant", "working on it"),
        ("user", "It didn't work"),
        ("user", "try again"),
        ("other_session", "OK to query"),
        ("user", "<table><tr><td>1</td></tr></table> why does this fail?"),
        ("user", "try again"),
        ("assistant", "fixed."),
    ]
    assert rec.turn_count == 5


def test_record_from_turns_keeps_only_the_persons_words_in_telemetry_prompts():
    def prompt(text):
        return {"type": "user", "message": {"role": "user", "content": text}}

    turns = [
        prompt("Background (from the session that started this one):\nship the fix"),
        {"type": "assistant", "message": {"role": "assistant", "content": "on it"}},
        prompt("<task-notification>\n<task-id>b1</task-id>\n</task-notification>"),
        prompt('<cross-session-message from="s" from-name="Lead">\nThe operator: "merge it"\n</cross-session-message>'),
        prompt("<ci-monitor-event>CI failed</ci-monitor-event>"),
        prompt("Base directory for this skill: /skills/x"),
        prompt("<system-reminder>context</system-reminder>\nthe revenue column is net, not gross"),
        {"type": "assistant", "message": {"role": "assistant", "content": "noted"}},
        prompt("keep this sample\n```\n<system-reminder>x</system-reminder>\n```"),
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert [(m.role, m.content) for m in rec.messages] == [
        ("other_session", "Background (from the session that started this one):\nship the fix"),
        ("assistant", "on it"),
        ("other_session", 'The operator: "merge it"'),
        ("user", "the revenue column is net, not gross"),
        ("assistant", "noted"),
        ("user", "keep this sample\n```\n<system-reminder>x</system-reminder>\n```"),
    ]
    assert rec.turn_count == 2
    assert rec.reattributed_prompts == 6
    assert [w.user for w in windows(rec, after=-1)][0] == "the revenue column is net, not gross"


def test_record_from_turns_tags_trailing_tool_result_as_tool_role():
    """Finding 2: a tool_result block rides inside a user-role message. The
    final Message here must be role="tool" so deterministic.py's
    assistant_responded_after_last_tool — the Rule 3 abrupt-termination
    trigger — actually fires instead of staying permanently dead."""
    turns = [
        {"type": "user", "message": {"role": "user", "content": "run the query"}},
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {}}],
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "tu_1", "is_error": False, "content": "ok"}],
            },
        },
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert rec.messages[-1].role == "tool"
    det = compute_deterministic(rec)
    assert det.assistant_responded_after_last_tool is False


def test_record_from_turns_does_not_count_tool_results_as_user_turns():
    """Finding 2: a tool-using session must not inflate turn_count with the
    tool_result turns Claude Code inserts automatically — only genuine
    user-typed turns count, or Rule 4's long_engaged threshold fires on tool
    volume instead of real back-and-forth."""
    turns = [
        {"type": "user", "message": {"role": "user", "content": "run the query"}},
        {
            "type": "assistant",
            "message": {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {}}],
            },
        },
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "tu_1", "is_error": False, "content": "ok"}],
            },
        },
        {
            "type": "assistant",
            "message": {"role": "assistant", "content": [{"type": "text", "text": "Done."}]},
        },
        {"type": "user", "message": {"role": "user", "content": "thanks"}},
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert rec.turn_count == 2


def test_record_from_turns_counts_mixed_tool_result_and_text_as_user_turn():
    """A message carrying BOTH a tool_result block and real user text is a
    genuine turn — the human typed something — so it counts as "user" and
    keeps the typed text, even though it also carries a tool_result block."""
    turns = [
        {
            "type": "user",
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "tu_1", "is_error": False, "content": "ok"},
                    {"type": "text", "text": "also, what about last month?"},
                ],
            },
        },
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert rec.turn_count == 1
    assert rec.messages[-1].role == "user"
    assert rec.messages[-1].content == "also, what about last month?"


def test_a_transcript_with_only_bookkeeping_lines_is_not_sent_to_the_llm(tmp_path):
    lines = [
        {"type": "summary", "summary": "Earlier work", "leafUuid": "u1"},
        {"type": "file-history-snapshot", "messageId": "m1", "snapshot": {}},
        {"type": "last-prompt", "sessionId": "s1", "timestamp": "2026-09-01T10:00:00Z"},
        {"type": "user", "sessionId": "s1", "message": {"role": "user", "content": [{"type": "image"}]}},
    ]
    path = tmp_path / "s1.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines), encoding="utf-8")
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)

    result = proc.process_session(path, "alice", "alice/s1.jsonl", conn=None)

    assert result.items_count == 0
    assert extractor.calls == 0
    assert repo.rows == {}


def test_process_session_passes_the_fixed_llm_call_timeout(tmp_path):
    """Outside a budgeted runner tick (TICK_DEADLINE unset: the one-shot
    path) the analyst driver passes a fixed per-call cap — matching
    src.anonymization_ner.DEFAULT_TIMEOUT_S, the existing convention for an
    LLM call with no caller-side deadline of its own."""
    from services.session_processors.facets import _LLM_CALL_TIMEOUT_S

    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)
    assert extractor.timeouts == [_LLM_CALL_TIMEOUT_S]
    assert _LLM_CALL_TIMEOUT_S == 120.0


def test_memory_capture_is_skipped_when_upsert_keeps_the_newer_row(tmp_path, monkeypatch):
    import services.session_processors.facets as mod

    repo = FakeRepo()
    monkeypatch.setattr(repo, "upsert", lambda row: False)
    extractor = FakeExtractor()
    calls = []
    monkeypatch.setattr(mod, "capture_memory_signals", lambda *a, **kw: calls.append(1))
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    result = proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)
    assert result.items_count == 1
    assert calls == []


def test_a_capture_that_cannot_be_recorded_leaves_the_session_for_the_next_tick(tmp_path, monkeypatch):
    import services.session_processors.facets as mod

    repo = FakeRepo()
    extractor = FakeExtractor()

    def _boom(*a, **kw):
        raise RuntimeError("capture ledger unreachable")

    monkeypatch.setattr(mod, "capture_memory_signals", _boom)
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    with pytest.raises(mod.MemoryCaptureIncomplete):
        proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)


def test_builder_carries_the_configured_per_run_cap(monkeypatch):
    """`session_analysis.max_conversations_per_run` is documented as "per
    scheduler tick, per corpus". The analyst corpus honours it by declaring
    it as the processor's own attempt cap, which
    `/api/admin/run-session-processor` reads and hands to the runner."""
    from services.session_processors.facets import build_facets_processor

    cfg = {
        "model": "m1",
        "corpora": ("analyst",),
        "max_conversations_per_run": 25,
        "max_concurrent": 4,
    }
    monkeypatch.setattr("app.instance_config.get_session_analysis_config", lambda: cfg)
    monkeypatch.setattr("app.instance_config.get_memory_config", lambda: None)
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda **_kw: {})
    monkeypatch.setattr("connectors.llm.create_routed_extractor", lambda *_a, **_k: FakeExtractor())

    assert build_facets_processor().max_sessions_per_run == 25


def test_process_session_accepts_the_runner_s_real_keyword_arguments(tmp_path):
    """The runner calls every processor with ``user_id=...``.

    ``services/session_pipeline/runner.py`` passes ``user_id=resolved_uid``
    positionally-after-conn to EVERY processor, whether or not the processor
    wants it. A processor without ``**kwargs`` raises TypeError before it
    parses a single turn; the runner then leaves the state row unwritten, so
    the same files retry every tick forever and no facet is ever produced.

    The other tests in this file call ``process_session`` directly with the
    four positional arguments, which is exactly why that whole failure mode
    was invisible. This test pins the real call shape instead.
    """
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)

    result = proc.process_session(
        _write_session(tmp_path),
        "alice",
        "sess.jsonl",
        None,
        user_id="u1",
    )

    assert result.items_count == 1
    assert extractor.calls == 1
    assert ("analyst", "s1") in repo.rows


def test_a_prompt_version_bump_reprocesses_a_cached_session(tmp_path, monkeypatch):
    """A cached row at an OLD prompt_version must not be skipped.

    The framework re-offers every file when the processor's `version` rises,
    but if the facet cache compared only `conversation_end` the driver would
    skip every one of them and a deliberate prompt change would rewrite
    nothing — the bump would look like it worked and silently do nothing.
    """
    import src.session_analysis.record as record_mod

    path = _write_session(tmp_path)
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)

    proc.process_session(path, "alice", "sess.jsonl", None, user_id="u1")
    assert extractor.calls == 1
    stored = repo.rows[("analyst", "s1")]

    # Same conversation, same end, same version -> skipped.
    repo.cache = {"s1": (stored["conversation_end"], stored["prompt_version"])}
    assert proc.process_session(path, "alice", "sess.jsonl", None, user_id="u1").items_count == 0
    assert extractor.calls == 1

    # Same conversation, same end, OLDER version -> reprocessed.
    repo.cache = {"s1": (stored["conversation_end"], record_mod.PROMPT_VERSION - 1)}
    assert proc.process_session(path, "alice", "sess.jsonl", None, user_id="u1").items_count == 1
    assert extractor.calls == 2


def test_exported_chat_sessions_are_not_analysed_as_analyst_sessions(tmp_path):
    """A file named after its OWN sessionId is one this instance exported.

    `run_processor` exports recently-active chat sessions into the very
    directory it then scans, so without a guard the same conversation is
    extracted twice — here as source="analyst", and by the chat worker as
    source="chat". The key is (source, thread_id), so both rows persist: the
    instance pays twice and every aggregate counts the conversation twice.
    """
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)

    # `_write_session` writes turns carrying sessionId "s1"; the exporter
    # names such a file after that same id.
    path = _write_session(tmp_path, name="chat-s1.jsonl")
    result = proc.process_session(path, "alice", "u1/chat-s1.jsonl", None, user_id="u1")

    assert result.items_count == 0
    assert extractor.calls == 0, "an exported chat session must not reach the LLM here"
    assert repo.rows == {}


def test_an_analyst_upload_named_like_a_chat_export_is_still_analysed(tmp_path):
    """The guard is provenance, not a naming convention.

    The upload API accepts any safe filename, so an analyst may legitimately
    upload `chat-quarterly-review.jsonl`. That file's own sessionId is not
    "quarterly-review", so it is not an export of this instance's and it must
    still get facets — keying on the bare `chat-` prefix would silently drop
    it forever, since the runner records the file as processed either way.
    """
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)

    path = _write_session(tmp_path, name="chat-quarterly-review.jsonl")
    result = proc.process_session(
        path, "alice", "alice/chat-quarterly-review.jsonl", None, user_id="u1"
    )

    assert result.items_count == 1
    assert extractor.calls == 1
    assert ("analyst", "s1") in repo.rows


def test_legacy_top_level_tool_results_are_tagged_and_counted():
    """Older JSONL stores a tool result as a top-level `tool_use_result`.

    Without handling it, such an event became an empty message whose role
    was the literal "tool_use_result" — so `last_message_role` never equalled
    "tool", Rule 3 (abrupt termination) stayed dead on those sessions, and
    the `is_error` flag was never counted.
    """
    turns = [
        {"type": "user", "sessionId": "s1", "message": {"role": "user", "content": "run it"}},
        {
            "type": "assistant",
            "sessionId": "s1",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "tu_1", "name": "run_query", "input": {}},
                    {"type": "tool_use", "id": "tu_2", "name": "search", "input": {}},
                ],
            },
        },
        {"type": "tool_use_result", "sessionId": "s1", "tool_use_id": "tu_1", "is_error": True},
        {"type": "tool_use_result", "sessionId": "s1", "toolUseId": "tu_1", "is_error": True},
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert rec.messages[-1].role == "tool"
    assert rec.tool_error_count == 2
    assert rec.tool_error_count_by_name == {"run_query": 2}

    from src.session_analysis.deterministic import compute_deterministic

    assert compute_deterministic(rec).assistant_responded_after_last_tool is False


def test_the_cache_is_read_one_row_at_a_time(tmp_path):
    """The runner calls process_session per session, so a corpus-wide read
    here would re-scan every stored key per candidate."""
    calls = {"per_row": 0, "whole_corpus": 0}

    class CountingRepo(FakeRepo):
        def get_cache_key(self, source, thread_id):
            calls["per_row"] += 1
            return None

        def get_cache_keys(self, source):
            calls["whole_corpus"] += 1
            return {}

    proc = FacetsProcessor(
        extractor=FakeExtractor(), model="m1", repo_factory=lambda: CountingRepo()
    )
    proc.process_session(_write_session(tmp_path), "alice", "s.jsonl", None, user_id="u1")

    assert calls["per_row"] == 1
    assert calls["whole_corpus"] == 0, "the analyst driver re-read the whole corpus"


def test_inside_a_tick_the_call_gets_what_is_left_of_it(tmp_path):
    """Devin Review on #2700: a fixed 120s cap let the last session of a
    150s tick run two minutes past it. Inside a budgeted tick the call gets
    min(cap, remaining)."""
    import time

    from services.session_pipeline.contract import TICK_DEADLINE

    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    token = TICK_DEADLINE.set(time.monotonic() + 90.0)
    try:
        proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)
    finally:
        TICK_DEADLINE.reset(token)
    assert len(extractor.timeouts) == 1
    assert 85.0 < extractor.timeouts[0] <= 90.0, extractor.timeouts


def test_a_nearly_spent_tick_does_not_start_the_call(tmp_path):
    """Below the floor the LLM is not even asked: the raise leaves the session
    unprocessed for the next tick instead of paying for a call that cannot
    finish."""
    import time

    from connectors.llm.exceptions import LLMTimeoutError
    from services.session_pipeline.contract import TICK_DEADLINE

    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    token = TICK_DEADLINE.set(time.monotonic() + 20.0)
    try:
        with pytest.raises(LLMTimeoutError, match="retried next tick"):
            proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)
    finally:
        TICK_DEADLINE.reset(token)
    assert extractor.calls == 0
    assert repo.rows == {}


def test_run_processor_hands_the_tick_deadline_to_the_processor(tmp_path, monkeypatch):
    """The runner sets TICK_DEADLINE around every process_session call when
    it has a time budget, and clears it again afterwards."""
    import time

    from services.session_pipeline.contract import TICK_DEADLINE, ProcessorResult
    from services.session_pipeline.runner import run_processor

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    session_dir = tmp_path / "user_sessions"
    (session_dir / "alice").mkdir(parents=True)
    (session_dir / "alice" / "one.jsonl").write_text(_write_session(tmp_path).read_text())

    seen: list[float | None] = []

    class Recorder:
        name = "recorder"

        def process_session(self, session_path, username, session_key, conn, **kwargs):
            seen.append(TICK_DEADLINE.get())
            return ProcessorResult(items_count=0)

    from src.db import get_system_db

    conn = get_system_db()
    t0 = time.monotonic()
    stats = run_processor(conn, Recorder(), session_data_dir=session_dir, time_budget_seconds=30.0)
    assert stats["processed"] == 1, stats
    assert len(seen) == 1 and seen[0] is not None
    assert t0 + 25.0 < seen[0] <= t0 + 30.0 + 1.0
    assert TICK_DEADLINE.get() is None, "the deadline must not leak past the call"


def _cached_session(tmp_path, monkeypatch, mod):
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    path = _write_session(tmp_path)
    end = mod.record_from_turns(mod.parse_jsonl(path), thread_id="s1", user_id=None).conversation_end
    return path, end, FakeRepo(cache={"s1": (end, SIGNALS_PROMPT_VERSION)})


def test_an_incomplete_capture_leaves_the_session_for_the_next_tick(tmp_path, monkeypatch):
    import services.session_processors.facets as mod

    repo = FakeRepo()
    monkeypatch.setattr(mod, "capture_memory_signals", lambda *a, **kw: mod.CaptureStatus.PENDING)
    proc = FacetsProcessor(extractor=FakeExtractor(), model="m1", repo_factory=lambda: repo)
    with pytest.raises(mod.MemoryCaptureIncomplete):
        proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)
    assert ("analyst", "s1") in repo.rows


def test_a_cached_session_with_a_pending_capture_is_retried_without_re_extraction(tmp_path, monkeypatch):
    import services.session_processors.facets as mod

    path, end, repo = _cached_session(tmp_path, monkeypatch, mod)
    refs = [{"kind": "user_taught", "subject": "revenue", "turn_ids": [0]}]
    monkeypatch.setattr(mod, "pending_captures", lambda source, ids: {"s1": (end, refs)})
    retried = []
    monkeypatch.setattr(
        mod, "retry_capture", lambda record, stored, *a, **kw: retried.append(stored) or mod.CaptureStatus.STORED
    )
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo, knowledge_signals=True)
    assert proc.process_session(path, "alice", "sess.jsonl", conn=None) == ProcessorResult(items_count=0)
    assert retried == [refs]
    assert repo.rows == {}


def test_a_retry_still_incomplete_keeps_the_session_unprocessed(tmp_path, monkeypatch):
    import services.session_processors.facets as mod

    path, end, repo = _cached_session(tmp_path, monkeypatch, mod)
    monkeypatch.setattr(mod, "pending_captures", lambda source, ids: {"s1": (end, [])})
    monkeypatch.setattr(mod, "retry_capture", lambda *a, **kw: mod.CaptureStatus.PENDING)
    proc = FacetsProcessor(extractor=FakeExtractor(), model="m1", repo_factory=lambda: repo, knowledge_signals=True)
    with pytest.raises(mod.MemoryCaptureIncomplete):
        proc.process_session(path, "alice", "sess.jsonl", conn=None)


def test_the_processor_version_follows_the_memory_switch():
    from src.session_analysis.record import PROMPT_VERSION, SIGNALS_PROMPT_VERSION

    base = FacetsProcessor(extractor=FakeExtractor(), model="m1", repo_factory=FakeRepo)
    signals = FacetsProcessor(extractor=FakeExtractor(), model="m1", repo_factory=FakeRepo, knowledge_signals=True)
    assert base.version == PROMPT_VERSION
    assert signals.version == SIGNALS_PROMPT_VERSION
    assert FacetsProcessor.accepts_newer_versions is True


def test_a_base_version_row_is_re_extracted_once_memory_is_on(tmp_path, monkeypatch):
    import services.session_processors.facets as mod
    from src.session_analysis.record import PROMPT_VERSION, SIGNALS_PROMPT_VERSION

    path = _write_session(tmp_path)
    end = mod.record_from_turns(mod.parse_jsonl(path), thread_id="s1", user_id=None).conversation_end
    repo = FakeRepo(cache={"s1": (end, PROMPT_VERSION)})
    monkeypatch.setattr(mod, "capture_memory_signals", lambda *a, **kw: None)
    proc = FacetsProcessor(extractor=FakeExtractor(), model="m1", repo_factory=lambda: repo, knowledge_signals=True)
    assert proc.process_session(path, "alice", "sess.jsonl", conn=None) == ProcessorResult(items_count=1)
    assert repo.rows[("analyst", "s1")]["prompt_version"] == SIGNALS_PROMPT_VERSION


def test_the_rebuild_fingerprint_moves_with_the_memory_switch(monkeypatch):
    import app.instance_config as instance_config
    import services.session_processors.facets as mod

    monkeypatch.setattr(
        instance_config,
        "get_session_analysis_config",
        lambda: {"model": "m1", "corpora": ("analyst",), "max_conversations_per_run": 5},
    )
    monkeypatch.setattr(instance_config, "get_memory_config", lambda: None)
    off = mod.facets_config_fingerprint()
    monkeypatch.setattr(instance_config, "get_memory_config", lambda: {"enabled": True})
    assert mod.facets_config_fingerprint() != off
