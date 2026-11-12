from __future__ import annotations

import asyncio

import pytest
import sqlalchemy as sa

from app.chat import turn_record
from src.sharepoint_access import dependencies, read_model, turn_marks
from src.sharepoint_access.dependencies import SubjectKind
from src.sharepoint_access.manifest import manifest_readable
from src.sharepoint_access.scope import read_scope_for_user
from tests.db_pg.test_graph_audience import (  # noqa: F401
    _admin_user,
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
    pg_env,
)

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_env, monkeypatch):  # noqa: F811
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_a", created_by="uploader1")
    _seed_corpus_file(corpus_id="col_a", file_id="f_sp")
    _seed_corpus_file(corpus_id="col_a", file_id="f_up")
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = 'f_sp'"))
        sha = conn.execute(sa.text("SELECT sha256 FROM corpus_files WHERE id = 'f_sp'")).scalar_one()
    return {"admin": _admin_user(pg_env), "sha": sha}


def _open_turn(session_id: str, turn_id: str) -> None:
    from datetime import UTC, datetime

    from app.chat.turn_context import TurnRecord, publish_turn

    publish_turn(
        session_id,
        TurnRecord(
            turn_id=turn_id,
            trace_id=None,
            span_id=None,
            started_at=datetime.now(UTC).isoformat(),
            user_id=None,
            agent_id=None,
            surface="api",
            workload="agent_api",
        ),
    )
    turn_marks.open_record(turn_id)


def _session(user_email: str = "admin@test.com"):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=user_email, surface=Surface.API)


def _user_turn(session_id: str, turn_id: str) -> None:
    from src.repositories import chat_message_repo

    chat_message_repo().append_message(session_id=session_id, role="user", content="q", turn_id=turn_id)


def _flush(session_id: str, file_ids: list[str]) -> None:
    with turn_marks.collecting(session_id=session_id) as collector:
        turn_marks.note_files(file_ids)
        turn_marks.flush(collector)


def _kinds(turn_id: str) -> list[str]:
    states = dependencies.states_for(SubjectKind.CHAT_TURN, [turn_id]).get(turn_id, [])
    return sorted(state["record_kind"] for state in states)


def test_a_returned_sharepoint_file_is_recorded_on_the_open_turn(world):
    session = _session()
    _open_turn(session.id, "t1")

    _flush(session.id, ["f_sp", "f_up"])

    assert dependencies.file_rows(SubjectKind.CHAT_TURN, ["t1"]) == [("f_sp", world["sha"])]
    assert turn_marks.turn_record_known("t1")


def test_a_failed_mark_leaves_the_turn_unknown_even_after_a_later_success(world, monkeypatch):
    session = _session()
    _open_turn(session.id, "t1")
    real_add = dependencies.add

    def broken_add(*_args, **_kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(dependencies, "add", broken_add)
    _flush(session.id, ["f_sp"])
    monkeypatch.setattr(dependencies, "add", real_add)
    _flush(session.id, ["f_sp"])

    assert "unknown" in _kinds("t1")
    assert not turn_marks.turn_record_known("t1")
    monkeypatch.setattr(read_model, "current", lambda: "document")
    scope = read_scope_for_user(world["admin"])
    assert manifest_readable(scope, SubjectKind.CHAT_TURN, ["t1"]) == set()


def test_a_deleted_record_is_not_recreated_by_a_later_mark(world, monkeypatch):
    session = _session()
    _open_turn(session.id, "t1")
    monkeypatch.setattr(dependencies, "mark_unknown", lambda *_a: (_ for _ in ()).throw(RuntimeError("x")))
    real_add = dependencies.add
    monkeypatch.setattr(dependencies, "add", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("x")))
    _flush(session.id, ["f_sp"])
    monkeypatch.setattr(dependencies, "add", real_add)
    _flush(session.id, ["f_sp"])

    assert _kinds("t1") == []


def test_unresolvable_turn_marks_recent_turns_or_refuses_in_document_mode(world, monkeypatch):
    session = _session()
    _user_turn(session.id, "t_recent")
    turn_marks.open_record("t_recent")

    _flush(session.id, ["f_sp"])
    assert "unknown" in _kinds("t_recent")

    lone = _session()
    monkeypatch.setattr(read_model, "current", lambda: "document")
    with pytest.raises(turn_marks.TurnMarksUnavailable):
        _flush(lone.id, ["f_sp"])
    monkeypatch.setattr(read_model, "current", lambda: "collection")
    _flush(lone.id, ["f_sp"])


