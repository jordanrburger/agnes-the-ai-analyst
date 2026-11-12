from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.corporate_memory.scope import MemoryReader, Scope

pytestmark = pytest.mark.pg

U1 = MemoryReader.notebook_of_user("u1")


@pytest.fixture
def repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg
    from src.repositories.memory_notes_pg import MemoryNotesPgRepository

    db_pg.dispose()
    return MemoryNotesPgRepository(db_pg.get_engine())


def _reader(scope: str) -> MemoryReader:
    parsed = Scope.parse(scope)
    if parsed.agent_id:
        return MemoryReader.notebook_of_agent(parsed.agent_id)
    return MemoryReader.notebook_of_user(str(parsed.user_id))


def add(repo, id, content="x", *, status="pending", scope="user:u1", created_by="u1", **fields):
    repo.create(
        id=id, scope=scope, content=content, status=status, created_by=created_by, reader=_reader(scope), **fields
    )


def _status(repo, id, reader=U1):
    return repo.get(id, reader=reader)["status"]


def _hold_notebook_lock(conn, key):
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('memory-notes:' || :key))"), {"key": key})


def test_create_pending_then_approve(repo):
    add(repo, "m1", "report in CZK", source_session_id="c1")
    assert repo.list_active(reader=U1) == []
    assert len(repo.list(reader=U1, status="pending")) == 1
    repo.approve("m1", reader=U1)
    active = repo.list_active(reader=U1)
    assert len(active) == 1 and active[0]["activated_at"] is not None


def test_notes_created_in_the_same_instant_list_in_id_descending_order(repo):
    for memory_id in ("m1", "m3", "m2"):
        add(repo, memory_id, memory_id, status="active")
    with repo._engine.begin() as conn:
        conn.execute(sa.text("UPDATE memory_items SET created_at = :t"), {"t": datetime(2026, 1, 1, tzinfo=UTC)})
    assert [r["id"] for r in repo.list_active(reader=U1)] == ["m3", "m2", "m1"]


def test_archive_and_restore(repo):
    add(repo, "m1", status="active")
    repo.archive("m1", reader=U1)
    assert repo.list_active(reader=U1) == []
    row = repo.get("m1", reader=U1)
    assert row["status"] == "archived" and row["archived_at"] is not None
    assert repo.restore("m1", reader=U1) is True
    row = repo.get("m1", reader=U1)
    assert row["status"] == "active" and row["archived_at"] is None and row["activated_at"] is not None
    add(repo, "m2")
    assert repo.restore("m2", reader=U1) is False and _status(repo, "m2") == "pending"


def test_counts_cover_only_the_readers_notebook(repo):
    add(repo, "m1")
    add(repo, "m2")
    add(repo, "m3", status="active")
    add(repo, "other", scope="user:u2", created_by="u2")
    assert repo.count_pending(reader=U1) == 2
    assert repo.count_recent(reader=U1, since=datetime.now(UTC) - timedelta(minutes=1)) == 3
    assert repo.count_recent(reader=U1, since=datetime.now(UTC) + timedelta(minutes=1)) == 0
    repo.approve("m1", reader=U1)
    assert repo.count_pending(reader=U1) == 1
    assert repo.count_pending(reader=MemoryReader.notebook_of_user("nobody")) == 0


def test_approve_with_content_adds_a_revision_and_without_keeps_the_text(repo):
    add(repo, "m1", "old")
    add(repo, "m2", "kept")
    repo.approve("m1", reader=U1, content="New text")
    repo.approve("m2", reader=U1)
    assert (repo.get("m1", reader=U1)["status"], repo.get("m1", reader=U1)["content"]) == ("active", "New text")
    assert repo.get("m2", reader=U1)["content"] == "kept"


def test_revert_undo_and_approve_only_move_the_status_they_name(repo):
    add(repo, "m1", "old")
    repo.revert("m1", reader=U1)
    assert _status(repo, "m1") == "pending"
    repo.approve("m1", reader=U1)
    repo.revert("m1", reader=U1)
    row = repo.get("m1", reader=U1)
    assert row["status"] == "pending" and row["activated_at"] is None
    add(repo, "a", status="active")
    before = repo.get("a", reader=U1)
    repo.approve("a", reader=U1)
    assert repo.get("a", reader=U1)["activated_at"] == before["activated_at"]
    assert repo.undo("a", reader=U1) is True and repo.undo("m1", reader=U1) is False
    assert _status(repo, "a") == "archived" and _status(repo, "m1") == "pending"


