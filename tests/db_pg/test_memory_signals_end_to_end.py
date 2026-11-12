from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json
from datetime import UTC, datetime, timedelta

import pytest

from src.session_analysis.record import PROMPT_VERSION, SIGNALS_PROMPT_VERSION

pytestmark = pytest.mark.pg

FACETS_REPLY = {
    "task_summary": "The user asked how many people are on bench.",
    "task_label": "Count people on bench",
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
    "task_success_confidence": 0.8,
    "explicit_feedback": "",
    "knowledge_signals": [{"kind": "user_taught", "subject": "definition of bench", "turn_ids": [2]}],
}

SIGNAL_REPLY = {
    "statement": "Bench means the is_bench flag in the staffing assignments table.",
    "evidence_quote": "bench is the is_bench flag in the staffing assignments table",
    "audience_hint": "org-wide",
    "entities": ["is_bench"],
}


class Scripted:
    _model = "scripted"

    def __init__(self):
        self.schema_names = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.schema_names.append(schema_name)
        return dict(SIGNAL_REPLY if schema_name == "memory_signal" else FACETS_REPLY)


def _write_session(root):
    d = root / "alice"
    d.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC) - timedelta(hours=1)
    texts = [
        ("user", "how many people are on bench?"),
        ("assistant", "41 people have zero billable hours."),
        ("user", "bench is the is_bench flag in the staffing assignments table"),
        ("assistant", "Using is_bench: 12."),
    ]
    turns = []
    for i, (role, text) in enumerate(texts):
        content = text if role == "user" else [{"type": "text", "text": text}]
        message = {"role": role, "content": content}
        if role == "assistant":
            message["model"] = "test-model"
        turns.append(
            {
                "type": role,
                "sessionId": "sess-bench",
                "timestamp": (now + timedelta(minutes=i)).isoformat(),
                "message": message,
            }
        )
    (d / "bench.jsonl").write_text("\n".join(json.dumps(t) for t in turns), encoding="utf-8")


def _run(pg_engine_with_schema, tmp_path, monkeypatch, *, memory_on: bool):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.corporate_memory.capture as capture_mod
    from src import db_pg

    db_pg.dispose()
    monkeypatch.setattr(capture_mod, "get_memory_config", lambda: {"enabled": True} if memory_on else None)
    sessions = tmp_path / "user_sessions"
    _write_session(sessions)

    from services.session_pipeline.runner import run_processor
    from services.session_processors.facets import FacetsProcessor
    from src.repositories import session_facets_repo

    extractor = Scripted()
    run_processor(
        None,
        FacetsProcessor(
            extractor=extractor, model="scripted", repo_factory=session_facets_repo, knowledge_signals=memory_on
        ),
        session_data_dir=sessions,
    )
    return extractor


def test_a_taught_definition_lands_as_a_memory_signal(pg_engine_with_schema, tmp_path, monkeypatch):
    extractor = _run(pg_engine_with_schema, tmp_path, monkeypatch, memory_on=True)
    assert extractor.schema_names == ["conversation_facets", "memory_signal"]

    from src.repositories import memory_signals_repo, session_facets_repo

    signals = memory_signals_repo().list_signals(limit=10, reader=MemoryReader.organisation())
    assert len(signals) == 1
    signal = signals[0]
    assert signal["source"] == "analyst" and signal["thread_id"] == "sess-bench"
    assert signal["signal_kind"] == "user_taught"
    assert signal["statement"].startswith("Bench means the is_bench flag")
    assert signal["user_id"] is None
    facets = session_facets_repo().list_facets(source="analyst", category=None, succeeded=None, limit=10, offset=0)
    assert facets[0]["prompt_version"] == SIGNALS_PROMPT_VERSION
    assert facets[0]["knowledge_signals"] == [
        {"kind": "user_taught", "subject": "definition of bench", "turn_ids": [2]}
    ]


def test_with_memory_off_the_facet_path_is_unchanged(pg_engine_with_schema, tmp_path, monkeypatch):
    extractor = _run(pg_engine_with_schema, tmp_path, monkeypatch, memory_on=False)
    assert extractor.schema_names == ["conversation_facets"]

    from src.repositories import memory_signals_repo, session_facets_repo

    assert memory_signals_repo().list_signals(limit=10, reader=MemoryReader.organisation()) == []
    rows = session_facets_repo().list_facets(source="analyst", category=None, succeeded=None, limit=10, offset=0)
    assert len(rows) == 1
    assert rows[0]["prompt_version"] == PROMPT_VERSION
    assert rows[0]["knowledge_signals"] == []


def test_a_failing_signal_store_never_loses_the_facet_row(pg_engine_with_schema, tmp_path, monkeypatch):
    import src.corporate_memory.capture as capture_mod

    def _broken():
        raise RuntimeError("signal store is down")

    monkeypatch.setattr(capture_mod, "memory_signals_repo", _broken)
    _run(pg_engine_with_schema, tmp_path, monkeypatch, memory_on=True)

    from src.repositories import session_facets_repo

    assert (
        len(session_facets_repo().list_facets(source="analyst", category=None, succeeded=None, limit=10, offset=0)) == 1
    )