def test_delegation_folds_the_child_turns_and_an_unknown_child_poisons_the_parent(world):
    child = _session()
    _user_turn(child.id, "c1")
    turn_marks.open_record("c1", [("f_sp", world["sha"])])
    turn_marks.open_record("p1")

    asyncio.run(turn_record.fold_child("p1", child.id))
    assert dependencies.file_rows(SubjectKind.CHAT_TURN, ["p1"]) == [("f_sp", world["sha"])]
    assert turn_marks.turn_record_known("p1")

    silent = _session()
    _user_turn(silent.id, "c2")
    turn_marks.open_record("p2")
    asyncio.run(turn_record.fold_child("p2", silent.id))
    assert not turn_marks.turn_record_known("p2")


def test_a_delegate_record_that_cannot_be_read_makes_the_parent_unknown(world, monkeypatch):
    child = _session()
    _user_turn(child.id, "c3")
    turn_marks.open_record("c3", [("f_sp", world["sha"])])
    turn_marks.open_record("p3")

    def broken_rows(*_args, **_kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(dependencies, "file_rows", broken_rows)
    asyncio.run(turn_record.fold_child("p3", child.id))

    assert "unknown" in _kinds("p3")


def test_a_turn_carries_every_memory_its_session_was_given(world):
    from types import SimpleNamespace

    session = _session()
    turn_record._accumulate(
        turn_record.session_delivery_id(session.id),
        turn_record.PushedContent(files=(("f_sp", world["sha"]),), known=True),
    )
    turn_record.record_delivery(session)
    live = SimpleNamespace(chat_id=session.id, turn_id="t-open", user_email=session.user_email, sp_links_user=False)

    turn_record.on_open(live)

    assert dependencies.file_rows(SubjectKind.CHAT_TURN, ["t-open"]) == [("f_sp", world["sha"])]
    assert turn_marks.turn_record_known("t-open")


def test_a_session_without_a_delivery_record_opens_unknown_turns(world):
    from types import SimpleNamespace

    session = _session()
    live = SimpleNamespace(chat_id=session.id, turn_id="t-resumed", user_email=session.user_email, sp_links_user=False)

    turn_record.on_open(live)

    assert "unknown" in _kinds("t-resumed")


def test_memory_delivered_mid_turn_reaches_the_open_turn(world):
    session = _session()
    _open_turn(session.id, "t-mid")

    turn_record._propagate_to_open_turns(
        [session.id], turn_record.PushedContent(files=(("f_sp", world["sha"]),), known=True)
    )

    assert dependencies.file_rows(SubjectKind.CHAT_TURN, ["t-mid"]) == [("f_sp", world["sha"])]


def test_a_linked_turn_takes_the_users_workspace_memory_and_stays_known(world):
    from types import SimpleNamespace

    session = _session()
    turn_record.record_delivery(session)
    dependencies.record(
        SubjectKind.CHAT_DELIVERY,
        turn_record.user_delivery_id(session.user_email),
        [("f_sp", world["sha"])],
        anchor=True,
    )
    live = SimpleNamespace(chat_id=session.id, turn_id="t-linked", user_email=session.user_email, sp_links_user=True)

    turn_record.on_open(live)

    assert turn_marks.turn_record_known("t-linked")
    assert dependencies.file_rows(SubjectKind.CHAT_TURN, ["t-linked"]) == [("f_sp", world["sha"])]


@pytest.mark.parametrize(
    ("agent_state", "caller_is_owner", "linked"),
    [
        pytest.param("passthrough", True, True, id="passthrough-owner"),
        pytest.param("narrowed", True, False, id="narrowed-owner"),
        pytest.param("revoked", True, False, id="revoked-agent"),
        pytest.param("missing", True, False, id="missing-agent"),
        pytest.param("passthrough", False, False, id="other-caller"),
    ],
)
def test_failed_user_memory_delivery_reaches_only_open_linked_turns(world, agent_state, caller_is_owner, linked):
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    _seed_uploader("reader1")
    caller_email = "reader1@test.com"
    if not caller_is_owner:
        _seed_uploader("reader2")
        caller_email = "reader2@test.com"
    agent_id = "memory-link-agent"
    if agent_state != "missing":
        agents_repo().create(
            id=agent_id,
            owner_user_id="reader1",
            name="Memory link",
            slug="memory-link",
            memory_mode="none" if agent_state == "narrowed" else "all",
        )
        if agent_state == "revoked":
            agents_repo().soft_delete(agent_id)
    session = chat_session_repo().create_session(user_email=caller_email, surface=Surface.API, agent_id=agent_id)
    _open_turn(session.id, "t-user-memory")
    assert turn_marks.turn_record_known("t-user-memory")

    turn_record.record_user_delivery_failed(caller_email)

    assert turn_marks.turn_record_known("t-user-memory") is not linked
    assert _kinds("t-user-memory") == (["unknown"] if linked else ["none"])
