from __future__ import annotations

import json

from src.corporate_memory.scope import MemoryReader
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.session_analysis.record import SIGNALS_PROMPT_VERSION

pytestmark = pytest.mark.pg

FACETS = {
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
    "user_sentiment": "neutral",
    "task_success_confidence": 0.8,
    "explicit_feedback": "",
    "knowledge_signals": [
        {"kind": "user_taught", "subject": "bench", "turn_ids": [2]},
        {"kind": "user_stated_self", "subject": "prefers tables", "turn_ids": [0]},
    ],
}

TAUGHT = {
    "statement": "Bench means the is_bench flag in the staffing table.",
    "evidence_quote": "bench is the is_bench flag",
    "audience_hint": "org-wide",
    "entities": [],
}

MESSAGES = [
    {"role": "user", "content": "how many on bench?"},
    {"role": "assistant", "content": "41 with zero hours, and bench is the is_bench flag here."},
    {"role": "user", "content": "No - bench is the is_bench flag in staffing."},
    {"role": "assistant", "content": "Then 12."},
]

CONV = {
    "thread_id": "fc55",
    "source": "web",
    "conversation_start": "2026-09-09T02:00:00+00:00",
    "conversation_end": "2026-09-09T02:41:22+00:00",
    "turn_count": 2,
    "message_count": 4,
    "tool_call_count": 0,
    "total_prompt_tokens": 1,
    "total_completion_tokens": 1,
    "total_cost": 0.0,
    "primary_model": "m",
    "last_run_status": "ok",
    "has_error": False,
    "error_types": [],
    "messages_json": MESSAGES,
    "tool_calls_json": [],
    "feedback_json": [],
}

KEY = (datetime(2026, 9, 9, 3, tzinfo=UTC), "fc55")

CURRENT: dict = {}


class Scripted:
    model = "scripted"

    def __init__(self, signal_reply=TAUGHT):
        self.signal_reply = signal_reply
        self.signal_calls = 0
        self.facets = dict(FACETS)

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        if schema_name == "memory_signal":
            self.signal_calls += 1
            return dict(self.signal_reply)
        return dict(self.facets)


