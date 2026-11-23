"""Cross-engine contract for ``ChatMessagePgRepository.list_for_sessions``
and ``list_messages``.

Parametrises over [DuckDB ``ChatRepository``, Postgres
``ChatMessagePgRepository``] -- a frozen pre-A3 pair (see CLAUDE.md, "Dual-
backend discipline"). ``append_message`` and ``turn_id`` already have
dedicated coverage in ``tests/db_pg/test_chat_messages_turn_id_pg.py``; this
file covers the bulk-by-session-id read the conversation-corpus export uses
(design 2026-09-08 §3.12) -- grouping, within-session ordering, and the
empty-input short-circuit -- plus ``list_messages``'s own pagination cursor,
including the page-boundary tie fix (both backends order/resume on
``(created_at, id)``, never ``created_at`` alone).

Follows the pattern of ``test_chat_sessions_contract.py``.
"""

from __future__ import annotations

from datetime import UTC
from pathlib import Path

import pytest

from app.chat.types import Surface
from tests._system_db import migrated_system_db

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_duckdb_repo(tmp_path):
    from app.chat.persistence import ChatRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return ChatRepository(conn)


class _PgChatFacade:
    """Bundles ``ChatMessagePgRepository`` + ``ChatSessionPgRepository``
    behind the ``create_session``/``append_message``/``list_for_sessions``
    surface DuckDB's ``ChatRepository`` exposes natively on one object --
    so the parametrized tests below call identical methods on both
    backends."""

    def __init__(self, engine):
        from src.repositories.chat_messages_pg import ChatMessagePgRepository
        from src.repositories.chat_sessions_pg import ChatSessionPgRepository

        self._messages = ChatMessagePgRepository(engine)
        self._sessions = ChatSessionPgRepository(engine)

    def create_session(self, **kwargs):
        return self._sessions.create_session(**kwargs)

    def append_message(self, **kwargs):
        return self._messages.append_message(**kwargs)

    def update_steering_outcome(self, *args, **kwargs):
        return self._messages.update_steering_outcome(*args, **kwargs)

    def list_for_sessions(self, session_ids):
        return self._messages.list_for_sessions(session_ids)

    def latest_message_heads(self, session_ids, **kwargs):
        return self._messages.latest_message_heads(session_ids, **kwargs)

    def conversation_heads(self, session_ids, **kwargs):
        return self._messages.conversation_heads(session_ids, **kwargs)

    def has_turn(self, session_id, turn_id):
        return self._messages.has_turn(session_id, turn_id)

    def latest_turn_id(self, session_id, **kwargs):
        return self._messages.latest_turn_id(session_id, **kwargs)

    def list_messages(self, session_id, *, after_id=None, limit=500):
        return self._messages.list_messages(session_id, after_id=after_id, limit=limit)

    def has_message(self, session_id, message_id, **kwargs):
        return self._messages.has_message(session_id, message_id, **kwargs)

    def delete_message(self, session_id, message_id):
        return self._messages.delete_message(session_id, message_id)

    def get_session(self, session_id):
        return self._sessions.get_session(session_id)

    def list_messages_for_turn(self, session_id, turn_id, *, after_id=None, limit=500):
        return self._messages.list_messages_for_turn(session_id, turn_id, after_id=after_id, limit=limit)

    def turn_has_message(self, session_id, turn_id, message_id):
        return self._messages.turn_has_message(session_id, turn_id, message_id)

    def daily_usage_by_model(self, user_email):
        return self._messages.daily_usage_by_model(user_email)


def _make_pg_repo(pg_engine_at_head):
    return _PgChatFacade(pg_engine_at_head)


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path):
    if request.param == "duckdb":
        return _make_duckdb_repo(tmp_path)
    return _make_pg_repo(request.getfixturevalue("pg_engine_at_head"))


def test_list_for_sessions_groups_by_session_ordered_oldest_first(repo):
    s1 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    s2 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.append_message(session_id=s1.id, role="user", content="first")
    repo.append_message(session_id=s1.id, role="assistant", content="second")
    repo.append_message(session_id=s2.id, role="user", content="other-session")

    by_session = repo.list_for_sessions([s1.id, s2.id])

    assert set(by_session.keys()) == {s1.id, s2.id}
    assert [m.content for m in by_session[s1.id]] == ["first", "second"]  # oldest first
    assert [m.content for m in by_session[s2.id]] == ["other-session"]