def test_list_status_filter_and_ordering(repo):
    add(repo, "m1", "first")
    add(repo, "m2", "second")
    repo.approve("m2", reader=U1)
    assert [r["id"] for r in repo.list(reader=U1)] == ["m2", "m1"]
    assert [r["id"] for r in repo.list(reader=U1, status="pending")] == ["m1"]


def test_rows_carry_the_notebook_fields_and_provenance(repo):
    add(
        repo,
        "n1",
        "Report volumes in litres.",
        source_session_id="c1",
        source_turn_id="t1",
        source_message_id="msg_1",
        origin="observed",
        reason="asked three times",
        replaces_id="older",
        client="codex",
        client_session_id="thread-7",
    )
    row = repo.get("n1", reader=U1)
    assert (row["origin"], row["reason"], row["replaces_id"]) == ("observed", "asked three times", "older")
    assert (row["client"], row["client_session_id"], row["source_turn_id"]) == ("codex", "thread-7", "t1")
    assert (row["owner_user_id"], row["written_by_user_id"], row["shared_at"]) == ("u1", "u1", None)
    assert row["observed_at"] is not None
    assert repo.get("missing", reader=U1) is None


def test_sharing_moves_a_callers_note_between_the_agents_scopes(repo):
    from src.corporate_memory.scope_moves import move

    add(repo, "m2", scope="agent:a1/user:u2", created_by="u2")
    curator = MemoryReader.notebook_of_agent("a1")
    shared = move("m2", "share", reader=curator)
    assert shared["shared_at"] is not None and shared["scope"] == "agent:a1"
    assert move("m2", "share", reader=curator)["shared_at"] == shared["shared_at"]
    unshared = move("m2", "unshare", reader=curator)
    assert unshared["shared_at"] is None and unshared["scope"] == "agent:a1/user:u2"
    assert unshared["written_by_user_id"] == "u2" and unshared["owner_user_id"] is None
    from src.repositories.memory_items_pg import MemoryItemsPgRepository

    former_readers = MemoryItemsPgRepository(repo._engine)
    for reader in (MemoryReader.agent_shared("a1"), MemoryReader.agent_run("a1", ["u3"])):
        assert former_readers.list_revisions("m2", reader=reader) == []
    assert move("no-such-note", "share", reader=curator) is None


def test_a_note_leaves_its_scope_only_through_scope_moves(repo):
    from src.corporate_memory.scope_moves import ScopeMovePermit, ScopeMoveRefused, move

    add(repo, "own", status="active")
    add(repo, "repo", status="active", scope="agent:a1/user:u1", source_kind="personal_repo")
    add(repo, "private", status="active", scope="agent:a1/user:u2", created_by="u2", private_source=True)
    curator = MemoryReader.notebook_of_agent("a1")
    for note_id, reader, code in (
        ("own", U1, "memory_not_shareable"),
        ("repo", curator, "repository_derived_note"),
        ("private", curator, "private_source_note"),
    ):
        before = repo.get(note_id, reader=reader)
        with pytest.raises(ScopeMoveRefused) as refused:
            move(note_id, "share", reader=reader)
        assert refused.value.code == code
        after = repo.get(note_id, reader=reader)
        assert (after["scope"], after["current_revision"]) == (before["scope"], before["current_revision"])
    with pytest.raises(TypeError):
        ScopeMovePermit(note_id="repo", source="agent:a1/user:u1", target="agent:a1", issuer=object())
    with pytest.raises(ValueError):
        repo.rescope("repo", permit=object(), reader=curator)
    assert repo.pin_private("repo", reader=curator) is True
    assert repo.get("repo", reader=curator)["private_source_at"] is not None

    from src.repositories.memory_signals_pg import MemorySignalsPgRepository

    add(repo, "late", "Vendor X gets 8%.")
    assert repo.pin_private("late", reader=U1) is True
    with pytest.raises(ScopeMoveRefused) as late:
        MemorySignalsPgRepository(repo._engine).suggest_note(
            note_id="late", owner_user_id="u1", content=None, subject="vendor", statement="x", pii_findings=[]
        )
    assert late.value.code == "private_source_note"
    assert repo.get("late", reader=U1)["status"] == "pending"


