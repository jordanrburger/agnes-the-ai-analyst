from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.pg_only


@pytest.fixture
def bench_user(pg_engine_at_head, monkeypatch, tmp_path):
    import app.api.kai as kai_mod
    from scripts.bench_memory.agnes import BenchUser
    from src import db_pg
    from src.repositories import agents_repo, users_repo

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    db_pg.dispose()
    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: True)
    users_repo().create(id="u1", email="bench-user-1@bench.invalid", name="bench")
    agent = agents_repo().get_or_create_default("u1")
    agents_repo().update(agent["id"], memory_write_mode="auto")
    return BenchUser(email="bench-user-1@bench.invalid", user_id="u1", agent_id=agent["id"], pat="unused")


def _note(user, note_id: str, content: str) -> None:
    from src.repositories import agent_memories_repo

    agent_memories_repo().create(
        id=note_id,
        agent_id=user.agent_id,
        owner_user_id=user.user_id,
        content=content,
        source_session_id=None,
        status="active",
        written_by_user_id=user.user_id,
    )


def test_b1_reads_the_notebook_a_new_conversation_receives(bench_user):
    from scripts.bench_memory import agnes

    _note(bench_user, "m1", "Caroline adopted a cat in May 2023.")
    before = agnes.note_ids(bench_user.agent_id)
    _note(bench_user, "m2", "Caroline moved to Lisbon.")

    notebook = agnes.read_notebook(bench_user)

    assert notebook.delivered_notes == notebook.active_notes == 2
    assert "Caroline adopted a cat" in notebook.text and "Caroline moved to Lisbon" in notebook.text
    assert "## Saving a note" in notebook.text and "## Proposing a note" not in notebook.text

    session_date = datetime(2023, 5, 8, 13, 56, tzinfo=UTC)
    assert agnes.backdate_notes(agnes.note_ids(bench_user.agent_id) - before, session_date) == 1
    from src.repositories import agent_memories_repo

    dates = {n["id"]: n["created_at"] for n in agent_memories_repo().list_active(bench_user.agent_id)}
    assert dates["m2"].astimezone(UTC) == session_date
    assert dates["m1"].year == datetime.now(UTC).year


def test_b1_stops_when_the_notebook_would_not_reach_the_model(bench_user, monkeypatch):
    import app.api.kai as kai_mod
    from scripts.bench_memory import agnes

    monkeypatch.setattr(kai_mod, "_chat_user_memory_available", lambda: False)

    with pytest.raises(agnes.NotebookNotDelivered):
        agnes.read_notebook(bench_user)