def test_list_for_sessions_omits_sessions_with_no_messages(repo):
    s1 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.append_message(session_id=s1.id, role="user", content="hi")

    by_session = repo.list_for_sessions([s1.id, "no-such-session"])

    assert set(by_session.keys()) == {s1.id}


def test_list_for_sessions_empty_input_returns_empty_dict(repo):
    s1 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.append_message(session_id=s1.id, role="user", content="hi")

    assert repo.list_for_sessions([]) == {}


def test_latest_message_heads_reads_each_sessions_newest_spoken_message(repo):
    s1 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    s2 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    s3 = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.append_message(session_id=s1.id, role="user", content="question")
    repo.append_message(session_id=s1.id, role="assistant", content="answer " * 20)
    repo.append_message(session_id=s1.id, role="tool", content="tool output")
    repo.append_message(session_id=s1.id, role="assistant", content="  ")
    repo.append_message(session_id=s2.id, role="user", content="only question")

    heads = repo.latest_message_heads([s1.id, s2.id, s3.id], chars=12)

    assert heads == {s1.id: "answer answe", s2.id: "only questio"}
    assert repo.latest_message_heads([]) == {}


def test_conversation_heads_reads_first_question_count_and_last_speaker(repo):
    from app.chat.types import ConversationHead

    answered = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    unanswered = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    empty = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.append_message(session_id=answered.id, role="user", content="Which region sells more?")
    repo.append_message(session_id=answered.id, role="assistant", content="North.")
    repo.append_message(session_id=answered.id, role="user", content="And last year?")
    repo.append_message(session_id=answered.id, role="assistant", content="South.")
    repo.append_message(session_id=answered.id, role="user", content="And the year before?")
    repo.append_message(session_id=answered.id, role="assistant", content="East.")
    repo.append_message(session_id=answered.id, role="tool", content="tool output")
    repo.append_message(session_id=answered.id, role="assistant", content="  ")
    repo.append_message(session_id=unanswered.id, role="user", content="Summarize a document")
    repo.append_message(session_id=empty.id, role="assistant", content="  ")
    greeted = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.append_message(session_id=greeted.id, role="assistant", content="Hi, what can I do?")

    heads = repo.conversation_heads([answered.id, unanswered.id, empty.id, greeted.id], chars=12)

    assert heads == {
        answered.id: ConversationHead(first_question="Which region", questions=2, last_speaker="assistant"),
        unanswered.id: ConversationHead(first_question="Summarize a ", questions=1, last_speaker="user"),
        greeted.id: ConversationHead(first_question="", questions=0, last_speaker="assistant"),
    }
    assert repo.conversation_heads([]) == {}


def test_has_turn_vouches_only_for_the_sessions_own_turns(repo, request):
    """``has_turn`` is the feedback endpoint's ownership check. Postgres
    answers from ``chat_messages.turn_id``; the frozen DuckDB backend has no
    such column (``append_message`` drops ``turn_id``) and therefore answers
    ``False`` for every turn -- fail closed, never "cannot check, so allow".
    """
    from app.chat.types import Surface

    mine = repo.create_session(user_email="a@test.com", surface=Surface.WEB)
    other = repo.create_session(user_email="b@test.com", surface=Surface.WEB)
    repo.append_message(session_id=mine.id, role="user", content="hello", turn_id="t-mine")
    repo.append_message(session_id=other.id, role="user", content="hi", turn_id="t-other")

    assert repo.has_turn(mine.id, "t-other") is False
    assert repo.has_turn(mine.id, "t-nowhere") is False
    assert repo.has_turn("", "t-mine") is False
    on_postgres = request.node.callspec.params["repo"] == "pg"
    assert repo.has_turn(mine.id, "t-mine") is on_postgres