def test_list_for_sessions_serves_only_its_own_export_reader(repo):
    add(repo, "m1", "first", source_session_id="c1")
    add(repo, "m2", "second", source_session_id="c1")
    add(repo, "m3", "other-session", source_session_id="c2")
    add(repo, "m4", "unrequested", source_session_id="c3")
    reader = MemoryReader.export_metadata(["c1", "c2", "none"])
    by_session = repo.list_for_sessions(["c1", "c2", "none"], reader=reader)
    assert set(by_session) == {"c1", "c2"}
    assert [m["id"] for m in by_session["c1"]] == ["m1", "m2"]
    assert by_session["c2"][0]["content_length"] == len("other-session") and "content" not in by_session["c2"][0]
    assert repo.list_for_sessions([], reader=reader) == {}
    with pytest.raises(ValueError):
        repo.list_for_sessions(["c3"], reader=reader)
    with pytest.raises(ValueError):
        repo.list_for_sessions(["c1"], reader=U1)
    with pytest.raises(ValueError):
        repo.list(reader=reader)


def test_a_reader_that_does_not_admit_the_note_reads_and_changes_nothing(repo):
    add(repo, "m1", "Litres.", status="active")
    stranger = MemoryReader.notebook_of_user("u2")
    assert repo.get("m1", reader=stranger) is None and repo.list(reader=stranger) == []
    repo.archive("m1", reader=stranger)
    assert repo.update_content("m1", "changed", reader=stranger) is False
    assert repo.pin_private("m1", reader=stranger) is False
    assert repo.erase("m1", reader=stranger) is False
    assert repo.get("m1", reader=U1)["status"] == "active" and repo.get("m1", reader=U1)["content"] == "Litres."
    with pytest.raises(ValueError):
        repo.create(id="m9", scope="user:u1", content="x", status="active", created_by="u2", reader=stranger)


def test_approve_retires_the_replaced_note_of_the_same_notebook_only(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "foreign", "hl", status="active", scope="user:u2", created_by="u2")
    add(repo, "new", "l", replaces_id="old")
    add(repo, "sly", "l", replaces_id="foreign")
    repo.approve("new", reader=U1)
    repo.approve("sly", reader=U1)
    assert _status(repo, "new") == "active" and _status(repo, "sly") == "active"
    assert _status(repo, "old") == "archived" and repo.get("old", reader=U1)["archived_at"] is not None
    assert _status(repo, "foreign", MemoryReader.notebook_of_user("u2")) == "active"


def test_approving_twice_does_not_archive_again(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "new", "l", replaces_id="old")
    repo.approve("new", reader=U1)
    first = repo.get("old", reader=U1)["archived_at"]
    repo.approve("new", reader=U1)
    assert repo.get("old", reader=U1)["archived_at"] == first


def test_the_last_approved_of_two_competing_replacements_is_the_one_left_active(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "first", "l", replaces_id="old")
    add(repo, "second", "kg", replaces_id="old")
    repo.approve("first", reader=U1)
    repo.approve("second", reader=U1)
    assert [m["id"] for m in repo.list_active(reader=U1)] == ["second"]
    assert _status(repo, "old") == "archived" and _status(repo, "first") == "archived"


def test_a_late_replacement_retires_the_whole_chain_that_replaced_its_target(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "mid", "l", replaces_id="old")
    add(repo, "top", "ml", replaces_id="mid")
    add(repo, "late", "kg", replaces_id="old")
    add(repo, "other", status="active")
    for note in ("mid", "top", "late"):
        repo.approve(note, reader=U1)
    assert sorted(m["id"] for m in repo.list_active(reader=U1)) == ["late", "other"]


def test_an_auto_replacement_retires_the_whole_chain_that_replaced_its_target(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "mid", "l", replaces_id="old")
    repo.approve("mid", reader=U1)
    add(repo, "auto", "kg", status="active", replaces_id="old")
    assert [m["id"] for m in repo.list_active(reader=U1)] == ["auto"]


