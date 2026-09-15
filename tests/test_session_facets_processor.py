import json
from pathlib import Path

import pytest
from services.session_processors.facets import FacetsProcessor, record_from_turns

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
    "estimated_satisfaction": 5,
    "user_sentiment": "positive",
    "task_success_confidence": 0.9,
    "explicit_feedback": "",
}


class FakeExtractor:
    def __init__(self):
        self.calls = 0

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None):
        self.calls += 1
        return dict(_LLM_PAYLOAD)


class FakeRepo:
    def __init__(self, cache=None):
        self.rows = {}
        self.cache = cache or {}

    def get_cache_keys(self, source):
        return dict(self.cache)

    def upsert(self, row):
        self.rows[(row["source"], row["thread_id"])] = row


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


def test_record_from_turns_builds_the_contract():
    turns = [
        {"type": "user", "message": {"role": "user", "content": "hi"}},
        {"type": "assistant", "message": {"role": "assistant", "content": "hello."}},
    ]
    rec = record_from_turns(turns, thread_id="s1")
    assert rec.source == "analyst"
    assert rec.thread_id == "s1"
    assert rec.message_count == 2
    assert rec.messages[-1].role == "assistant"
    # The analyst corpus has no thumbs — always None, never a guessed 0.
    assert rec.explicit_feedback_rating is None


def test_processes_a_session_and_upserts(tmp_path):
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    result = proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)
    assert result.items_count == 1
    assert extractor.calls == 1
    row = repo.rows[("analyst", "s1")]
    assert row["task_category"] == "data-analysis"
    assert row["task_succeeded"] is True


def test_skips_when_conversation_end_is_unchanged(tmp_path):
    path = _write_session(tmp_path)
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    proc.process_session(path, "alice", "sess.jsonl", conn=None)
    assert extractor.calls == 1

    # Second pass with the cache primed from the first — must not re-call.
    stored = repo.rows[("analyst", "s1")]
    repo.cache = {"s1": stored["conversation_end"]}
    result = proc.process_session(path, "alice", "sess.jsonl", conn=None)
    assert extractor.calls == 1
    assert result.items_count == 0


def test_reprocesses_when_conversation_end_moved(tmp_path):
    path = _write_session(tmp_path)
    repo = FakeRepo(cache={"s1": None})
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    proc.process_session(path, "alice", "sess.jsonl", conn=None)
    assert extractor.calls == 1


def test_empty_session_is_a_no_op(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_text("", encoding="utf-8")
    repo = FakeRepo()
    extractor = FakeExtractor()
    proc = FacetsProcessor(extractor=extractor, model="m1", repo_factory=lambda: repo)
    result = proc.process_session(path, "alice", "empty.jsonl", conn=None)
    assert result.items_count == 0
    assert extractor.calls == 0


def test_llm_failure_raises_so_the_runner_retries(tmp_path):
    class Boom:
        def extract_json(self, **kwargs):
            from connectors.llm.exceptions import LLMError

            raise LLMError("nope")

    proc = FacetsProcessor(extractor=Boom(), model="m1", repo_factory=FakeRepo)
    with pytest.raises(Exception):
        proc.process_session(_write_session(tmp_path), "alice", "sess.jsonl", conn=None)


def test_processor_declares_name_cadence_and_version():
    proc = FacetsProcessor(extractor=FakeExtractor(), model="m1", repo_factory=FakeRepo)
    assert proc.name == "facets"
    assert proc.cadence_minutes > 0
    assert isinstance(proc.version, int)