def test_latest_turn_id_is_the_newest_turn_inside_the_window(repo, request):
    """``latest_turn_id`` is the external-outcome endpoint's lookup: the
    newest turn of the session written inside ``[since, until]``, optionally
    restricted to ``among``. Answered by one indexed query rather than by
    paging the session's tail — a run whose turns sit behind more than a
    page of later messages must still resolve. The frozen DuckDB backend has
    no ``turn_id`` column and answers ``None`` (fail closed, like
    ``has_turn``)."""
    from datetime import UTC, datetime, timedelta

    base = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
    s = repo.create_session(user_email="a@test.com", surface=Surface.WEB)
    other = repo.create_session(user_email="b@test.com", surface=Surface.WEB)
    ids = {}
    for i, turn in enumerate(["t1", "t2", "t3"]):
        ids[turn] = repo.append_message(session_id=s.id, role="user", content=turn, turn_id=turn).id
    repo.append_message(session_id=other.id, role="user", content="x", turn_id="t-other")
    for i, turn in enumerate(["t1", "t2", "t3"]):
        _force_tied_created_at(repo, [ids[turn]], base + timedelta(minutes=10 * i))

    on_postgres = request.node.callspec.params["repo"] == "pg"
    if not on_postgres:
        assert repo.latest_turn_id(s.id) is None
        return
    assert repo.latest_turn_id(s.id) == "t3"
    assert repo.latest_turn_id(s.id, until=base + timedelta(minutes=15)) == "t2"
    assert repo.latest_turn_id(s.id, since=base + timedelta(minutes=5), until=base + timedelta(minutes=15)) == "t2"
    assert repo.latest_turn_id(s.id, since=base + timedelta(minutes=25)) is None
    assert repo.latest_turn_id(s.id, among=["t1", "t-other"]) == "t1"
    assert repo.latest_turn_id(s.id, among=[]) is None
    assert repo.latest_turn_id("") is None

    # More than a page (500) of later messages must not hide the run's turn.
    import sqlalchemy as sa

    with repo._messages._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_messages (id, session_id, role, content, turn_id, created_at) "
                "SELECT 'bulk-' || g, :s, 'assistant', 'later', 't-later-' || g, "
                ":base + (g || ' seconds')::interval FROM generate_series(1, 600) g"
            ),
            {"s": s.id, "base": base + timedelta(hours=1)},
        )
    assert repo.latest_turn_id(s.id, until=base + timedelta(minutes=30)) == "t3"


def _force_tied_created_at(repo, message_ids, tied_at):
    """Test-only: overwrite ``created_at`` for *message_ids* to the SAME
    value on whichever backend *repo* wraps, simulating the same-millisecond
    write a real workload under load can produce without needing genuinely
    concurrent inserts to land in the same instant."""
    if isinstance(repo, _PgChatFacade):
        import sqlalchemy as sa

        with repo._messages._engine.begin() as conn:
            for message_id in message_ids:
                conn.execute(
                    sa.text("UPDATE chat_messages SET created_at = :ts WHERE id = :id"),
                    {"ts": tied_at, "id": message_id},
                )
    else:
        for message_id in message_ids:
            repo._conn.execute("UPDATE chat_messages SET created_at = ? WHERE id = ?", [tied_at, message_id])


def test_list_messages_pagination_does_not_drop_a_page_boundary_tie(repo):
    """``list_messages``'s cursor resumes on ``after_id``, resolved to that
    row's ``created_at``. Ordering/resuming on ``created_at`` ALONE loses
    the rest of a tie once the cursor lands mid-tie: a page ending on one
    of several same-timestamp rows would resume with ``created_at >
    cutoff``, which skips every sibling that shares the cutoff's exact
    timestamp. Both backends now order and resume on ``(created_at, id)``,
    which makes a position INSIDE a tie representable."""
    from datetime import UTC, datetime

    session = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    m1 = repo.append_message(session_id=session.id, role="user", content="m1")
    m2 = repo.append_message(session_id=session.id, role="user", content="m2")
    m3 = repo.append_message(session_id=session.id, role="user", content="m3")

    tied_at = datetime(2026, 1, 1, tzinfo=UTC)
    _force_tied_created_at(repo, [m1.id, m2.id, m3.id], tied_at)

    # Page through one row at a time -- the adversarial case for a cursor
    # that can only resume "after this timestamp": every row here shares
    # the SAME timestamp, so a tie-blind cursor would return the first row
    # forever (or the tail would never surface).
    page1 = repo.list_messages(session.id, limit=1)
    assert len(page1) == 1
    page2 = repo.list_messages(session.id, after_id=page1[-1].id, limit=1)
    assert len(page2) == 1
    page3 = repo.list_messages(session.id, after_id=page2[-1].id, limit=1)
    assert len(page3) == 1
    page4 = repo.list_messages(session.id, after_id=page3[-1].id, limit=1)
    assert page4 == []  # nothing left -- all three were actually consumed

    seen_ids = [page1[0].id, page2[0].id, page3[0].id]
    assert set(seen_ids) == {m1.id, m2.id, m3.id}, "a page-boundary tie must not drop a message"
    assert len(seen_ids) == len(set(seen_ids)), "a page-boundary tie must not repeat a message"


