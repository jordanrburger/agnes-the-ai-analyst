"""Cross-engine contract tests for the agent_memories repository."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_duckdb_repo(tmp_path):
    from src.db import _ensure_schema
    from src.duckdb_conn import _open_duckdb
    from src.repositories.agent_memories import AgentMemoriesRepository

    conn = _open_duckdb(str(tmp_path / "duck.duckdb"))
    _ensure_schema(conn)
    return AgentMemoriesRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.agent_memories_pg import AgentMemoriesPgRepository

    return AgentMemoriesPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    if request.param == "duckdb":
        r, conn = _make_duckdb_repo(tmp_path)
        yield r
        conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        r, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield r


def test_create_pending_then_approve(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="report in CZK", source_session_id="c1")
    assert repo.list_active("a1") == []  # pending not active
    assert len(repo.list_for_agent("a1", status="pending")) == 1
    repo.approve("m1")
    active = repo.list_active("a1")
    assert len(active) == 1 and active[0]["activated_at"] is not None


def test_notes_created_in_the_same_instant_list_in_id_descending_order(repo):
    for memory_id in ("m1", "m3", "m2"):
        repo.create(
            id=memory_id, agent_id="a1", owner_user_id="u1", content=memory_id, source_session_id="c1", status="active"
        )
    instant = datetime(2026, 1, 1, tzinfo=UTC)
    if hasattr(repo, "conn"):
        repo.conn.execute("UPDATE agent_memories SET created_at = ?", [instant])
    else:
        import sqlalchemy as sa

        with repo._engine.begin() as conn:
            conn.execute(sa.text("UPDATE agent_memories SET created_at = :t"), {"t": instant})
    assert [r["id"] for r in repo.list_active("a1")] == ["m3", "m2", "m1"]


def test_auto_write_is_active_immediately(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1", status="active")
    assert len(repo.list_active("a1")) == 1


def test_archive_removes_from_active(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1", status="active")
    repo.archive("m1")
    assert repo.list_active("a1") == []
    row = repo.get("m1")
    assert row["status"] == "archived"
    assert row["archived_at"] is not None


def test_count_recent(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    since = datetime.now(UTC) - timedelta(minutes=1)
    assert repo.count_recent("a1", since) == 1


def test_count_recent_excludes_older_rows(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    since = datetime.now(UTC) + timedelta(minutes=1)
    assert repo.count_recent("a1", since) == 0


def test_approve_with_content_replaces_the_text(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="old", source_session_id="c1")
    repo.approve("m1", content="New text")
    row = repo.get("m1")
    assert row["status"] == "active" and row["content"] == "New text"


def test_approve_without_content_leaves_the_text(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="old", source_session_id="c1")
    repo.approve("m1")
    assert repo.get("m1")["content"] == "old"


def test_revert_returns_an_approved_note_to_pending(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="old", source_session_id="c1")
    repo.approve("m1")
    repo.revert("m1")
    row = repo.get("m1")
    assert row["status"] == "pending" and row["activated_at"] is None
    assert repo.list_active("a1") == []


def test_revert_is_noop_if_not_active(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="old", source_session_id="c1")
    repo.revert("m1")
    assert repo.get("m1")["status"] == "pending"


def test_undo_archives_an_active_note_and_refuses_any_other(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1", status="active")
    repo.create(id="m2", agent_id="a1", owner_user_id="u1", content="y", source_session_id="c1")
    assert repo.undo("m1") is True
    assert repo.undo("m2") is False
    assert repo.get("m1")["status"] == "archived"
    assert repo.get("m2")["status"] == "pending"
    assert repo.list_active("a1") == []


def test_approve_is_noop_if_not_pending(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1", status="active")
    row_before = repo.get("m1")
    repo.approve("m1")
    row_after = repo.get("m1")
    assert row_after["status"] == "active"
    # activated_at was never set by approve() since it was already active
    assert row_after["activated_at"] == row_before["activated_at"]


def test_get_missing_returns_none(repo):
    assert repo.get("missing") is None


def test_delete(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    repo.delete("m1")
    assert repo.get("m1") is None
    assert repo.list_for_agent("a1") == []


def test_list_for_agent_status_filter_and_ordering(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="first", source_session_id="c1")
    repo.create(id="m2", agent_id="a1", owner_user_id="u1", content="second", source_session_id="c1")
    repo.approve("m2")
    all_rows = repo.list_for_agent("a1")
    assert [r["id"] for r in all_rows] == ["m2", "m1"]  # newest first
    pending_only = repo.list_for_agent("a1", status="pending")
    assert [r["id"] for r in pending_only] == ["m1"]


def test_count_pending(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    repo.create(id="m2", agent_id="a1", owner_user_id="u1", content="y", source_session_id="c1")
    repo.create(id="m3", agent_id="a1", owner_user_id="u1", content="z", source_session_id="c1", status="active")
    assert repo.count_pending("a1") == 2
    repo.approve("m1")
    assert repo.count_pending("a1") == 1


def test_count_pending_scoped_to_agent(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    repo.create(id="m2", agent_id="a2", owner_user_id="u1", content="y", source_session_id="c1")
    assert repo.count_pending("a1") == 1
    assert repo.count_pending("a2") == 1
    assert repo.count_pending("no-such-agent") == 0


def test_delete_for_agent(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    repo.create(id="m2", agent_id="a1", owner_user_id="u1", content="y", source_session_id="c1")
    repo.create(id="m3", agent_id="a2", owner_user_id="u1", content="z", source_session_id="c1")
    repo.delete_for_agent("a1")
    assert repo.list_for_agent("a1") == []
    # a different agent's memories are untouched
    assert len(repo.list_for_agent("a2")) == 1


def test_delete_for_agent_with_no_rows_is_a_noop(repo):
    repo.delete_for_agent("no-such-agent")
    assert repo.list_for_agent("no-such-agent") == []


def test_create_accepts_turn_provenance_on_both_backends(repo):
    """Memory provenance (design 2026-09-08 §3.5, migration 0117): the PG
    side stores ``source_turn_id``/``source_message_id``, the frozen DuckDB
    side accepts and silently drops both — the same accept-and-drop pattern
    as the chat_messages cache columns (migration 0092)."""
    repo.create(
        id="m1",
        agent_id="a1",
        owner_user_id="u1",
        content="x",
        source_session_id="c1",
        source_turn_id="t1",
        source_message_id="msg_1",
        written_by_user_id="u2",
    )
    row = repo.get("m1")
    assert row["source_session_id"] == "c1"
    assert row.get("source_turn_id") in ("t1", None) and row.get("source_message_id") in ("msg_1", None)
    assert row.get("written_by_user_id") in ("u2", None)


def test_pg_stores_turn_provenance(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(
        id="m2",
        agent_id="a1",
        owner_user_id="u1",
        content="x",
        source_session_id="c1",
        source_turn_id="t1",
        source_message_id="msg_1",
        written_by_user_id="u2",
    )
    row = repo.get("m2")
    assert row["source_turn_id"] == "t1"
    assert row["written_by_user_id"] == "u2" and row["shared_at"] is None
    assert repo.set_shared("m2", True) is True
    shared_at = repo.get("m2")["shared_at"]
    assert shared_at is not None
    assert repo.set_shared("m2", True) is True and repo.get("m2")["shared_at"] == shared_at
    assert repo.set_shared("m2", False) is True and repo.get("m2")["shared_at"] is None
    assert repo.set_shared("no-such-note", True) is False


def test_list_for_sessions_groups_by_session_oldest_first(repo):
    """The conversation-corpus export's bulk read (design 2026-09-08
    §3.12): one query for a whole page of sessions rather than one lookup
    per memory."""
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="first", source_session_id="c1")
    repo.create(id="m2", agent_id="a1", owner_user_id="u1", content="second", source_session_id="c1")
    repo.create(id="m3", agent_id="a1", owner_user_id="u1", content="other-session", source_session_id="c2")
    repo.create(id="m4", agent_id="a1", owner_user_id="u1", content="unrequested", source_session_id="c3")

    by_session = repo.list_for_sessions(["c1", "c2"])

    assert set(by_session.keys()) == {"c1", "c2"}
    assert [m["id"] for m in by_session["c1"]] == ["m1", "m2"]  # oldest first
    assert [m["id"] for m in by_session["c2"]] == ["m3"]


def test_list_for_sessions_omits_sessions_with_no_memories(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    by_session = repo.list_for_sessions(["c1", "no-such-session"])
    assert set(by_session.keys()) == {"c1"}


def test_list_for_sessions_empty_input_returns_empty_dict(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1")
    assert repo.list_for_sessions([]) == {}


def test_create_accepts_note_attributes_on_both_backends(repo):
    repo.create(
        id="n1",
        agent_id="a1",
        owner_user_id="u1",
        content="Report volumes in litres.",
        source_session_id="c1",
        origin="observed",
        reason="asked for litres three times",
        replaces_id="older",
        client="claude_code",
        client_session_id="sess-1",
    )
    row = repo.get("n1")
    assert row["content"] == "Report volumes in litres."
    assert row.get("origin") in ("observed", None)
    assert row.get("replaces_id") in ("older", None)
    assert row.get("client_session_id") in ("sess-1", None)


def test_approve_without_a_replacement_activates_only_that_note(repo):
    repo.create(id="keep", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c1", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="y", source_session_id="c1")
    repo.approve("new")
    assert repo.get("new")["status"] == "active"
    assert repo.get("keep")["status"] == "active"


def test_pg_stores_note_attributes(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(
        id="n2",
        agent_id="a1",
        owner_user_id="u1",
        content="x",
        source_session_id="c1",
        origin="observed",
        reason="asked three times",
        replaces_id="older",
        client="codex",
        client_session_id="thread-7",
    )
    row = repo.get("n2")
    assert (row["origin"], row["reason"], row["replaces_id"]) == ("observed", "asked three times", "older")
    assert (row["client"], row["client_session_id"]) == ("codex", "thread-7")


def test_pg_approve_archives_the_replaced_note_of_the_same_agent_only(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="foreign", agent_id="a2", owner_user_id="u2", content="hl", source_session_id="c9", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.create(id="sly", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="foreign")

    repo.approve("new")
    repo.approve("sly")

    assert repo.get("new")["status"] == "active"
    assert repo.get("old")["status"] == "archived" and repo.get("old")["archived_at"] is not None
    assert repo.get("sly")["status"] == "active"
    assert repo.get("foreign")["status"] == "active", "another agent's note is never archived"


def test_pg_approving_twice_does_not_archive_again(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.approve("new")
    first = repo.get("old")["archived_at"]
    repo.approve("new")
    assert repo.get("old")["archived_at"] == first


def test_pg_the_last_approved_of_two_competing_replacements_is_the_one_left_active(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="first", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.create(id="second", agent_id="a1", owner_user_id="u1", content="kg", source_session_id="c2", replaces_id="old")

    repo.approve("first")
    repo.approve("second")

    assert repo.get("old")["status"] == "archived"
    assert repo.get("first")["status"] == "archived"
    assert repo.get("second")["status"] == "active"
    assert [m["id"] for m in repo.list_for_agent("a1", status="active")] == ["second"]


def test_pg_a_late_replacement_retires_the_whole_chain_that_replaced_its_target(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="mid", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.create(id="top", agent_id="a1", owner_user_id="u1", content="ml", source_session_id="c2", replaces_id="mid")
    repo.create(id="late", agent_id="a1", owner_user_id="u1", content="kg", source_session_id="c3", replaces_id="old")
    repo.create(id="other", agent_id="a1", owner_user_id="u1", content="x", source_session_id="c4", status="active")

    repo.approve("mid")
    repo.approve("top")
    repo.approve("late")

    active = sorted(m["id"] for m in repo.list_for_agent("a1", status="active"))
    assert active == ["late", "other"]


def test_pg_reverting_a_late_replacement_restores_the_note_it_retired(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="first", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.create(id="second", agent_id="a1", owner_user_id="u1", content="kg", source_session_id="c2", replaces_id="old")
    repo.approve("first")
    repo.approve("second")

    repo.revert("second")

    assert repo.get("second")["status"] == "pending"
    assert repo.get("first")["status"] == "active"
    assert repo.get("old")["status"] == "archived"


def test_pg_approve_waits_for_another_writer_holding_the_agents_memory_lock(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    import threading

    import sqlalchemy as sa

    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")

    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('agent-memories:' || :agent_id))"), {"agent_id": "a1"}
        )
        worker = threading.Thread(target=repo.approve, args=("new",))
        worker.start()
        worker.join(timeout=1.0)
        assert worker.is_alive(), "approve ran while another writer held the agent's memory lock"
        assert repo.get("new")["status"] == "pending"
    worker.join(timeout=10)
    assert repo.get("new")["status"] == "active"
    assert repo.get("old")["status"] == "archived"


def test_pg_an_auto_replacement_retires_the_whole_chain_that_replaced_its_target(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="mid", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.approve("mid")
    repo.create(
        id="auto",
        agent_id="a1",
        owner_user_id="u1",
        content="kg",
        source_session_id="c2",
        status="active",
        replaces_id="old",
    )
    assert [m["id"] for m in repo.list_for_agent("a1", status="active")] == ["auto"]


def test_pg_revert_waits_for_another_writer_holding_the_agents_memory_lock(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    import threading

    import sqlalchemy as sa

    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.approve("new")

    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('agent-memories:' || :agent_id))"), {"agent_id": "a1"}
        )
        worker = threading.Thread(target=repo.revert, args=("new",))
        worker.start()
        worker.join(timeout=1.0)
        assert worker.is_alive(), "revert ran while another writer held the agent's memory lock"
        assert repo.get("new")["status"] == "active"
    worker.join(timeout=10)
    assert repo.get("new")["status"] == "pending"
    assert repo.get("old")["status"] == "active"


def test_pg_an_approval_that_waited_for_the_lock_is_stamped_after_the_wait(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    import threading
    import time

    import sqlalchemy as sa

    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")

    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('agent-memories:' || :agent_id))"), {"agent_id": "a1"}
        )
        worker = threading.Thread(target=repo.approve, args=("new",))
        worker.start()
        deadline = time.monotonic() + 10
        waiting = 0
        while waiting == 0 and time.monotonic() < deadline:
            with repo._engine.connect() as probe:
                waiting = probe.execute(
                    sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
                ).scalar()
            if waiting == 0:
                time.sleep(0.05)
        assert waiting == 1, "approve never queued on the agent's memory lock"
        released_at = datetime.now(UTC)
    worker.join(timeout=10)
    assert repo.get("new")["activated_at"] >= released_at
    assert repo.get("old")["archived_at"] >= released_at


def test_restore_brings_a_removed_note_back(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id=None, status="active")
    repo.archive("m1")

    assert repo.restore("m1") is True
    row = repo.get("m1")
    assert row["status"] == "active"
    assert row["archived_at"] is None and row["activated_at"] is not None


def test_restore_is_a_no_op_for_a_note_that_is_not_removed(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id=None)
    assert repo.restore("m1") is False
    assert repo.get("m1")["status"] == "pending"


def test_pg_restore_refuses_a_note_whose_replacement_is_active(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="old", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="new", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="old")
    repo.approve("new")

    assert repo.restore("old") is False
    assert repo.get("old")["status"] == "archived"


def _active_ids(repo, ids):
    return sorted(i for i in ids if repo.get(i)["status"] == "active")


def test_pg_restoring_both_ends_of_a_replacement_leaves_one_active_note(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="a", agent_id="a1", owner_user_id="u1", content="hl", source_session_id="c1", status="active")
    repo.create(id="b", agent_id="a1", owner_user_id="u1", content="l", source_session_id="c1", replaces_id="a")
    repo.approve("b")
    repo.archive("b")

    assert repo.restore("a") is True
    assert repo.restore("b") is True

    assert _active_ids(repo, ["a", "b"]) == ["b"]


def test_pg_restore_refuses_a_note_whose_later_descendant_is_active(repo):
    if not hasattr(repo, "_engine"):
        pytest.skip("PG side only")
    repo.create(id="a", agent_id="a1", owner_user_id="u1", content="1", source_session_id="c1", status="active")
    repo.create(id="b", agent_id="a1", owner_user_id="u1", content="2", source_session_id="c1", replaces_id="a")
    repo.approve("b")
    repo.create(id="c", agent_id="a1", owner_user_id="u1", content="3", source_session_id="c1", replaces_id="b")
    repo.approve("c")
    before = {i: repo.get(i) for i in ("a", "b", "c")}

    assert repo.restore("a") is False

    assert {i: repo.get(i) for i in ("a", "b", "c")} == before
    assert _active_ids(repo, ["a", "b", "c"]) == ["c"]


def test_update_content_changes_only_an_active_note(repo):
    repo.create(id="m1", agent_id="a1", owner_user_id="u1", content="x", source_session_id=None, status="active")
    repo.create(id="m2", agent_id="a1", owner_user_id="u1", content="y", source_session_id=None)

    assert repo.update_content("m1", "x2") is True
    assert repo.update_content("m2", "y2") is False
    assert repo.get("m1")["content"] == "x2"
    assert repo.get("m2")["content"] == "y"
