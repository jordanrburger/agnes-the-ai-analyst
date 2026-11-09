"""End-to-end: both facet drivers against a REAL Postgres and the real app.

Every other test for this feature stubs a seam. This one does not stub the
repository, the database, the scheduler's job rows, the API, or the page — it
stubs exactly one thing, the LLM, because that is the only component that
costs money and is nondeterministic.

That boundary is chosen deliberately. Both of the severe defects this feature
shipped with lived in the wiring BETWEEN components and were invisible to
unit tests with fakes:

* ``FacetsProcessor.process_session`` lacked ``**kwargs``, so the runner's
  ``user_id`` keyword raised TypeError before a single turn was parsed. The
  analyst driver had never produced a row.
* The analyst driver also picked up the runner's own ``chat-*.jsonl``
  exports, so a chat conversation was extracted twice — once per corpus —
  double-billing the LLM and double-counting it in every aggregate.

Neither is reachable from a test that calls ``process_session`` directly.
Both are caught here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.pg

_LLM_REPLY = {
    "task_summary": "The user asked for a revenue breakdown by region.",
    "task_label": "Break down revenue by region",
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


class ScriptedExtractor:
    """The one stubbed component. Counts calls so double-extraction shows up."""

    _model = "scripted-test-model"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls.append(prompt)
        return dict(_LLM_REPLY)


def _write_analyst_session(root, user_dir: str, name: str, session_id: str) -> None:
    d = root / user_dir
    d.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC) - timedelta(hours=1)
    turns = [
        {
            "type": "user",
            "sessionId": session_id,
            "timestamp": now.isoformat(),
            "message": {"role": "user", "content": "break down revenue by region"},
        },
        # A non-conversational event: must not become a Message.
        {"type": "progress", "sessionId": session_id, "timestamp": now.isoformat()},
        {
            "type": "assistant",
            "sessionId": session_id,
            "timestamp": (now + timedelta(minutes=1)).isoformat(),
            "message": {
                "role": "assistant",
                "model": "test-model",
                "content": [{"type": "text", "text": "Here is the breakdown."}],
            },
        },
    ]
    (d / name).write_text("\n".join(json.dumps(t) for t in turns), encoding="utf-8")


def test_the_analyst_driver_produces_rows_through_the_real_runner(
    pg_engine_with_schema, tmp_path, monkeypatch
):
    """The whole analyst path: runner -> processor -> real Postgres row.

    Goes through ``run_processor``, not ``process_session``, because the
    runner is what passes ``user_id`` — the keyword that silently broke this
    driver entirely.
    """
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db_pg as db_pg

    db_pg.dispose()

    sessions = tmp_path / "user_sessions"
    monkeypatch.setenv("SESSION_DATA_DIR", str(sessions))
    _write_analyst_session(sessions, "alice", "real-work.jsonl", "sess-analyst-1")

    from services.session_pipeline.runner import run_processor
    from services.session_processors.facets import FacetsProcessor
    from services.session_processors.usage import UsageProcessor
    from src.repositories import session_facets_repo, users_repo

    users_repo().create(id="alice", email="alice@test.com", name="Alice")

    extractor = ScriptedExtractor()
    proc = FacetsProcessor(
        extractor=extractor, model="scripted-test-model", repo_factory=session_facets_repo
    )

    run_processor(None, proc, session_data_dir=sessions)

    rows = session_facets_repo().list_facets(
        source="analyst", category=None, succeeded=None, limit=10, offset=0
    )
    assert len(rows) == 1, f"the analyst driver produced no row: {rows}"
    row = rows[0]
    assert row["thread_id"] == "sess-analyst-1"
    assert row["task_category"] == "data-analysis"
    assert row["task_succeeded"] is True
    # The progress event must not have become a message.
    assert row["message_count"] == 2
    assert row["last_message_role"] == "assistant"
    # Provenance names the model that actually ran.
    assert row["model"] == "scripted-test-model"
    assert extractor.calls, "the LLM was never reached"
    assert row["user_id"] == "alice"

    from app.api.admin_session_analysis import _locate_analyst_record

    run_processor(None, UsageProcessor(), session_data_dir=sessions)
    relocated = _locate_analyst_record("sess-analyst-1")
    assert relocated is not None
    assert relocated.user_id == "alice"


def test_an_exported_chat_session_is_not_also_analysed_as_analyst(
    pg_engine_with_schema, tmp_path, monkeypatch
):
    """The double-extraction bug, end to end.

    An exported chat file sits in the same directory the runner scans. If the
    analyst driver claims it, the instance pays twice and every aggregate
    counts the conversation twice — the two rows do not collide because the
    key is (source, thread_id).
    """
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db_pg as db_pg

    db_pg.dispose()

    sessions = tmp_path / "user_sessions"
    # Exactly what `_sweep_chat_session_exports` writes: named after the chat
    # id, with that same id as every turn's sessionId.
    _write_analyst_session(sessions, "u1", "chat-cs_abc123.jsonl", "cs_abc123")
    # And a genuine analyst upload that merely looks like one.
    _write_analyst_session(sessions, "u1", "chat-quarterly-review.jsonl", "sess-real")

    from services.session_pipeline.runner import run_processor
    from services.session_processors.facets import FacetsProcessor
    from src.repositories import session_facets_repo

    extractor = ScriptedExtractor()
    proc = FacetsProcessor(
        extractor=extractor, model="scripted-test-model", repo_factory=session_facets_repo
    )
    run_processor(None, proc, session_data_dir=sessions)

    ids = {
        r["thread_id"]
        for r in session_facets_repo().list_facets(
            source="analyst", category=None, succeeded=None, limit=10, offset=0
        )
    }
    assert "cs_abc123" not in ids, "an exported chat session was analysed as an analyst session"
    assert "sess-real" in ids, "a genuine upload named chat-* was silently dropped"
    assert len(extractor.calls) == 1, f"expected one LLM call, got {len(extractor.calls)}"


def test_the_incremental_cache_skips_an_unchanged_session_on_the_next_tick(
    pg_engine_with_schema, tmp_path, monkeypatch
):
    """What makes daily reruns cheap — verified against a real row, not a fake."""
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db_pg as db_pg

    db_pg.dispose()

    sessions = tmp_path / "user_sessions"
    _write_analyst_session(sessions, "alice", "work.jsonl", "sess-cache")

    from services.session_pipeline.runner import run_processor
    from services.session_processors.facets import FacetsProcessor
    from src.repositories import session_facets_repo, session_processor_state_repo

    extractor = ScriptedExtractor()
    proc = FacetsProcessor(
        extractor=extractor, model="scripted-test-model", repo_factory=session_facets_repo
    )

    run_processor(None, proc, session_data_dir=sessions)
    assert len(extractor.calls) == 1

    # Clear the framework's own file-hash state so the CONVERSATION cache is
    # what has to do the work — otherwise this would pass for the wrong reason.
    session_processor_state_repo().delete_for_processors(["facets"])

    run_processor(None, proc, session_data_dir=sessions)
    assert len(extractor.calls) == 1, "an unchanged conversation was re-sent to the LLM"


def test_the_admin_api_reports_the_aggregate_over_real_rows(
    pg_engine_with_schema, tmp_path, monkeypatch
):
    """Storage -> repo -> API, against real Postgres."""
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db_pg as db_pg

    db_pg.dispose()

    sessions = tmp_path / "user_sessions"
    _write_analyst_session(sessions, "alice", "a.jsonl", "sess-a")
    _write_analyst_session(sessions, "bob", "b.jsonl", "sess-b")

    from services.session_pipeline.runner import run_processor
    from services.session_processors.facets import FacetsProcessor
    from src.repositories import session_facets_repo

    proc = FacetsProcessor(
        extractor=ScriptedExtractor(),
        model="scripted-test-model",
        repo_factory=session_facets_repo,
    )
    run_processor(None, proc, session_data_dir=sessions)

    summary = session_facets_repo().summary(since=None, source=None)
    assert summary["total"] == 2
    assert summary["succeeded"] == 2
    assert [(c["category_id"], c["total"]) for c in summary["by_category"]] == [(None, 2)]
    by_source = {s["source"]: s["total"] for s in summary["by_source"]}
    assert by_source == {"analyst": 2}


def _seed_settled_chat(engine, email: str, surface, agent_id: str | None = None) -> str:
    import sqlalchemy as sa

    from src.repositories import chat_message_repo, chat_session_repo

    an_hour_ago = datetime.now(UTC) - timedelta(hours=1)
    s = chat_session_repo().create_session(user_email=email, surface=surface, agent_id=agent_id)
    chat_message_repo().append_message(session_id=s.id, role="user", content="break down revenue by region")
    chat_message_repo().append_message(
        session_id=s.id, role="assistant", content="Here it is, by region.", model="scripted-test-model"
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_messages SET created_at = :ts WHERE session_id = :id"),
            {"ts": an_hour_ago, "id": s.id},
        )
        conn.execute(
            sa.text("UPDATE chat_sessions SET last_message_at = :ts WHERE id = :id"),
            {"ts": an_hour_ago, "id": s.id},
        )
    return s.id


def _run_chat_driver(monkeypatch):
    import app.worker.kinds_session_facets as mod
    import connectors.llm as llm_mod

    monkeypatch.setattr(
        mod,
        "get_session_analysis_config",
        lambda: {
            "model": "scripted-test-model",
            "corpora": ("chat",),
            "max_conversations_per_run": 50,
            "max_concurrent": 2,
        },
    )
    extractor = ScriptedExtractor()
    monkeypatch.setattr(llm_mod, "create_routed_extractor", lambda *_a, **_k: extractor)
    return mod.run_session_facets({}), extractor


def test_the_chat_driver_never_sees_a_system_identity_session(pg_engine_with_schema, tmp_path, monkeypatch):
    """The chat corpus, end to end against real Postgres. The semantic
    drafter's headless auto-draft turn sits in ``chat_sessions`` like
    anyone's conversation; the driver must extract the person's and never
    even fetch the drafter's -- no row, no paid LLM call. The exclusion is
    ``list_completed_between``'s, so the page the driver advances its
    watermark from is formed without the plumbing in the first place.
    """
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()

    from app.auth.system_users import SEMANTIC_DRAFTER_USER_EMAIL, ensure_semantic_drafter_user
    from app.chat.types import Surface
    from src.repositories import users_repo

    ensure_semantic_drafter_user()
    users_repo().create(id="alice-1", email="alice@test.com", name="Alice")

    drafter_id = _seed_settled_chat(pg_engine_with_schema, SEMANTIC_DRAFTER_USER_EMAIL, Surface.API)
    person_id = _seed_settled_chat(pg_engine_with_schema, "alice@test.com", Surface.WEB)

    result, extractor = _run_chat_driver(monkeypatch)

    assert result["processed"] == 1, result
    from src.repositories import session_facets_repo

    ids = {
        r["thread_id"]
        for r in session_facets_repo().list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    }
    assert ids == {person_id}, ids
    assert drafter_id not in ids
    assert len(extractor.calls) == 1, f"expected one LLM call, got {len(extractor.calls)}"


def test_a_chat_stores_its_owner_and_the_agent_profile_that_drove_it(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()

    from app.chat.types import Surface
    from src.repositories import session_facets_repo, users_repo

    users_repo().create(id="alice-1", email="alice@test.com", name="Alice")
    agent_chat = _seed_settled_chat(pg_engine_with_schema, "alice@test.com", Surface.API, agent_id="agent-sales")
    plain_chat = _seed_settled_chat(pg_engine_with_schema, "alice@test.com", Surface.WEB)

    result, _extractor = _run_chat_driver(monkeypatch)
    assert result["processed"] == 2, result

    repo = session_facets_repo()
    stored = {
        r["thread_id"]: (r["user_id"], r["agent_id"])
        for r in repo.list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    }
    assert stored == {agent_chat: ("alice-1", "agent-sales"), plain_chat: ("alice-1", None)}

    filtered = repo.list_facets(
        source="chat", category=None, succeeded=None, limit=10, offset=0, agent_id="agent-sales"
    )
    assert [r["thread_id"] for r in filtered] == [agent_chat]
    assert repo.count_facets(source="chat", category=None, succeeded=None, agent_id="agent-unknown") == 0


def _seed_run(engine, session_id: str, status: str, error_code: str | None = None) -> None:
    import sqlalchemy as sa

    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_runs (id, agent_id, owner_user_id, trigger_kind, prompt, session_id, status, "
                "error_code, started_at) VALUES (:id, 'agent-sales', 'alice-1', 'chat', 'p', :session, :status, "
                ":error_code, now())"
            ),
            {"id": f"run-{session_id}", "session": session_id, "status": status, "error_code": error_code},
        )


def test_a_recorded_stop_decides_the_verdict_and_unknown_leaves_it(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()

    import app.worker.kinds_session_facets as mod
    from app.chat.types import Surface
    from src.repositories import session_facets_repo, users_repo

    monkeypatch.setattr(mod, "switch_value", lambda name: name == "session_analysis_run_end")
    users_repo().create(id="alice-1", email="alice@test.com", name="Alice")
    stopped = _seed_settled_chat(pg_engine_with_schema, "alice@test.com", Surface.WEB)
    unknown = _seed_settled_chat(pg_engine_with_schema, "alice@test.com", Surface.WEB)
    _seed_run(pg_engine_with_schema, stopped, "failed", "wait_exhausted")
    _seed_run(pg_engine_with_schema, unknown, "succeeded")

    result, _extractor = _run_chat_driver(monkeypatch)
    assert result["processed"] == 2, result

    rows = {
        r["thread_id"]: r
        for r in session_facets_repo().list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    }
    assert rows[stopped]["task_succeeded"] is False
    assert rows[stopped]["success_signal_source"] == "run_end"
    assert rows[stopped]["failure_type"] == "abrupt_termination"
    assert rows[unknown]["task_succeeded"] is True
    assert rows[unknown]["success_signal_source"] == "llm_verdict"


def _seed_replyless_chat(engine, email: str, kind: str) -> str:
    import sqlalchemy as sa

    from app.chat.types import Surface
    from src.repositories import chat_message_repo

    session_id = _seed_settled_chat(engine, email, Surface.WEB)
    an_hour_ago = datetime.now(UTC) - timedelta(hours=1)
    message = chat_message_repo().append_message(
        session_id=session_id,
        role="assistant",
        content="",
        turn_id="last-turn",
        parts=[{"type": "tool", "tool": "query", "args": {}, "result": "ok", "is_error": False}],
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_messages SET created_at = :ts WHERE id = :id"),
            {"ts": an_hour_ago + timedelta(minutes=1), "id": message.id},
        )
        conn.execute(
            sa.text("UPDATE chat_sessions SET last_message_at = :ts WHERE id = :id"),
            {"ts": an_hour_ago + timedelta(minutes=1), "id": session_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO agent_runs (id, agent_id, owner_user_id, trigger_kind, prompt, session_id, status, "
                "started_at) VALUES (:id, 'agent-sales', 'alice-1', :kind, 'p', :session, 'succeeded', now())"
            ),
            {"id": f"run-{session_id}", "kind": kind, "session": session_id},
        )
    return session_id


def test_a_replyless_chat_is_an_abrupt_ending_unless_nobody_was_asking(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()

    from src.repositories import session_facets_repo, users_repo

    users_repo().create(id="alice-1", email="alice@test.com", name="Alice")
    asked = _seed_replyless_chat(pg_engine_with_schema, "alice@test.com", "chat")
    scheduled = _seed_replyless_chat(pg_engine_with_schema, "alice@test.com", "schedule")

    result, _extractor = _run_chat_driver(monkeypatch)
    assert result["processed"] == 2, result

    rows = {
        r["thread_id"]: r
        for r in session_facets_repo().list_facets(source="chat", category=None, succeeded=None, limit=10, offset=0)
    }
    assert rows[asked]["task_succeeded"] is False
    assert rows[asked]["success_signal_source"] == "abrupt_termination"
    assert rows[scheduled]["task_succeeded"] is True
    assert rows[scheduled]["success_signal_source"] == "llm_verdict"