def test_after_id_from_another_session_is_not_a_cutoff(repo):
    """Devin #2529 round 5: both backends resolved ``after_id`` with an
    UNSCOPED ``SELECT created_at FROM chat_messages WHERE id = ?``, so a
    message id belonging to a DIFFERENT conversation supplied that
    conversation's timestamp as this one's lower bound — the transcript
    silently lost every message older than it. An id that is not this
    session's is simply not a position in it."""
    mine = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    other = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    repo.append_message(session_id=mine.id, role="user", content="mine-old")
    foreign = repo.append_message(session_id=other.id, role="user", content="other-late")
    repo.append_message(session_id=mine.id, role="user", content="mine-new")

    foreign_id = foreign.id if hasattr(foreign, "id") else foreign["id"]
    rows = repo.list_messages(mine.id, after_id=foreign_id)
    assert [m.content for m in rows] == ["mine-old", "mine-new"]


def test_has_message_vouches_only_for_the_sessions_own_messages(repo):
    """The paged route's cursor check — the same shape as ``has_turn``, but
    on columns both backends have, so both must answer identically."""
    mine = repo.create_session(user_email="a@test.com", surface=Surface.WEB)
    other = repo.create_session(user_email="b@test.com", surface=Surface.WEB)
    m = repo.append_message(session_id=mine.id, role="user", content="hello", sender_email="a@test.com")
    o = repo.append_message(session_id=other.id, role="user", content="hi")
    mine_msg = m.id if hasattr(m, "id") else m["id"]
    other_msg = o.id if hasattr(o, "id") else o["id"]

    assert repo.has_message(mine.id, mine_msg) is True
    assert repo.has_message(mine.id, mine_msg, sender_email="A@test.com") is True
    assert repo.has_message(mine.id, mine_msg, sender_email="b@test.com") is False
    assert repo.has_message(mine.id, other_msg) is False
    assert repo.has_message(mine.id, "msg_nowhere") is False
    assert repo.has_message("", mine_msg) is False
    assert repo.has_message(mine.id, "") is False


def test_after_id_within_the_session_still_resumes(repo):
    """The scoping must not break the ordinary keyset resume both backends
    already agreed on."""
    s = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    first = repo.append_message(session_id=s.id, role="user", content="one")
    repo.append_message(session_id=s.id, role="assistant", content="two")
    first_id = first.id if hasattr(first, "id") else first["id"]
    assert [m.content for m in repo.list_messages(s.id, after_id=first_id)] == ["two"]


def test_list_messages_for_turn_reads_one_turn_and_resumes(repo, request):
    s = repo.create_session(user_email="u@x.com", surface=Surface.API)
    other = repo.create_session(user_email="u@x.com", surface=Surface.API)
    first = repo.append_message(session_id=s.id, role="user", content="one", turn_id="t1")
    repo.append_message(session_id=s.id, role="assistant", content="two", turn_id="t1")
    repo.append_message(session_id=s.id, role="user", content="three", turn_id="t2")
    repo.append_message(session_id=other.id, role="user", content="elsewhere", turn_id="t1")
    if request.node.callspec.params["repo"] == "duckdb":
        from src.repositories import RequiresPostgresBackend

        with pytest.raises(RequiresPostgresBackend):
            repo.list_messages_for_turn(s.id, "t1")
        return
    assert [m.content for m in repo.list_messages_for_turn(s.id, "t1")] == ["one", "two"]
    assert [m.content for m in repo.list_messages_for_turn(s.id, "t1", after_id=first.id)] == ["two"]
    assert [m.content for m in repo.list_messages_for_turn(s.id, "t1", limit=1)] == ["one"]
    assert repo.list_messages_for_turn(s.id, "t-none") == []