def test_an_agent_notebooks_lineage_spans_its_shared_and_caller_notes(repo):
    curator = MemoryReader.notebook_of_agent("a1")
    add(repo, "shared", "hl", status="active", scope="agent:a1")
    add(repo, "elsewhere", "hl", status="active", scope="agent:a2")
    add(repo, "caller", "l", scope="agent:a1/user:u2", created_by="u2", replaces_id="shared")
    repo.approve("caller", reader=curator)
    assert _status(repo, "shared", curator) == "archived"
    assert _status(repo, "elsewhere", MemoryReader.notebook_of_agent("a2")) == "active"


def test_reverting_a_late_replacement_restores_the_note_it_retired(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "first", "l", replaces_id="old")
    add(repo, "second", "kg", replaces_id="old")
    repo.approve("first", reader=U1)
    repo.approve("second", reader=U1)
    repo.revert("second", reader=U1)
    assert [_status(repo, n) for n in ("second", "first", "old")] == ["pending", "active", "archived"]


def test_approve_and_revert_wait_for_another_writer_holding_the_notebook_lock(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "new", "l", replaces_id="old")
    with repo._engine.begin() as conn:
        _hold_notebook_lock(conn, "user:u1")
        worker = threading.Thread(target=repo.approve, args=("new",), kwargs={"reader": U1})
        worker.start()
        worker.join(timeout=1.0)
        assert worker.is_alive(), "approve ran while another writer held the notebook lock"
        assert _status(repo, "new") == "pending"
    worker.join(timeout=10)
    assert _status(repo, "new") == "active" and _status(repo, "old") == "archived"

    with repo._engine.begin() as conn:
        _hold_notebook_lock(conn, "user:u1")
        worker = threading.Thread(target=repo.revert, args=("new",), kwargs={"reader": U1})
        worker.start()
        worker.join(timeout=1.0)
        assert worker.is_alive(), "revert ran while another writer held the notebook lock"
        assert _status(repo, "new") == "active"
    worker.join(timeout=10)
    assert _status(repo, "new") == "pending" and _status(repo, "old") == "active"


def test_an_approval_that_waited_for_the_lock_is_stamped_after_the_wait(repo):
    from tests._wait import wait_until

    add(repo, "old", "hl", status="active")
    add(repo, "new", "l", replaces_id="old")
    with repo._engine.begin() as conn:
        _hold_notebook_lock(conn, "user:u1")
        worker = threading.Thread(target=repo.approve, args=("new",), kwargs={"reader": U1})
        worker.start()

        def queued() -> int:
            with repo._engine.connect() as probe:
                return probe.execute(
                    sa.text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                    )
                ).scalar()

        wait_until(lambda: queued() == 1, timeout=10)
        released_at = datetime.now(UTC)
    worker.join(timeout=10)
    assert repo.get("new", reader=U1)["activated_at"] >= released_at
    assert repo.get("old", reader=U1)["archived_at"] >= released_at


def test_restore_refuses_a_note_whose_replacement_or_later_descendant_is_active(repo):
    add(repo, "old", "hl", status="active")
    add(repo, "new", "l", replaces_id="old")
    repo.approve("new", reader=U1)
    assert repo.restore("old", reader=U1) is False and _status(repo, "old") == "archived"

    add(repo, "c", "3", replaces_id="new")
    repo.approve("c", reader=U1)
    before = {i: repo.get(i, reader=U1) for i in ("old", "new", "c")}
    assert repo.restore("old", reader=U1) is False
    assert {i: repo.get(i, reader=U1) for i in ("old", "new", "c")} == before


def test_restoring_both_ends_of_a_replacement_leaves_one_active_note(repo):
    add(repo, "a", "hl", status="active")
    add(repo, "b", "l", replaces_id="a")
    repo.approve("b", reader=U1)
    repo.archive("b", reader=U1)
    assert repo.restore("a", reader=U1) is True
    assert repo.restore("b", reader=U1) is True
    assert [n for n in ("a", "b") if _status(repo, n) == "active"] == ["b"]


def test_update_content_changes_only_an_active_note(repo):
    add(repo, "m1", "x", status="active")
    add(repo, "m2", "y")
    assert repo.update_content("m1", "x2", reader=U1) is True
    assert repo.update_content("m2", "y2", reader=U1) is False
    assert repo.get("m1", reader=U1)["content"] == "x2" and repo.get("m2", reader=U1)["content"] == "y"
