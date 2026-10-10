from __future__ import annotations

import pytest
import sqlalchemy as sa

from app.chat.config import ChatConfig

pytestmark = pytest.mark.pg


@pytest.fixture
def notes(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.corporate_memory import explicit_capture

    queued = []
    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: True)
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: queued.append(1) or True)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_memories (id, agent_id, owner_user_id, content, source_session_id, status, "
                "source_turn_id) VALUES ('n1', 'a1', 'u1', 'Our fiscal year starts in July.', 's1', 'pending', 't1')"
            )
        )
    return pg_engine_with_schema, queued


def _note(engine):
    with engine.connect() as conn:
        return dict(conn.execute(sa.text("SELECT * FROM agent_memories WHERE id = 'n1'")).first()._mapping)


def test_suggesting_writes_one_confirmed_signal_and_queues_a_run(notes):
    from src.corporate_memory.explicit_capture import suggest_memory_note

    engine, queued = notes
    signal = suggest_memory_note(note=_note(engine), user_id="u1", content=None, cfg=ChatConfig())
    assert signal["confirmed_by_user"] is True and signal["thread_id"] == "s1"
    assert _note(engine)["status"] == "suggested"
    assert queued == [1]


def test_suggesting_a_note_that_is_no_longer_pending_is_a_conflict(notes):
    from src.corporate_memory.explicit_capture import SuggestRefused, suggest_memory_note

    engine, _ = notes
    note = _note(engine)
    suggest_memory_note(note=note, user_id="u1", content=None, cfg=ChatConfig())
    with pytest.raises(SuggestRefused) as exc:
        suggest_memory_note(note=note, user_id="u1", content=None, cfg=ChatConfig())
    assert (exc.value.status_code, exc.value.code) == (409, "memory_not_pending")


def test_suggesting_is_unavailable_with_corporate_memory_off(notes, monkeypatch):
    from src.corporate_memory import explicit_capture

    engine, _ = notes
    monkeypatch.setattr(explicit_capture, "organization_capture_available", lambda: False)
    with pytest.raises(explicit_capture.SuggestRefused) as exc:
        explicit_capture.suggest_memory_note(note=_note(engine), user_id="u1", content=None, cfg=ChatConfig())
    assert (exc.value.status_code, exc.value.code) == (501, "organization_scope_unavailable")
    assert _note(engine)["status"] == "pending"


@pytest.mark.parametrize("column", ["origin = 'observed', reason = 'seen in a query'", "replaces_id = 'n0'"])
def test_an_observed_or_replacing_note_cannot_be_suggested(notes, column):
    from src.corporate_memory.explicit_capture import SuggestRefused, suggest_memory_note

    engine, queued = notes
    with engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE agent_memories SET {column} WHERE id = 'n1'"))
    with pytest.raises(SuggestRefused) as exc:
        suggest_memory_note(note=_note(engine), user_id="u1", content=None, cfg=ChatConfig())
    assert (exc.value.status_code, exc.value.code) == (400, "invalid_organization_note")
    assert _note(engine)["status"] == "pending"
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_signals")).scalar() == 0
    assert queued == []


def test_saving_for_me_writes_no_signal(notes):
    from src.repositories import agent_memories_repo

    engine, queued = notes
    agent_memories_repo().approve("n1")
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_signals")).scalar() == 0
    assert queued == []