def test_turn_has_message_vouches_only_for_the_turns_own_messages(repo, request):
    s = repo.create_session(user_email="u@x.com", surface=Surface.API)
    mine = repo.append_message(session_id=s.id, role="user", content="one", turn_id="t1")
    other = repo.append_message(session_id=s.id, role="user", content="two", turn_id="t2")
    on_postgres = request.node.callspec.params["repo"] == "pg"
    assert repo.turn_has_message(s.id, "t1", mine.id) is on_postgres
    assert repo.turn_has_message(s.id, "t1", other.id) is False
    assert repo.turn_has_message("", "t1", mine.id) is False


@pytest.mark.parametrize("terminal", ["delivered", "rejected"])
def test_steering_outcome_is_scoped_and_terminal_ack_cannot_regress(repo, terminal):
    from app.chat.steering_state import steering_of, steering_parts

    session = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    message = repo.append_message(
        session_id=session.id, role="user", content="Use euros", parts=steering_parts("Use euros", "turn-1", "amend-1")
    )
    assert repo.update_steering_outcome(session.id, message.id, "foreign-turn", "amend-1", "rejected") is None
    assert repo.update_steering_outcome("foreign-session", message.id, "turn-1", "amend-1", "delivered") is None
    assert (
        repo.update_steering_outcome(session.id, message.id, "turn-1", "amend-1", "unconfirmed")["status"]
        == "unconfirmed"
    )
    assert repo.update_steering_outcome(session.id, message.id, "turn-1", "amend-1", terminal)["status"] == terminal
    assert (
        repo.update_steering_outcome(session.id, message.id, "turn-1", "amend-1", "unconfirmed")["status"] == terminal
    )
    assert repo.update_steering_outcome(session.id, message.id, "turn-1", "amend-1", "rejected")["status"] == terminal
    stored = repo.list_messages(session.id)[0]
    assert stored.content == "Use euros" and stored.parts[0]["text"] == "Use euros"
    assert steering_of(stored).status == terminal


def test_delete_message_removes_only_that_message_and_restores_the_session_summary(repo):
    mine = repo.create_session(user_email="a@test.com", surface=Surface.WEB)
    other = repo.create_session(user_email="b@test.com", surface=Surface.WEB)
    first = repo.append_message(session_id=mine.id, role="user", content="hello")
    marker = repo.append_message(session_id=mine.id, role="system", content="/clear")
    kept = repo.append_message(session_id=other.id, role="user", content="hi")
    before = repo.get_session(mine.id)

    repo.delete_message(other.id, marker.id)
    assert [m.id for m in repo.list_messages(mine.id)] == [first.id, marker.id]

    repo.delete_message(mine.id, marker.id)

    assert [m.id for m in repo.list_messages(mine.id)] == [first.id]
    assert [m.id for m in repo.list_messages(other.id)] == [kept.id]
    after = repo.get_session(mine.id)
    assert before.message_count == 2
    assert after.message_count == 1
    assert after.last_message_at.replace(tzinfo=after.last_message_at.tzinfo or UTC) == first.created_at.replace(
        tzinfo=first.created_at.tzinfo or UTC
    )
    assert repo.get_session(other.id).message_count == 1


def test_daily_usage_by_model_groups_today_by_model_for_the_owner(repo):
    mine = repo.create_session(user_email="u@x.com", surface=Surface.WEB)
    other = repo.create_session(user_email="v@x.com", surface=Surface.WEB)
    repo.append_message(session_id=mine.id, role="assistant", content="a", tokens_in=10, tokens_out=1, model="m-a")
    repo.append_message(session_id=mine.id, role="assistant", content="b", tokens_in=20, tokens_out=2, model="m-a")
    repo.append_message(session_id=mine.id, role="assistant", content="c", tokens_in=5, tokens_out=3, model="m-b")
    repo.append_message(session_id=other.id, role="assistant", content="d", tokens_in=99, tokens_out=99, model="m-a")
    rows = {row["model"]: (row["tokens_in"], row["tokens_out"]) for row in repo.daily_usage_by_model("u@x.com")}
    assert rows == {"m-a": (30, 3), "m-b": (5, 3)}