@pytest.fixture
def stack(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg
    from src.db_pg import Base

    db_pg.dispose()
    engine = db_pg.get_engine()
    Base.metadata.create_all(engine)

    import app.worker.kinds_session_facets as worker
    import connectors.llm as llm_mod
    from src.corporate_memory import capture

    monkeypatch.setattr(worker, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(capture, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(
        worker,
        "get_session_analysis_config",
        lambda: {"model": "m", "corpora": ("chat",), "max_conversations_per_run": 10, "max_concurrent": 2},
    )
    extractor = Scripted()
    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", lambda *_a, **_k: extractor)
    monkeypatch.setattr(worker, "build_memory_extractor", lambda: extractor)

    CURRENT.clear()
    CURRENT.update(conv=dict(CONV), key=KEY)

    def _page(*, since, cursor, limit):
        mark = worker.export_watermarks_repo().get(worker.walk_watermark_name(SIGNALS_PROMPT_VERSION))
        key = CURRENT["key"]
        return [] if mark is not None and tuple(mark) >= key else [(dict(CURRENT["conv"]), key)]

    monkeypatch.setattr(worker, "_iter_chat_conversations", _page)
    monkeypatch.setattr(worker, "_chat_records", lambda ids: [dict(CURRENT["conv"])] if "fc55" in ids else [])
    return worker, capture, engine, extractor


def _ledger(engine):
    with engine.connect() as conn:
        return [
            dict(r._mapping)
            for r in conn.execute(
                sa.text("SELECT thread_id, status, attempts, knowledge_signals FROM memory_signal_captures")
            )
        ]


def _stored_kinds(engine):
    with engine.connect() as conn:
        return [r.signal_kind for r in conn.execute(sa.text("SELECT signal_kind FROM memory_signals"))]


def test_a_capture_reached_after_the_tick_budget_is_retried_once_the_walk_has_moved_on(stack, monkeypatch):
    worker, capture, engine, extractor = stack
    monkeypatch.setattr(capture, "MIN_SIGNAL_CALL_SECONDS", 10_000.0)

    first = worker.run_session_facets({})

    assert first["processed"] == 1
    assert extractor.signal_calls == 0
    [row] = _ledger(engine)
    assert (row["status"], row["attempts"]) == ("pending", 0)
    assert worker.export_watermarks_repo().get(worker.walk_watermark_name(SIGNALS_PROMPT_VERSION)) is not None

    for _ in range(capture.MAX_CAPTURE_ATTEMPTS):
        worker.run_session_facets({})
    [row] = _ledger(engine)
    assert (row["status"], row["attempts"]) == ("pending", 0)
    assert extractor.signal_calls == 0

    monkeypatch.setattr(capture, "MIN_SIGNAL_CALL_SECONDS", 5.0)
    later = worker.run_session_facets({})

    assert later["processed"] == 0
    assert later["signals_recaptured"] == 1
    assert extractor.signal_calls == 1
    assert _stored_kinds(engine) == ["user_taught"]
    [row] = _ledger(engine)
    assert row["status"] == "complete"
    assert [ref["outcome"] for ref in row["knowledge_signals"]] == ["stored"]


def test_a_capture_that_failed_after_the_facets_were_stored_is_found_by_the_sweep(stack, monkeypatch):
    worker, capture, engine, extractor = stack
    real_capture = worker.capture_memory_signals

    def _down(*a, **kw):
        raise RuntimeError("signal store is down")

    monkeypatch.setattr(worker, "capture_memory_signals", _down)
    first = worker.run_session_facets({})

    assert first["processed"] == 1
    assert _ledger(engine) == []

    monkeypatch.setattr(worker, "capture_memory_signals", real_capture)
    monkeypatch.setattr(capture, "UNCAPTURED_GRACE", timedelta(0))
    later = worker.run_session_facets({})

    assert later["signals_recaptured"] == 1
    assert _stored_kinds(engine) == ["user_taught"]


def test_a_changed_conversation_whose_new_capture_failed_is_still_swept(stack, monkeypatch):
    worker, capture, engine, extractor = stack
    worker.run_session_facets({})
    assert _ledger(engine)[0]["status"] == "complete"

    CURRENT["conv"] = dict(
        CONV,
        conversation_end="2026-09-10T08:00:00+00:00",
        messages_json=MESSAGES + [{"role": "user", "content": "thanks"}],
    )
    CURRENT["key"] = (datetime(2026, 9, 10, 9, tzinfo=UTC), "fc55")
    real_capture = worker.capture_memory_signals

    def _down(*a, **kw):
        raise RuntimeError("signal store is down")

    monkeypatch.setattr(worker, "capture_memory_signals", _down)
    assert worker.run_session_facets({})["processed"] == 1
    monkeypatch.setattr(worker, "capture_memory_signals", real_capture)
    monkeypatch.setattr(capture, "UNCAPTURED_GRACE", timedelta(0))

    assert worker.run_session_facets({})["signals_recaptured"] == 1
    with engine.connect() as conn:
        ends = {r.conversation_end for r in conn.execute(sa.text("SELECT conversation_end FROM memory_signals"))}
    assert ends == {datetime(2026, 9, 10, 8, tzinfo=UTC)}


def _fail_signal_inserts(engine, sqlstate):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE OR REPLACE FUNCTION fail_signal_insert() RETURNS trigger LANGUAGE plpgsql AS "
                f"$$BEGIN RAISE EXCEPTION 'signal insert refused' USING ERRCODE = '{sqlstate}'; END$$"
            )
        )
        conn.execute(sa.text("DROP TRIGGER IF EXISTS fail_signal_insert ON memory_signals"))
        conn.execute(
            sa.text(
                "CREATE TRIGGER fail_signal_insert BEFORE INSERT ON memory_signals "
                "FOR EACH ROW EXECUTE FUNCTION fail_signal_insert()"
            )
        )


def test_a_deadlocked_store_stays_pending_without_spending_an_attempt(stack, monkeypatch):
    worker, capture, engine, extractor = stack
    _fail_signal_inserts(engine, "40P01")

    for _ in range(capture.MAX_CAPTURE_ATTEMPTS + 1):
        worker.run_session_facets({})

    [row] = _ledger(engine)
    assert (row["status"], row["attempts"]) == ("pending", 0)
    assert extractor.signal_calls == capture.MAX_CAPTURE_ATTEMPTS + 1

    _fail_signal_inserts(engine, "P0001")
    worker.run_session_facets({})

    [row] = _ledger(engine)
    assert (row["status"], row["attempts"]) == ("pending", 1)


def test_a_conversation_without_references_never_takes_a_sweep_slot(stack, monkeypatch):
    worker, capture, engine, extractor = stack
    extractor.facets = dict(FACETS, knowledge_signals=[])
    real_capture = worker.capture_memory_signals

    def _down(*a, **kw):
        raise RuntimeError("signal store is down")

    monkeypatch.setattr(worker, "capture_memory_signals", _down)
    worker.run_session_facets({})
    monkeypatch.setattr(worker, "capture_memory_signals", real_capture)
    monkeypatch.setattr(capture, "UNCAPTURED_GRACE", timedelta(0))

    assert capture.due_captures("chat", limit=20) == []
    assert worker.run_session_facets({})["signals_recaptured"] == 0
    assert extractor.signal_calls == 0


def test_a_signal_the_pass_rejects_is_recorded_with_its_reason(stack, monkeypatch):
    worker, capture, engine, extractor = stack
    extractor.signal_reply = dict(TAUGHT, evidence_quote="bench is the is_bench flag here")

    worker.run_session_facets({})

    assert extractor.signal_calls == 1
    assert _stored_kinds(engine) == []
    [row] = _ledger(engine)
    assert row["status"] == "complete"
    assert row["knowledge_signals"] == [
        {"kind": "user_taught", "subject": "bench", "turn_ids": [2], "outcome": "dropped:quote_not_in_user_turn"},
        {"kind": "user_stated_self", "turn_ids": [0], "outcome": "dropped:no_personal_owner"},
    ]

    from src.repositories import memory_signals_repo

    ref = {"kind": "user_taught", "subject": "s", "turn_ids": [0]}
    question = {"kind": "knowledge_missing", "subject": "q", "turn_ids": [0], "outcome": "stored"}
    note = {"kind": "user_stated_self", "turn_ids": [0], "outcome": "note:applied", "signal_id": "msig_1"}
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_signal_captures (source, thread_id, prompt_version, status, knowledge_signals) "
                f"VALUES ('chat', :thread, {SIGNALS_PROMPT_VERSION}, :status, CAST(:refs AS json))"
            ),
            [
                {"thread": "waiting", "status": "pending", "refs": json.dumps([ref, ref])},
                {"thread": "given-up", "status": "abandoned", "refs": json.dumps([ref])},
                {"thread": "before-outcomes", "status": "complete", "refs": json.dumps([ref])},
                {"thread": "asked", "status": "complete", "refs": json.dumps([question])},
                {"thread": "noted", "status": "complete", "refs": json.dumps([note])},
            ],
        )

    health = memory_signals_repo().capture_health(
        since=datetime.now(UTC) - timedelta(days=7), reader=MemoryReader.organisation()
    )
    assert health == {
        "refs": 8,
        "stored": 0,
        "questions": 1,
        "notes": 1,
        "dropped": {"no_personal_owner": 1, "quote_not_in_user_turn": 1},
        "pending": 2,
        "abandoned": 1,
        "untracked": 1,
        "pending_conversations": 1,
        "abandoned_conversations": 1,
    }
    buckets = ("stored", "questions", "notes", "pending", "abandoned", "untracked")
    assert health["refs"] == sum(health[key] for key in buckets) + sum(health["dropped"].values())


def test_a_conversation_read_at_the_personal_prompt_version_is_still_swept(stack, monkeypatch):
    worker, capture, engine, extractor = stack
    monkeypatch.setattr(worker, "_personal_capture_on", lambda: True)
    real_capture = worker.capture_memory_signals

    def _down(*a, **kw):
        raise RuntimeError("signal store is down")

    monkeypatch.setattr(worker, "capture_memory_signals", _down)
    assert worker.run_session_facets({})["processed"] == 1
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT prompt_version FROM session_facets")).scalar_one() == 6

    monkeypatch.setattr(worker, "capture_memory_signals", real_capture)
    monkeypatch.setattr(capture, "UNCAPTURED_GRACE", timedelta(0))

    assert worker.run_session_facets({})["signals_recaptured"] == 1
    assert _stored_kinds(engine) == ["user_taught"]
