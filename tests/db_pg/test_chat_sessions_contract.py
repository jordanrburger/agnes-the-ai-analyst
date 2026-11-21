"""Cross-engine contract for the chat-session title and archive writes.

Parametrises over [DuckDB ``ChatRepository``, Postgres
``ChatSessionPgRepository``] — a frozen pre-A3 pair (see CLAUDE.md, "Dual-
backend discipline"). The same calls go to both; the same answers must come
back. Covers ``set_title`` (the rename endpoint) and ``set_title_if_unset``
(the auto-title task's conditional write, TCRD-290): fill only while empty,
report whether this call wrote, treat an empty string as unset, and never
invent a row.

Also ``archive_session`` / ``restore_session``, whose contract is not just the
`archived` flag: archiving UNPINS, because a pin means "keep this at the top of
my list" and archiving means "this is not in my list". Two UPDATE statements in
two dialects, one invariant — exactly the drift this file exists to catch.

Also ``list_completed_between`` -- the conversation-corpus export's cursor
source (design 2026-09-08 §3.12): the ``[since, until)`` window, the
``surfaces``/``agent_id`` filters, and keyset paging on
``(last_message_at, id)``. DuckDB has no stored ``last_message_at`` column
(see ``app/chat/persistence.py``'s module docstring) so the seeding helper
below writes the underlying ``chat_messages``/``chat_sessions`` rows
directly on whichever backend ``repo`` is bound to, the same way
``tests/db_pg/test_conversation_export_pg.py``'s ``_seed_session`` does for
Postgres alone.

Follows the pattern of ``test_jobs_contract.py``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from tests._system_db import migrated_system_db

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_duckdb_repo(tmp_path):
    from app.chat.persistence import ChatRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return ChatRepository(conn)


def _make_pg_repo(pg_engine_at_head):
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository

    return ChatSessionPgRepository(pg_engine_at_head)


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path):
    if request.param == "duckdb":
        return _make_duckdb_repo(tmp_path)
    return _make_pg_repo(request.getfixturevalue("pg_engine_at_head"))


def test_set_title_overwrites(repo):
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.set_title(s.id, "First")
    repo.set_title(s.id, "Second")
    assert repo.get_session(s.id).title == "Second"


def test_create_session_accepts_an_origin_on_both_backends(repo, request):
    s = repo.create_session(user_email="u@x.com", surface=Surface.API, agent_id="a1", origin="agent_pat")
    expected = "agent_pat" if request.node.callspec.params["repo"] == "pg" else None
    assert repo.get_session(s.id).origin == expected


def test_escalate_origin_on_both_backends(repo, request):
    s = repo.create_session(user_email="u@x.com", surface=Surface.API, agent_id="a1", origin="session")
    pg = request.node.callspec.params["repo"] == "pg"
    assert repo.escalate_origin(s.id, "agent_pat", keep=("agent_pat",)) is pg
    assert repo.get_session(s.id).origin == ("agent_pat" if pg else None)


def test_escalate_origin_unless_private_admits_a_session_that_is_not_private(repo, request):
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB, origin="session")
    pg = request.node.callspec.params["repo"] == "pg"
    assert repo.escalate_origin(s.id, "foreign_driver", keep=("foreign_driver",), unless_private=True) is True
    assert repo.get_session(s.id).origin == ("foreign_driver" if pg else None)


def test_set_title_if_unset_fills_only_an_empty_title(repo):
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    assert repo.get_session(s.id).title in (None, "")
    assert repo.set_title_if_unset(s.id, "Model title") is True
    assert repo.get_session(s.id).title == "Model title"


def test_set_title_if_unset_loses_to_an_existing_title(repo):
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.set_title(s.id, "My own name")  # the user renamed it meanwhile
    assert repo.set_title_if_unset(s.id, "Model title") is False
    assert repo.get_session(s.id).title == "My own name"


def test_set_title_if_unset_treats_empty_string_as_unset(repo):
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.set_title(s.id, "")
    assert repo.set_title_if_unset(s.id, "Filled") is True
    assert repo.get_session(s.id).title == "Filled"


def test_set_title_if_unset_never_invents_a_row(repo):
    assert repo.set_title_if_unset("chat_does_not_exist", "x") is False
    assert repo.get_session("chat_does_not_exist") is None


def test_get_teams_dm_session_is_the_latest_unarchived_of_the_user(repo):
    older = repo.create_session(user_email="u@x.com", surface=Surface.TEAMS_DM)
    newer = repo.create_session(user_email="u@x.com", surface=Surface.TEAMS_DM)
    repo.create_session(user_email="other@x.com", surface=Surface.TEAMS_DM)
    repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    found = repo.get_teams_dm_session("u@x.com")
    assert found is not None and found.id == newer.id
    repo.archive_session(newer.id)
    again = repo.get_teams_dm_session("u@x.com")
    assert again is not None and again.id == older.id
    repo.archive_session(older.id)
    assert repo.get_teams_dm_session("u@x.com") is None


def test_a_slack_thread_holds_one_session_per_person(repo):
    first = repo.create_session(
        user_email="a@x.com", surface=Surface.SLACK_THREAD, slack_channel_id="C1", slack_thread_ts="100.1"
    )
    second = repo.create_session(
        user_email="b@x.com", surface=Surface.SLACK_THREAD, slack_channel_id="C1", slack_thread_ts="100.1"
    )
    assert repo.get_slack_thread_session("C1", "100.1", "a@x.com").id == first.id
    assert repo.get_slack_thread_session("C1", "100.1", "b@x.com").id == second.id
    assert repo.get_slack_thread_session("C1", "100.1", "c@x.com") is None
    assert repo.get_slack_thread_session("C1", "100.1").id == first.id


def test_recently_active_session_ids_returns_only_the_users_recent_sessions(repo):
    mine = repo.create_session(user_email="a@x.com", surface=Surface.WEB)
    repo.create_session(user_email="b@x.com", surface=Surface.WEB)
    hour_ago = datetime.now(UTC) - timedelta(hours=1)

    assert [r[0] for r in repo.recently_active_session_ids("a@x.com", hour_ago)] == [mine.id]
    assert repo.recently_active_session_ids("a@x.com", datetime.now(UTC) + timedelta(hours=1)) == []


# ── archive / restore ─────────────────────────────────────────────────────


def test_archiving_clears_the_pin(repo):
    """Pinned and archived are contradictory states, so the write that creates
    one clears the other."""
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.set_pinned(s.id, True)
    assert repo.get_session(s.id).pinned_at is not None

    repo.archive_session(s.id)
    got = repo.get_session(s.id)
    assert got.archived is True
    assert got.pinned_at is None


def test_restoring_does_not_put_the_pin_back(repo):
    """The pin is gone, not parked. Re-pinning a restored conversation is one
    click for whoever wants it; guessing on their behalf would resurrect a
    position they may have long stopped wanting."""
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.set_pinned(s.id, True)
    repo.archive_session(s.id)
    repo.restore_session(s.id)
    got = repo.get_session(s.id)
    assert got.archived is False
    assert got.pinned_at is None


def test_archiving_an_unpinned_session_is_unremarkable(repo):
    """The clear is unconditional, so it must be a no-op on a row that never
    had a pin rather than an error or a stray write."""
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.archive_session(s.id)
    got = repo.get_session(s.id)
    assert got.archived is True and got.pinned_at is None


def test_restore_if_archived_reports_whether_it_did_anything(repo):
    """The self-heal the user-message path calls: True ONLY when this call
    un-archived something, because the caller logs a warning on a True — that
    log line is how we hear the empty-session GC lost a race, so a backend
    that answered True for an already-live row would report the race
    constantly and a backend that answered False for a real one would hide
    it."""
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    assert repo.restore_session_if_archived(s.id) is False

    repo.archive_session(s.id)
    assert repo.restore_session_if_archived(s.id) is True
    assert repo.get_session(s.id).archived is False
    assert repo.restore_session_if_archived(s.id) is False


def test_restore_if_archived_never_invents_a_row(repo):
    """Same rule as ``set_title_if_unset``: it runs on the message path, so a
    session hard-deleted between the write and this check must be a quiet
    False, not a raise."""
    assert repo.restore_session_if_archived("chat_does_not_exist") is False
    assert repo.get_session("chat_does_not_exist") is None


# ── the empty-session GC ──────────────────────────────────────────────────


def test_empty_session_gc_spares_every_excluded_id(repo):
    """``exclude_ids`` is the whole set the caller says is in use — the row it
    just created AND every session somebody has open — and the sweep still
    collects the rest. One invariant, an ``id NOT IN (…)`` in two dialects
    with two different placeholder styles: exactly the drift this file
    exists to catch."""
    created = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    open_elsewhere = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    abandoned = repo.create_session(user_email="u@x.com", surface=Surface.WEB)

    n = repo.archive_empty_user_sessions("u@x.com", surface=Surface.WEB, exclude_ids={created.id, open_elsewhere.id})
    assert n == 1
    assert repo.get_session(created.id).archived is False
    assert repo.get_session(open_elsewhere.id).archived is False
    assert repo.get_session(abandoned.id).archived is True


def test_empty_session_gc_with_no_exclusions_archives_every_empty(repo):
    """No exclusions is not an empty ``IN`` list — the clause has to be
    dropped entirely, or one dialect archives everything and the other
    nothing."""
    a = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    b = repo.create_session(user_email="u@x.com", surface=Surface.WEB)

    assert repo.archive_empty_user_sessions("u@x.com", surface=Surface.WEB) == 2
    assert repo.get_session(a.id).archived is True
    assert repo.get_session(b.id).archived is True


def test_a_restore_racing_the_conditional_delete_keeps_the_whole_conversation(repo, request, monkeypatch):
    """Devin #2529 round 11: the conditional delete must be all-or-nothing.

    The dangerous interleaving is a restore landing between the archived
    check and the parent delete: the row survives (the condition fails) but
    its messages are already gone — a live conversation with an empty
    transcript. Postgres decides it in one statement; DuckDB serializes
    archive/restore/delete on one process-wide lock (it is a single-process
    backend by construction), so the restore happens entirely before the
    delete or entirely after it.

    On DuckDB the interleaving is FORCED rather than hoped for: the restore
    is fired from another thread and the delete is paused between its child
    deletes and its parent delete — precisely the gap the old code left open.
    """
    import threading

    from app.chat import persistence
    from tests._wait import wait_until

    on_postgres = request.node.callspec.params["repo"] == "pg"
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.archive_session(s.id)
    # The file's own seeding helper (explicit `created_at`), so the row
    # exists on whichever backend `repo` is bound to.
    _seed_message(repo, s.id, datetime.now(UTC))

    restored = threading.Event()

    def _restore() -> None:
        repo.restore_session(s.id)
        restored.set()

    t = threading.Thread(target=_restore)

    if not on_postgres:
        # Pause inside the delete, right after the messages are gone, and let
        # the restore thread run there. Without the lifecycle lock this is
        # exactly the sequence that kept a live row with an empty transcript.
        # A wrapper OBJECT, not a patched method: a DuckDB connection's
        # `execute` is read-only.
        real_conn = repo._shared_conn  # noqa: SLF001 - test-only instrumentation

        class _CountingLock:
            def __init__(self):
                self._inner = threading.RLock()
                self.contenders: list[int] = []

            def __enter__(self):
                self.contenders.append(threading.get_ident())
                self._inner.acquire()
                return self

            def __exit__(self, *exc):
                self._inner.release()

        lifecycle_lock = _CountingLock()
        monkeypatch.setattr(persistence, "_SESSION_LIFECYCLE_LOCK", lifecycle_lock)

        class _PausingConn:
            def __init__(self, inner):
                self._inner = inner

            def cursor(self):
                return self

            def __getattr__(self, name):
                return getattr(self._inner, name)

            def execute(self, sql, params=None):
                out = self._inner.execute(sql, params) if params is not None else self._inner.execute(sql)
                # Pause right after the ARCHIVED PROBE — the real window.
                # (A pause after the child deletes proves nothing: DuckDB's
                # own write lock already holds a concurrent UPDATE off until
                # the delete's statement finishes. The gap that loses data is
                # between the probe and the first child delete.)
                if "SELECT 1 FROM chat_sessions" in str(sql):
                    t.start()
                    wait_until(lambda: t.ident in lifecycle_lock.contenders or restored.is_set(), timeout=5)
                return out

        repo._conn = _PausingConn(real_conn)  # noqa: SLF001
        try:
            deleted = repo.hard_delete_session(s.id, require_archived=True)
        finally:
            repo._conn = real_conn  # noqa: SLF001
    else:
        t.start()
        deleted = repo.hard_delete_session(s.id, require_archived=True)

    restored.wait(timeout=5)
    t.join(timeout=5)

    row = repo.get_session(s.id)
    if deleted:
        assert row is None, "a successful delete takes the row with it"
    else:
        # The restore won: the conversation is intact, INCLUDING its
        # messages — the failure mode this test exists for.
        assert row is not None
        assert _message_count(repo, s.id, on_postgres) == 1, "a refused delete must not have removed the transcript"


def _seed_message(repo, session_id: str, ts: datetime, content: str = "hi") -> None:
    """Insert one ``chat_messages`` row with an explicit ``created_at`` --
    what makes ``last_message_at`` deterministic for the keyset assertions
    below, on whichever backend ``repo`` is bound to. Postgres maintains
    ``chat_sessions.last_message_at`` on append (module docstring), so it is
    stamped here too; DuckDB has no such column and derives it from
    ``chat_messages`` at read time.
    """
    msg_id = f"msg_{uuid.uuid4().hex[:8]}"
    if hasattr(repo, "_engine"):
        with repo._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_messages (id, session_id, role, content, created_at) "
                    "VALUES (:id, :sid, 'user', :content, :ts)"
                ),
                {"id": msg_id, "sid": session_id, "content": content, "ts": ts},
            )
            conn.execute(
                sa.text("UPDATE chat_sessions SET last_message_at = :ts WHERE id = :id"),
                {"ts": ts, "id": session_id},
            )
    else:
        repo._conn.execute(
            "INSERT INTO chat_messages (id, session_id, role, content, created_at) VALUES (?, ?, 'user', ?, ?)",
            [msg_id, session_id, content, ts],
        )


_BASE = datetime(2026, 1, 1, tzinfo=UTC)


def test_list_completed_between_filters_by_window(repo):
    s_before = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    s_in = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    s_after = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    _seed_message(repo, s_before.id, _BASE - timedelta(days=1))
    _seed_message(repo, s_in.id, _BASE + timedelta(minutes=1))
    _seed_message(repo, s_after.id, _BASE + timedelta(days=1))

    rows = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), limit=50)

    assert [r["id"] for r in rows] == [s_in.id]


def test_list_completed_between_filters_by_surfaces(repo):
    web = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    slack = repo.create_session(user_email="u@x.com", surface=Surface.SLACK_DM)
    _seed_message(repo, web.id, _BASE + timedelta(minutes=1))
    _seed_message(repo, slack.id, _BASE + timedelta(minutes=2))

    rows = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), surfaces=("web",), limit=50)

    assert [r["id"] for r in rows] == [web.id]


def test_list_completed_between_filters_by_agent_id(repo):
    a1 = repo.create_session(user_email="u@x.com", surface=Surface.WEB, agent_id="agent-1")
    a2 = repo.create_session(user_email="u@x.com", surface=Surface.WEB, agent_id="agent-2")
    _seed_message(repo, a1.id, _BASE + timedelta(minutes=1))
    _seed_message(repo, a2.id, _BASE + timedelta(minutes=2))

    rows = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), agent_id="agent-1", limit=50)

    assert [r["id"] for r in rows] == [a1.id]


def test_list_completed_between_keyset_pages_three_pages_of_two(repo):
    sessions = [repo.create_session(user_email="u@x.com", surface=Surface.WEB) for _ in range(6)]
    for i, s in enumerate(sessions, start=1):
        _seed_message(repo, s.id, _BASE + timedelta(minutes=i))

    seen: list[str] = []
    after = None
    pages = 0
    while True:
        page = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), limit=2, after=after)
        if not page:
            break
        pages += 1
        seen.extend(r["id"] for r in page)
        last = page[-1]
        after = (last["last_message_at"], last["id"])
        if len(page) < 2:
            break

    assert pages == 3
    assert seen == [s.id for s in sessions]  # ascending order, no dupes/gaps


def test_list_completed_between_after_is_exclusive(repo):
    s1 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    s2 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    _seed_message(repo, s1.id, _BASE + timedelta(minutes=1))
    _seed_message(repo, s2.id, _BASE + timedelta(minutes=2))

    first_page = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), limit=50)
    assert [r["id"] for r in first_page] == [s1.id, s2.id]

    cursor = (first_page[0]["last_message_at"], first_page[0]["id"])
    rest = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), limit=50, after=cursor)
    assert [r["id"] for r in rest] == [s2.id]  # s1 itself never reappears


def test_list_completed_between_leaves_out_a_seeded_system_identity(repo):
    """A session Agnes runs as itself (the semantic drafter's headless
    auto-draft turns) is not part of the corpus -- and the exclusion is in
    the query, not on the returned rows: a ``limit=1`` walk gets the
    person's session as its first page instead of a page of plumbing with
    nothing to advance a watermark past. Case-insensitive, like
    ``is_system_identity``."""
    drafter = repo.create_session(user_email="semantic-drafter@system.local", surface=Surface.API)
    shouty = repo.create_session(user_email="Semantic-Drafter@System.Local", surface=Surface.API)
    person = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    _seed_message(repo, drafter.id, _BASE + timedelta(minutes=1))
    _seed_message(repo, shouty.id, _BASE + timedelta(minutes=2))
    _seed_message(repo, person.id, _BASE + timedelta(minutes=3))

    rows = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), limit=50)
    assert [r["id"] for r in rows] == [person.id]

    first_page = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), limit=1)
    assert [r["id"] for r in first_page] == [person.id]


def test_list_recently_active_leaves_out_a_seeded_system_identity(repo):
    """The chat-export sweep's candidate query. Its cap is applied in the
    query, so a system identity's sessions must be gone BEFORE it: with
    ``limit=1`` and a NEWER drafter session, the analyst's session is still
    the page -- otherwise a run of drafter turns would starve every older
    analyst session the kill hook missed out of the sweep for good."""
    person = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    drafter = repo.create_session(user_email="semantic-drafter@system.local", surface=Surface.API)
    _seed_message(repo, person.id, _BASE + timedelta(minutes=1))
    _seed_message(repo, drafter.id, _BASE + timedelta(minutes=2))  # newer than the person's

    assert [s.id for s in repo.list_recently_active(limit=1)] == [person.id]
    assert [s.id for s in repo.list_recently_active(limit=50)] == [person.id]


def test_list_completed_between_leaves_out_a_kind_system_row_not_on_the_list(repo):
    """The Postgres half of the predicate: a ``users.kind='system'`` row is
    out even when its address is not on the canonical list. The frozen
    DuckDB ``users`` table has no ``kind`` column, so there the list IS the
    predicate (the same fallback ``is_system_identity`` takes)."""
    if not hasattr(repo, "_engine"):
        pytest.skip("users.kind is Postgres-only; the DuckDB side matches the e-mail list alone")
    from src.repositories.users_pg import UsersPgRepository

    users = UsersPgRepository(repo._engine)
    users.create(id="robot-1", email="robot@internal.example", name="Robot")
    users.mark_system_identity("robot-1")
    users.create(id="person-1", email="u@x.com", name="Person")

    robot = repo.create_session(user_email="robot@internal.example", surface=Surface.API)
    person = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    _seed_message(repo, robot.id, _BASE + timedelta(minutes=1))
    _seed_message(repo, person.id, _BASE + timedelta(minutes=2))

    rows = repo.list_completed_between(_BASE, _BASE + timedelta(hours=1), limit=50)
    assert [r["id"] for r in rows] == [person.id]


# ── list_sessions: filters, keyset boundary and limit (Devin #2529 round 9) ──
#
# The route used to load the caller's WHOLE history and slice a page out of it
# in Python. Both backends now answer one page per page, from the same
# ordering, with the same NULL placement — which is exactly the kind of
# dialect detail (`NULLS LAST` vs a COALESCE sentinel) this file exists to
# keep identical.


def _session_key(s) -> tuple:
    return (s.pinned_at, s.last_message_at, s.started_at, s.id)


def test_list_sessions_limit_returns_the_first_page_in_order(repo):
    made = [repo.create_session(user_email="u@x.com", surface=Surface.WEB, title=f"s{i}") for i in range(5)]
    assert len(made) == 5
    page = repo.list_sessions("u@x.com", limit=2)
    whole = repo.list_sessions("u@x.com")
    assert [s.id for s in page] == [s.id for s in whole[:2]]


def test_list_sessions_after_resumes_strictly_after_the_boundary(repo):
    for i in range(5):
        repo.create_session(user_email="u@x.com", surface=Surface.WEB, title=f"s{i}")
    whole = repo.list_sessions("u@x.com")
    boundary = whole[1]
    rest = repo.list_sessions("u@x.com", after=_session_key(boundary))
    assert [s.id for s in rest] == [s.id for s in whole[2:]]
    assert boundary.id not in {s.id for s in rest}


def test_list_sessions_pages_to_exhaustion_without_repeats(repo):
    for i in range(7):
        repo.create_session(user_email="u@x.com", surface=Surface.WEB, title=f"s{i}")
    seen: list[str] = []
    after = None
    for _ in range(10):
        page = repo.list_sessions("u@x.com", after=after, limit=3)
        if not page:
            break
        seen.extend(s.id for s in page)
        after = _session_key(page[-1])
    assert len(seen) == 7
    assert len(set(seen)) == 7
    assert seen == [s.id for s in repo.list_sessions("u@x.com")]


def test_list_sessions_orders_pinned_first_then_recency_on_both_backends(repo):
    plain = repo.create_session(user_email="u@x.com", surface=Surface.WEB, title="plain")
    pinned = repo.create_session(user_email="u@x.com", surface=Surface.WEB, title="pinned")
    repo.set_pinned(pinned.id, True)
    rows = repo.list_sessions("u@x.com")
    assert rows[0].id == pinned.id, "a pinned conversation leads the list"
    assert {s.id for s in rows} == {plain.id, pinned.id}
    # And the keyset boundary agrees with that order: paging past the pinned
    # row must yield the unpinned one, never the other way round.
    assert [s.id for s in repo.list_sessions("u@x.com", after=_session_key(rows[0]))] == [plain.id]


def test_list_sessions_archived_only_and_include_archived_are_distinct(repo):
    live = repo.create_session(user_email="u@x.com", surface=Surface.WEB, title="live")
    gone = repo.create_session(user_email="u@x.com", surface=Surface.WEB, title="gone")
    repo.archive_session(gone.id)

    assert {s.id for s in repo.list_sessions("u@x.com")} == {live.id}
    assert {s.id for s in repo.list_sessions("u@x.com", include_archived=True)} == {live.id, gone.id}
    assert {s.id for s in repo.list_sessions("u@x.com", archived_only=True)} == {gone.id}
    # `archived_only` must not need `include_archived` to be passed as well —
    # the route asks for exactly one of the three lists.
    assert {s.id for s in repo.list_sessions("u@x.com", archived_only=True, include_archived=False)} == {gone.id}


# ── hard_delete_session(require_archived=...) (Devin #2529 round 10) ────────
#
# The permanent-delete precondition cannot live in the route: the awaited
# sandbox teardown sits between "is it archived" and "delete it", so a restore
# can land in the gap. The condition therefore rides the DELETE itself, and
# both backends must answer the same way.


def test_hard_delete_requires_archived_refuses_a_live_session(repo):
    # No messages here: this file's `repo` is the SESSION repository on
    # Postgres (messages live in their own sibling, covered by
    # `test_chat_messages_contract.py`), so the session row alone is what
    # both backends must agree about.
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)

    assert repo.hard_delete_session(s.id, require_archived=True) is False
    assert repo.get_session(s.id) is not None, "a live conversation must survive the refusal"


def test_hard_delete_requires_archived_deletes_an_archived_session(repo):
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.archive_session(s.id)

    assert repo.hard_delete_session(s.id, require_archived=True) is True
    assert repo.get_session(s.id) is None


def test_hard_delete_without_the_condition_still_deletes_a_live_session(repo):
    """The web Chats page deliberately deletes live conversations."""
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    assert repo.hard_delete_session(s.id) is True
    assert repo.get_session(s.id) is None


def test_hard_delete_requires_archived_is_honest_about_a_missing_row(repo):
    assert repo.hard_delete_session("chat_nowhere", require_archived=True) is False
    assert repo.hard_delete_session("chat_nowhere") is False


def _message_count(repo, session_id: str, on_postgres: bool) -> int:
    if not on_postgres:
        return len(repo.list_messages(session_id))
    with repo._engine.connect() as conn:  # noqa: SLF001 - test-only read
        return int(
            conn.execute(
                sa.text("SELECT COUNT(*) FROM chat_messages WHERE session_id = :sid"), {"sid": session_id}
            ).scalar()
            or 0
        )


# ---------------------------------------------------------------------------
# find_profile_session — the artifact-bound Discuss lookup (#2983):
# `subject_aliases` + `artifact_bound`. PG stores the binding; the frozen
# DuckDB backend refuses it and answers None to the lookup.
# ---------------------------------------------------------------------------

_BOUND = {"kind": "artifact_chat", "artifact_id": "shr_abc", "agent_id": None, "pin_fingerprint": None}


def _is_duckdb(repo) -> bool:
    from app.chat.persistence import ChatRepository

    return isinstance(repo, ChatRepository)


def _create_bound(repo, *, subject="shr_abc", user="reader@x.com"):
    return repo.create_session(
        user_email=user,
        surface=Surface.WEB,
        profile="artifact-discuss",
        profile_subject_id=subject,
        profile_context={**_BOUND, "artifact_id": subject},
    )


def test_a_bound_discuss_binding_is_stored_on_pg_and_refused_on_duckdb(repo):
    from src.repositories import RequiresPostgresBackend

    if _is_duckdb(repo):
        with pytest.raises(RequiresPostgresBackend):
            _create_bound(repo)
        assert repo.list_sessions("reader@x.com", include_profiled=True) == []
        return
    s = _create_bound(repo)
    assert repo.get_session(s.id).profile_context == _BOUND


def test_the_bound_lookup_matches_aliases_and_answers_the_newest(repo):
    if _is_duckdb(repo):
        assert (
            repo.find_profile_session(
                "reader@x.com", "artifact-discuss", "shr_abc", subject_aliases=["art-1"], artifact_bound=True
            )
            is None
        )
        return
    older = _create_bound(repo, subject="shr_abc")
    newer = _create_bound(repo, subject="art-1")
    for subject, aliases in (("shr_abc", ["art-1"]), ("art-1", ["shr_abc"])):
        found = repo.find_profile_session(
            "reader@x.com", "artifact-discuss", subject, subject_aliases=aliases, artifact_bound=True
        )
        assert found is not None and found.id == newer.id
    alone = repo.find_profile_session("reader@x.com", "artifact-discuss", "shr_abc", artifact_bound=True)
    assert alone is not None and alone.id == older.id


def test_the_bound_lookup_never_answers_an_unbound_or_foreign_row(repo):
    # An unbound Discuss conversation (no binding) exists on both backends.
    repo.create_session(
        user_email="reader@x.com", surface=Surface.WEB, profile="artifact-discuss", profile_subject_id="shr_abc"
    )
    if not _is_duckdb(repo):
        _create_bound(repo, user="someone.else@x.com")
    assert repo.find_profile_session("reader@x.com", "artifact-discuss", "shr_abc", artifact_bound=True) is None


def test_the_designer_lookup_answers_the_newest_on_pg_and_nothing_on_duckdb(repo):
    made = repo.create_session(
        user_email="editor@x.com", surface=Surface.WEB, profile="workflow-designer", profile_subject_id="wf-1"
    )
    found = repo.find_profile_sessions("editor@x.com", "workflow-designer", "wf-1")
    assert [s.id for s in found] == ([] if _is_duckdb(repo) else [made.id])
    assert repo.find_profile_sessions("someone.else@x.com", "workflow-designer", "wf-1") == []


_INVALID_SESSION_IDS = ["..", "a/b", "a\\b", ".hidden", "x" * 129, "chat\x00x", "chat_abc\n"]


def _session_count(repo) -> int:
    if hasattr(repo, "_conn") and repo._conn is not None:
        return repo._conn.execute("SELECT COUNT(*) FROM chat_sessions").fetchone()[0]
    with repo._engine.connect() as conn:
        return conn.execute(sa.text("SELECT COUNT(*) FROM chat_sessions")).scalar_one()


@pytest.fixture(params=["duckdb", "pg"])
def fork_repo(request, tmp_path):
    if request.param == "duckdb":
        repo = _make_duckdb_repo(tmp_path)
        return repo, repo
    from src.repositories.chat_session_participants_pg import ChatSessionParticipantPgRepository

    sessions = _make_pg_repo(request.getfixturevalue("pg_engine_at_head"))
    return sessions, ChatSessionParticipantPgRepository(sessions._engine)


@pytest.mark.parametrize("bad", _INVALID_SESSION_IDS)
def test_create_session_refuses_an_unsafe_session_id(repo, bad):
    with pytest.raises(ValueError):
        repo.create_session(user_email="u@x.com", surface=Surface.WEB, session_id=bad)
    assert _session_count(repo) == 0


def test_create_session_accepts_both_minted_id_shapes(repo):
    minted = f"chat_{uuid.uuid4().hex[:12]}"
    engine = str(uuid.uuid4())
    assert repo.create_session(user_email="u@x.com", surface=Surface.WEB, session_id=minted).id == minted
    assert repo.create_session(user_email="u@x.com", surface=Surface.WEB, session_id=engine).id == engine


@pytest.mark.parametrize("bad", _INVALID_SESSION_IDS)
def test_fork_methods_refuse_an_unsafe_session_id(fork_repo, bad):
    sessions, forks = fork_repo
    s0 = sessions.create_session(user_email="o@x.com", surface=Surface.WEB)
    with pytest.raises(ValueError):
        forks.fork_session_as_co_session(
            s0.id,
            owner_email="o@x.com",
            owner_user_id="o1",
            invitee_email="i@x.com",
            invitee_user_id="i1",
            session_id=bad,
        )
    assert _session_count(sessions) == 1
    co = forks.fork_session_as_co_session(
        s0.id, owner_email="o@x.com", owner_user_id="o1", invitee_email="i@x.com", invitee_user_id="i1"
    )
    with pytest.raises(ValueError):
        forks.fork_co_session_to_private(source_session_id=co.id, owner_email="i@x.com", session_id=bad)
    assert _session_count(sessions) == 2


def test_fork_methods_accept_a_minted_uuid(fork_repo):
    sessions, forks = fork_repo
    s0 = sessions.create_session(user_email="o@x.com", surface=Surface.WEB)
    co_id, private_id = str(uuid.uuid4()), str(uuid.uuid4())
    co = forks.fork_session_as_co_session(
        s0.id,
        owner_email="o@x.com",
        owner_user_id="o1",
        invitee_email="i@x.com",
        invitee_user_id="i1",
        session_id=co_id,
    )
    assert co.id == co_id
    assert forks.fork_co_session_to_private(source_session_id=co.id, owner_email="i@x.com", session_id=private_id) == (
        private_id
    )


def test_list_delegated_children_follows_the_link_only_where_it_is_stored(repo, request):
    parent = repo.create_session(user_email="u@x.com", surface=Surface.API, agent_id="a1")
    child = repo.create_session(user_email="u@x.com", surface=Surface.API, agent_id="a2", delegated_from=parent.id)
    repo.create_session(user_email="other@x.com", surface=Surface.API, agent_id="a2", delegated_from=parent.id)
    repo.create_session(user_email="u@x.com", surface=Surface.API, agent_id="a2")

    found = repo.list_delegated_children(parent.id, "u@x.com")

    if request.node.callspec.params["repo"] == "pg":
        assert [s.id for s in found] == [child.id]
        assert repo.list_delegated_children(parent.id, "u@x.com", limit=0) == []
    else:
        assert found == []
    assert repo.list_delegated_children("no-such-parent", "u@x.com") == []


def _participants(repo):
    if hasattr(repo, "add_session_participant"):
        return repo
    from src.repositories.chat_session_participants_pg import ChatSessionParticipantPgRepository

    return ChatSessionParticipantPgRepository(repo._engine)


def test_openable_session_ids_is_owner_or_live_participant(repo):
    mine = repo.create_session(user_email="me@x.com", surface=Surface.WEB)
    joined = repo.create_session(user_email="other@x.com", surface=Surface.WEB)
    left = repo.create_session(user_email="other@x.com", surface=Surface.WEB)
    foreign = repo.create_session(user_email="other@x.com", surface=Surface.WEB)
    participants = _participants(repo)
    participants.add_session_participant(session_id=joined.id, user_email="me@x.com", user_id="u_me", role="driver")
    participants.add_session_participant(session_id=left.id, user_email="me@x.com", user_id="u_me", role="driver")
    participants.remove_participant(left.id, "me@x.com")
    ids = [mine.id, joined.id, left.id, foreign.id, "chat_missing"]
    assert repo.openable_session_ids(ids, "me@x.com") == {mine.id, joined.id}
    assert repo.openable_session_ids(ids, "other@x.com") == {joined.id, left.id, foreign.id}
    assert repo.openable_session_ids([], "me@x.com") == set()


def test_runtime_migration_inventory_includes_archived_and_ownerless_user_rows(repo):
    first = repo.create_session(user_email="former-owner@example.test", surface=Surface.WEB)
    second = repo.create_session(user_email="channel-seat@example.test", surface=Surface.WEB)
    repo.archive_session(first.id)
    rows = {row.id: row for row in repo.list_runtime_migration_sessions()}
    assert rows[first.id].archived is True
    assert rows[second.id].user_email == "channel-seat@example.test"


def test_list_agent_sessions_is_scoped_and_newest_first(repo):
    first = repo.create_session(user_email="u@x.com", surface=Surface.WEB, agent_id="a1")
    second = repo.create_session(user_email="u@x.com", surface=Surface.WEB, agent_id="a1")
    repo.create_session(user_email="u@x.com", surface=Surface.WEB, agent_id="a2")
    repo.create_session(user_email="other@x.com", surface=Surface.WEB, agent_id="a1")
    repo.archive_session(first.id)
    ids = [s.id for s in repo.list_agent_sessions("u@x.com", "a1")]
    assert ids == [second.id, first.id]
    assert repo.list_agent_sessions("u@x.com", "missing") == []


def test_agent_was_used_by_anyones_message_to_it(repo):
    repo.create_session(user_email="owner@x.com", surface=Surface.WEB, agent_id="a1")
    assert repo.agent_was_used("a1") is False
    grantee = repo.create_session(user_email="grantee@x.com", surface=Surface.WEB, agent_id="a1")
    _seed_message(repo, grantee.id, _BASE)
    assert repo.agent_was_used("a1") is True
    assert repo.agent_was_used("a2") is False


def test_runner_protocol_proof_matches_current_refs_and_survives_only_reuse(repo):
    session = repo.create_session(user_email="protocol@x.com", surface=Surface.WEB)
    repo.set_sandbox_ref(session.id, sandbox_id="same-name", runner_pid=1, fresh_runner=True)
    assert repo.get_session(session.id).relay_protocol_version is None
    assert repo.confirm_runner_protocol(session.id, sandbox_id="old-name", runner_pid=1, version=2) is False
    assert repo.confirm_runner_protocol(session.id, sandbox_id="same-name", runner_pid=9, version=2) is False
    assert repo.confirm_runner_protocol(session.id, sandbox_id="same-name", runner_pid=1, version=2) is True
    assert repo.get_session(session.id).relay_protocol_version == 2
    repo.set_sandbox_ref(session.id, sandbox_id="same-name", runner_pid=1)
    assert repo.get_session(session.id).relay_protocol_version == 2
    repo.set_sandbox_ref(session.id, sandbox_id="same-name", runner_pid=1, fresh_runner=True)
    assert repo.get_session(session.id).relay_protocol_version is None
    assert repo.confirm_runner_protocol(session.id, sandbox_id="same-name", runner_pid=1, version=1) is True
    assert repo.get_session(session.id).relay_protocol_version == 1
    repo.set_sandbox_ref(session.id, sandbox_id="replacement", runner_pid=1)
    assert repo.get_session(session.id).relay_protocol_version is None

    assert not repo.compare_and_set_runner_ref(
        session.id, sandbox_id="candidate", runner_pid=1, expected_sandbox_id="wrong", expected_runner_pid=1
    )
    assert repo.compare_and_set_runner_ref(
        session.id, sandbox_id="candidate", runner_pid=1, expected_sandbox_id="replacement", expected_runner_pid=1
    )
    repo.set_sandbox_ref(session.id, sandbox_id="newer", runner_pid=1, fresh_runner=True)
    assert not repo.compare_and_set_runner_ref(
        session.id, sandbox_id=None, runner_pid=None, expected_sandbox_id="candidate", expected_runner_pid=1
    )
    assert repo.get_session(session.id).sandbox_id == "newer"


def test_gateway_publication_refuses_native_attestation_and_duckdb_mutation(repo, request):
    session = repo.create_session(user_email="gateway@example.test", surface=Surface.WEB)
    pg = request.node.callspec.params["repo"] == "pg"
    ref = "copilot-gateway:" + "a" * 32
    owner = {"owner_gateway": "gateway-owner", "owner_generation": 1}
    if pg:
        from src.repositories.chat_turns_pg import ChatTurnsPgRepository

        assert ChatTurnsPgRepository(repo._engine).acquire_owner(session.id, "gateway-owner", 60) == 1
    before = repo.get_session(session.id)
    assert repo.reserve_gateway_ref(
        session.id, executor_ref=ref, expected_ref=(None, None, None), capacity=1, **owner
    ) == ("reserved" if pg else "fenced")
    assert repo.bind_gateway_pid(session.id, executor_ref=ref, runner_pid=42, **owner) is pg
    published = repo.get_session(session.id)
    if pg:
        assert (published.sandbox_id, published.runner_pid, published.relay_protocol_version) == (ref, 42, 5)
    else:
        assert published == before
    repo.set_sandbox_ref(session.id, sandbox_id=ref, runner_pid=42, fresh_runner=True)
    before = repo.get_session(session.id)
    assert (
        repo.confirm_runner_protocol(session.id, sandbox_id=ref, runner_pid=42, version=3, **(owner if pg else {}))
        is False
    )
    assert repo.get_session(session.id) == before


def test_fixed_protocol_cannot_be_downgraded_without_replacing_refs(repo, request):
    session = repo.create_session(user_email="fixed@example.test", surface=Surface.WEB)
    pg = request.node.callspec.params["repo"] == "pg"
    owner = {}
    if pg:
        from src.repositories.chat_turns_pg import ChatTurnsPgRepository

        turns = ChatTurnsPgRepository(repo._engine)
        generation = turns.acquire_owner(session.id, "fixed-owner", 60)
        owner = {"owner_gateway": "fixed-owner", "owner_generation": generation}
    assert (
        repo.compare_and_set_runner_ref(
            session.id,
            sandbox_id="fixed-box",
            runner_pid=4,
            expected_sandbox_id=None,
            expected_runner_pid=None,
            new_protocol_version=0,
            **owner,
        )
        is pg
    )
    if not pg:
        assert repo.get_session(session.id).relay_protocol_version is None
        return
    assert repo.get_session(session.id).relay_protocol_version == 0
    assert not repo.confirm_runner_protocol(session.id, sandbox_id="fixed-box", runner_pid=4, version=2, **owner)
    assert not repo.confirm_runner_protocol(session.id, sandbox_id="fixed-box", runner_pid=4, version=0, **owner)
    assert repo.confirm_runner_protocol(session.id, sandbox_id="fixed-box", runner_pid=4, version=4, **owner)
    for version in (2, 3):
        assert not repo.confirm_runner_protocol(
            session.id, sandbox_id="fixed-box", runner_pid=4, version=version, **owner
        )
    assert repo.get_session(session.id).relay_protocol_version == 4
    assert not repo.confirm_runner_protocol(
        session.id, sandbox_id="fixed-box", runner_pid=4, version=4, require_not_quiescing=True
    )
    assert (
        repo.hold_runner_owner(session.id, lock_ref=("fixed-box", 4, 4), retirement=True, require_expired=True, **owner)
        is None
    )
    with repo._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_owner SET lease_expires_at = now() - interval '1 second' WHERE chat_id = :id"),
            {"id": session.id},
        )
    claim = repo.hold_runner_owner(
        session.id, lock_ref=("fixed-box", 4, 4), retirement=True, require_expired=True, **owner
    )
    assert claim is not None
    try:
        assert not claim.retirement_intent_matches()
        assert not claim.clear_retired_ref()
        assert claim.commit_retirement_intent()
    finally:
        claim.release()
    current_owner = turns.get_owner(session.id)
    assert (current_owner["quiesce_generation"], current_owner["quiesce_sandbox_id"]) == (generation, "fixed-box")
    claim = repo.hold_runner_owner(
        session.id, lock_ref=("fixed-box", 4, 4), retirement=True, require_expired=True, **owner
    )
    assert claim is not None
    try:
        assert claim.retirement_intent_matches()
        assert claim.clear_retired_ref()
    finally:
        claim.release()
    assert repo.get_session(session.id).sandbox_id is None
    current_owner = turns.get_owner(session.id)
    assert (current_owner["quiesce_generation"], current_owner["quiesce_sandbox_id"]) == (None, None)


def test_runner_protocol_proof_rejects_previous_gateway_with_identical_refs(pg_engine_at_head):
    from src.repositories.chat_turns_pg import ChatTurnsPgRepository

    repo = _make_pg_repo(pg_engine_at_head)
    turns = ChatTurnsPgRepository(pg_engine_at_head)
    session = repo.create_session(user_email="u@example.com", surface=Surface.WEB)
    repo.set_sandbox_ref(session.id, sandbox_id="same-container", runner_pid=1, fresh_runner=True)
    generation = turns.acquire_owner(session.id, "old", 60)
    assert repo.confirm_runner_protocol(
        session.id,
        sandbox_id="same-container",
        runner_pid=1,
        version=2,
        owner_gateway="old",
        owner_generation=generation,
    )
    assert turns.release_owner(session.id, "old", generation)
    assert repo.compare_and_set_runner_ref(
        session.id,
        sandbox_id="same-container",
        runner_pid=1,
        expected_sandbox_id="same-container",
        expected_runner_pid=1,
        expected_protocol_version=2,
    )
    assert repo.confirm_runner_protocol(session.id, sandbox_id="same-container", runner_pid=1, version=2)
    assert not repo.confirm_runner_protocol(
        session.id,
        sandbox_id="same-container",
        runner_pid=1,
        version=2,
        owner_gateway="old",
        owner_generation=generation,
    )
    replacement = turns.acquire_owner(session.id, "new", 60)
    assert replacement > generation
    repo.set_sandbox_ref(session.id, sandbox_id="same-container", runner_pid=1, fresh_runner=True)
    assert not repo.confirm_runner_protocol(
        session.id,
        sandbox_id="same-container",
        runner_pid=1,
        version=2,
        owner_gateway="old",
        owner_generation=generation,
    )
    assert repo.get_session(session.id).relay_protocol_version is None
    assert not repo.confirm_runner_protocol(session.id, sandbox_id="same-container", runner_pid=1, version=2)
    assert not repo.compare_and_set_runner_ref(
        session.id,
        sandbox_id="unowned-candidate",
        runner_pid=1,
        expected_sandbox_id="same-container",
        expected_runner_pid=1,
    )
    assert repo.confirm_runner_protocol(
        session.id,
        sandbox_id="same-container",
        runner_pid=1,
        version=2,
        owner_gateway="new",
        owner_generation=replacement,
    )

    assert not repo.compare_and_set_runner_ref(
        session.id,
        sandbox_id="candidate",
        runner_pid=1,
        expected_sandbox_id="same-container",
        expected_runner_pid=1,
        owner_gateway="old",
        owner_generation=generation,
    )
    assert repo.get_session(session.id).relay_protocol_version == 2

    import threading
    from concurrent.futures import ThreadPoolExecutor

    from tests._wait import wait_until

    claim = repo.hold_runner_owner(session.id, owner_gateway="new", owner_generation=replacement)
    assert claim is not None
    attempting = threading.Event()
    blocked_pid = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO chat_owner"):
            blocked_pid.append(conn.connection.driver_connection.info.backend_pid)
            attempting.set()

    def blocked():
        if not blocked_pid:
            return False
        with pg_engine_at_head.connect() as conn:
            return conn.execute(
                sa.text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": blocked_pid[0]}
            ).scalar_one()

    sa.event.listen(pg_engine_at_head, "before_cursor_execute", observe)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            successor = pool.submit(turns.acquire_owner, session.id, "new", 60)
            try:
                assert attempting.wait(2)
                assert wait_until(blocked)
            finally:
                claim.release()
            assert successor.result(timeout=3) > replacement
    finally:
        sa.event.remove(pg_engine_at_head, "before_cursor_execute", observe)


def test_teams_threads_list_the_open_sessions_of_a_conversation(pg_engine_at_head):
    from src.repositories.teams_threads_pg import TeamsThreadsPgRepository

    sessions = _make_pg_repo(pg_engine_at_head)
    threads = TeamsThreadsPgRepository(pg_engine_at_head)
    first = sessions.create_session(user_email="a@x.com", surface=Surface.TEAMS_THREAD)
    second = sessions.create_session(user_email="b@x.com", surface=Surface.TEAMS_THREAD)
    thread = "19:c@thread.tacv2;messageid=1"
    threads.record(chat_id=first.id, conversation_id=thread, user_email="a@x.com")
    threads.record(chat_id=first.id, conversation_id=thread, user_email="a@x.com")
    threads.record(chat_id=second.id, conversation_id=thread, user_email="b@x.com")
    assert sorted((s.chat_id, s.user_email) for s in threads.open_sessions(thread)) == sorted(
        [(first.id, "a@x.com"), (second.id, "b@x.com")]
    )
    assert threads.open_sessions("19:c@thread.tacv2;messageid=2") == []
    sessions.archive_session(first.id)
    assert [s.chat_id for s in threads.open_sessions(thread)] == [second.id]
