from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture
def private_sessions(monkeypatch):
    from src.source_access import session_audience

    private = {"sess_private"}
    monkeypatch.setattr(session_audience, "is_private", lambda sid: sid in private)
    return private


def _sync_close(monkeypatch, chat_id):
    from app.api import agent_runtime as runtime
    from app.chat import agent_usage

    closed: list[dict] = []

    class FakeRepo:
        def close_run(self, run_id, status, **kw):
            closed.append(kw)
            return True

    monkeypatch.setattr(runtime, "agent_runs_repo", lambda: FakeRepo())
    monkeypatch.setattr(agent_usage, "cost_usd_for_session", lambda a, s: None)
    runtime._close_sync_run("run_1", {"id": "agent_1"}, {"answer": "rows: 42", "chat_id": chat_id}, {}, 200, {})
    return closed[0]


def _job_close(monkeypatch, session_id):
    from app.chat.agent_run_close import close_agent_run_for_job
    from src import repositories

    calls: list[dict] = []

    class FakeRepo:
        def close_by_job_id(self, job_id, status, **kw):
            calls.append(kw)
            return True

    monkeypatch.setattr(repositories, "agent_runs_repo", lambda: FakeRepo())
    close_agent_run_for_job(
        {"id": "job_1", "kind": "agent_response"},
        "completed",
        result={"answer": "rows: 42", "session_id": session_id},
    )
    return calls[0]


def _chat_close(monkeypatch, chat_id):
    from app.chat import manager as chat_manager

    closed: list[dict] = []
    monkeypatch.setattr(chat_manager, "close_chat_run", lambda run, **kw: closed.append(kw))
    monkeypatch.setattr(chat_manager, "chat_run_outcome", lambda frame, **kw: ("succeeded", None, None))
    live = SimpleNamespace(chat_id=chat_id, turn_error_kind=None, last_turn_outcome=None)
    chat_manager.ChatManager._close_agent_run(
        object.__new__(chat_manager.ChatManager), live, object(), {"content": "rows: 42"}, None, None
    )
    return closed[0]


@pytest.mark.parametrize("close", [_sync_close, _job_close, _chat_close])
def test_a_private_sessions_run_summary_is_withheld(private_sessions, monkeypatch, close):
    assert close(monkeypatch, "sess_private")["summary"] is None


@pytest.mark.parametrize("close", [_sync_close, _job_close, _chat_close])
def test_other_runs_keep_their_summary(private_sessions, monkeypatch, close):
    assert close(monkeypatch, "sess_open")["summary"] == "rows: 42"


def _unreadable_sessions(monkeypatch):
    def boom():
        raise RuntimeError("Postgres URL is unset")

    monkeypatch.setattr("src.repositories.chat_session_repo", boom)


@pytest.mark.parametrize("close", [_sync_close, _job_close, _chat_close])
def test_the_duckdb_backend_never_withholds_a_summary(monkeypatch, close):
    _unreadable_sessions(monkeypatch)
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    assert close(monkeypatch, "sess_any")["summary"] == "rows: 42"


@pytest.mark.parametrize("close", [_sync_close, _job_close, _chat_close])
def test_an_unreadable_session_on_postgres_withholds_the_summary(monkeypatch, close):
    _unreadable_sessions(monkeypatch)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)

    assert close(monkeypatch, "sess_any")["summary"] is None


def test_the_duckdb_chat_store_has_no_private_session(monkeypatch):
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from src.source_access.session_audience import is_private
    from tests._system_db import migrated_system_db

    monkeypatch.delenv("DATABASE_URL", raising=False)
    repo = ChatRepository(migrated_system_db())
    session = repo.create_session(user_email="u@x", surface=Surface.WEB)
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    assert is_private(session.id) is False
