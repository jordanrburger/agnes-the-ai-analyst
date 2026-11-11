from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.worker import kinds_session_failure_signatures as job

NOW = datetime.now(UTC).replace(microsecond=0)
UNPAIRED = "Denied by preToolUse hook: The tool call cannot be uniquely paired with its registered execution"


@pytest.fixture
def pg_app(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    monkeypatch.setattr(job, "get_session_analysis_config", lambda: {"enabled": True, "corpora": ("chat",)})
    monkeypatch.setattr(job, "get_public_url", lambda: "https://agnes.example.com")
    return pg_engine_at_head


def _conversation(answer: str, tool_result: str) -> str:
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    session = chat_session_repo().create_session(user_email="a@test.com", surface=Surface("web"))
    messages = chat_message_repo()
    messages.append_message(session_id=session.id, role="user", content="look it up", turn_id="t1")
    messages.append_message(
        session_id=session.id,
        role="assistant",
        content=answer,
        turn_id="t1",
        parts=[
            {"type": "tool", "tool": "unauthorized_tool", "args": {}, "result": tool_result, "is_error": True},
            {"type": "text", "text": answer},
        ],
    )
    return session.id


def _ended(thread_id: str) -> datetime | None:
    from app.worker.kinds_session_facets import _chat_records, record_from_conversation

    [conv] = _chat_records([thread_id])
    return record_from_conversation(conv).conversation_end


def _facet(thread_id: str, extracted_at: datetime, ended: datetime | None = None) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO session_facets (source, thread_id, extracted_at, conversation_end, model, prompt_version)"
                " VALUES ('chat', :t, :at, :ended, 'test', 1)"
            ),
            {"t": thread_id, "at": extracted_at, "ended": ended or extracted_at},
        )


def _signatures(thread_id: str):
    from src.repositories import session_facets_repo

    return session_facets_repo().get("chat", thread_id)["failure_signatures"]


def test_backfill_writes_codes_from_stored_tool_output_and_continues_from_its_ledger(pg_app):
    hit = _conversation("Open http://app:8000/chat/x to see it.", UNPAIRED)
    clean = _conversation("Here it is.", "42 rows")
    moved_on = _conversation("Open http://app:8000/chat/y to see it.", UNPAIRED)
    _facet(hit, NOW - timedelta(minutes=4), _ended(hit))
    _facet("chat_gone", NOW - timedelta(minutes=3))
    _facet(moved_on, NOW - timedelta(minutes=2), _ended(moved_on) - timedelta(hours=1))
    _facet(clean, NOW - timedelta(minutes=1), _ended(clean))

    first = job.run({"limit": 3})
    assert first["chat"] == {
        "checked": 1,
        "with_codes": 1,
        "without_tool_output": 0,
        "changed_since_extraction": 1,
        "conversation_gone": 1,
    }
    assert _signatures(hit) == {"unpaired_tool_call": ["unauthorized_tool"], "foreign_link_host": []}
    assert _signatures(moved_on) is None

    second = job.run({})
    assert second["chat"]["checked"] == 1
    assert _signatures(clean) == {}
    assert _signatures("chat_gone") is None
    assert second["coverage"]["chat"] == {"rows": 4, "checked": 2, "pending": 2}
    assert job.run({})["chat"]["checked"] == 0

    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE session_facets SET failure_signatures = CAST(:stale AS json) WHERE thread_id = :t"),
            {"stale": '{"claimed_no_tool": []}', "t": clean},
        )
    recomputed = job.run({"recompute": True})
    assert recomputed["mode"] == "recompute"
    assert recomputed["chat"]["checked"] == 2
    assert _signatures(clean) == {}
    assert _signatures(moved_on) is None
    assert job.run({})["chat"]["checked"] == 0
