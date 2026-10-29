from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.session_analysis.record import SIGNALS_PROMPT_VERSION

pytestmark = pytest.mark.pg

T0 = datetime(2026, 10, 1, 10, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import memory_signals_repo

    return memory_signals_repo()


def _analysed(ordinal=0, statement="Bench means the is_bench flag."):
    return {
        "signal_ordinal": ordinal,
        "user_id": "u1",
        "signal_kind": "user_taught",
        "subject": "definition of bench",
        "statement": statement,
        "evidence_quote": "bench is the is_bench flag",
        "evidence_turn_ids": [2],
        "audience_hint": "org-wide",
        "entities": ["is_bench"],
        "pii_findings": [],
        "model": "m",
    }


def _insert_capture(engine, *, thread="s1", capture_id="n1"):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, user_id, "
                "signal_kind, subject, statement, origin, turn_id, capture_id, confirmed_by_user) VALUES "
                "(:id, 'chat', :thread, 0, 0, 'u1', 'user_taught', 'fiscal year', 'Our fiscal year starts in July.', "
                "'explicit_capture', 't1', :call, true)"
            ),
            {"id": f"msig_{capture_id}", "thread": thread, "call": capture_id},
        )


def test_two_captures_in_one_turn_are_two_rows(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, capture_id="n1")
    _insert_capture(pg_engine_with_schema, capture_id="n2")
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_signals")).scalar() == 2


def test_the_same_capture_cannot_be_stored_twice(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, capture_id="n1")
    with pytest.raises(sa.exc.IntegrityError):
        with pg_engine_with_schema.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, "
                    "signal_kind, subject, origin, turn_id, capture_id) VALUES "
                    "('msig_dup', 'chat', 's1', 0, 0, 'user_taught', 'x', 'explicit_capture', 't1', 'n1')"
                )
            )


def test_reanalysing_a_conversation_keeps_its_captures(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, thread="s1")
    repo.replace_for_conversation(
        source="chat", thread_id="s1", conversation_end=T0, prompt_version=SIGNALS_PROMPT_VERSION, rows=[_analysed()]
    )
    with pg_engine_with_schema.connect() as conn:
        origins = sorted(r[0] for r in conn.execute(sa.text("SELECT origin FROM memory_signals")))
    assert origins == ["explicit_capture", "session_analysis"]


def test_a_conversations_signals_exclude_its_captures(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, thread="s1")
    repo.replace_for_conversation(
        source="chat", thread_id="s1", conversation_end=T0, prompt_version=SIGNALS_PROMPT_VERSION, rows=[_analysed()]
    )
    rows = repo.signals_for_conversation(
        source="chat", thread_id="s1", prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    )
    assert [r["origin"] for r in rows] == ["session_analysis"]


def test_purging_a_conversation_deletes_its_captures(repo, pg_engine_with_schema):
    _insert_capture(pg_engine_with_schema, thread="s1")
    assert repo.delete_threads([("chat", "s1")]) == 1


def _note(engine, note_id="n1", status="pending", owner="u1", session="s1", turn="t1"):
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo

    notes = memory_notes_repo()
    reader = MemoryReader.notebook_of_user(owner)
    notes.create(
        id=note_id,
        scope=f"user:{owner}",
        content="Our fiscal year starts in July.",
        status="active" if status == "archived" else status,
        created_by=owner,
        reader=reader,
        source_session_id=session,
        source_turn_id=turn,
    )
    if status == "archived":
        notes.archive(note_id, reader=reader)


def _stored(note_id="n1", owner="u1"):
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo

    return memory_notes_repo().get(note_id, reader=MemoryReader.notebook_of_user(owner))


def _suggest(repo, note_id="n1", owner="u1", content=None):
    return repo.suggest_note(
        note_id=note_id,
        owner_user_id=owner,
        content=content,
        subject="Our fiscal year starts in July.",
        statement=content or "Our fiscal year starts in July.",
        pii_findings=[],
    )


def test_suggest_note_writes_a_confirmed_signal_from_the_notes_provenance(repo, pg_engine_with_schema):
    _note(pg_engine_with_schema)
    signal = _suggest(repo)
    assert (signal["origin"], signal["source"], signal["thread_id"]) == ("explicit_capture", "chat", "s1")
    assert (signal["turn_id"], signal["capture_id"], signal["user_id"]) == ("t1", "n1", "u1")
    assert signal["confirmed_by_user"] is True
    assert (signal["prompt_version"], signal["signal_kind"]) == (0, "user_taught")
    assert _stored()["status"] == "suggested"


def test_suggest_note_only_once(repo, pg_engine_with_schema):
    _note(pg_engine_with_schema)
    assert _suggest(repo) is not None
    assert _suggest(repo) is None
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_signals")).scalar() == 1


@pytest.mark.parametrize(("status", "owner"), [("active", "u1"), ("archived", "u1"), ("pending", "someone-else")])
def test_suggest_note_refuses_a_note_that_is_not_the_owners_pending_note(repo, pg_engine_with_schema, status, owner):
    _note(pg_engine_with_schema, status=status, owner=owner)
    assert _suggest(repo) is None
    with pg_engine_with_schema.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM memory_signals")).scalar() == 0


def test_suggest_note_stores_the_edited_text_on_both(repo, pg_engine_with_schema):
    _note(pg_engine_with_schema)
    signal = _suggest(repo, content="Our fiscal year starts on 1 July.")
    assert signal["statement"] == "Our fiscal year starts on 1 July."
    assert _stored()["content"] == "Our fiscal year starts on 1 July."


def test_record_direct_is_idempotent_on_the_capture_key(repo):
    kwargs = dict(
        origin="explicit_capture",
        source="chat",
        thread_id="s1",
        user_id="u1",
        subject="fiscal year",
        statement="Our fiscal year starts in July.",
        pii_findings=[],
        confirmed_by_user=False,
        turn_id="t1",
        capture_id="c1",
    )
    assert repo.record_direct(**kwargs)["confirmed_by_user"] is False
    assert repo.record_direct(**kwargs) is None


def test_count_direct_since_counts_one_users_recent_captures(repo):
    for call in ("c1", "c2"):
        repo.record_direct(
            origin="explicit_capture",
            source="chat",
            thread_id="s1",
            user_id="u1",
            subject="x",
            statement=f"Fact {call}.",
            pii_findings=[],
            confirmed_by_user=False,
            turn_id="t1",
            capture_id=call,
        )
    since = datetime.now(UTC) - timedelta(hours=1)
    assert (
        repo.count_direct_since(
            origin="explicit_capture", user_id="u1", since=since, reader=MemoryReader.organisation()
        )
        == 2
    )
    assert (
        repo.count_direct_since(
            origin="explicit_capture", user_id="u2", since=since, reader=MemoryReader.organisation()
        )
        == 0
    )
