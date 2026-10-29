from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.pg

T0 = datetime(2026, 10, 1, 10, 0, tzinfo=UTC)


def _make_repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src.models.memory_signals import MemorySignal, MemorySignalCapture

    from src import db_pg

    db_pg.dispose()
    engine = db_pg.get_engine()
    MemorySignal.__table__.create(engine, checkfirst=True)
    MemorySignalCapture.__table__.create(engine, checkfirst=True)
    from src.repositories.memory_signals_pg import MemorySignalsPgRepository

    return MemorySignalsPgRepository(engine)


def _row(ordinal: int, subject: str, kind: str = "user_taught") -> dict:
    return {
        "signal_ordinal": ordinal,
        "user_id": "u1",
        "signal_kind": kind,
        "subject": subject,
        "statement": f"{subject} is defined somewhere.",
        "evidence_quote": "it is defined",
        "evidence_turn_ids": [1, 2],
        "audience_hint": "org-wide",
        "entities": ["orders"],
        "pii_findings": [],
        "model": "m",
    }


def _replace(repo, rows, end=T0, version=2, thread="c1"):
    return repo.replace_for_conversation(
        source="chat", thread_id=thread, conversation_end=end, prompt_version=version, rows=rows
    )


def test_a_conversation_signal_set_is_stored_and_listed(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    assert _replace(repo, [_row(0, "active customer"), _row(1, "fiscal year")]) is True
    listed = repo.list_signals(limit=10, reader=MemoryReader.organisation())
    assert {r["subject"] for r in listed} == {"active customer", "fiscal year"}
    first = next(r for r in listed if r["subject"] == "active customer")
    assert first["id"].startswith("msig_")
    assert first["source"] == "chat" and first["thread_id"] == "c1"
    assert first["evidence_turn_ids"] == [1, 2]
    assert first["entities"] == ["orders"]
    assert first["prompt_version"] == 2


def test_a_newer_state_replaces_the_set_and_drops_a_vanished_lesson(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "active customer"), _row(1, "fiscal year")])
    assert _replace(repo, [_row(0, "active customer v2")], end=T0 + timedelta(minutes=5)) is True
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == [
        "active customer v2"
    ]


def test_a_newer_prompt_version_supersedes_the_older_versions_signals(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "from version 2")], version=2)
    _replace(repo, [_row(0, "other conversation")], version=2, thread="c2")
    assert _replace(repo, [_row(0, "from version 3")], version=3) is True
    assert {
        (r["thread_id"], r["subject"]) for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())
    } == {
        ("c1", "from version 3"),
        ("c2", "other conversation"),
    }


def test_an_older_prompt_version_never_removes_a_newer_versions_signals(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "from version 3")], version=3)
    assert _replace(repo, [_row(0, "from version 2")], version=2) is True
    assert {r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())} == {
        "from version 3",
        "from version 2",
    }


def test_a_newer_prompt_version_never_removes_an_older_versions_later_conversation_state(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "v2 of the later state")], end=T0 + timedelta(minutes=5), version=2)
    assert _replace(repo, [_row(0, "v3 of the earlier state")], end=T0, version=3) is True
    assert {r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())} == {
        "v2 of the later state",
        "v3 of the earlier state",
    }


def test_listing_and_counts_can_be_limited_to_one_prompt_version(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "old", kind="knowledge_missing")], version=2, thread="c2")
    _replace(repo, [_row(0, "new", kind="source_gap")], version=3)
    assert [
        r["subject"] for r in repo.list_signals(limit=10, prompt_version=3, reader=MemoryReader.organisation())
    ] == ["new"]
    assert repo.counts_by_kind(prompt_version=3, reader=MemoryReader.organisation()) == {"source_gap": 1}
    assert repo.counts_by_kind(reader=MemoryReader.organisation()) == {"source_gap": 1, "knowledge_missing": 1}


def test_an_older_state_arriving_late_never_overwrites(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "newer")], end=T0 + timedelta(minutes=5))
    assert _replace(repo, [_row(0, "older")], end=T0) is False
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["newer"]


def test_an_empty_set_for_a_newer_state_clears_the_conversation(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "gone soon")])
    assert _replace(repo, [], end=T0 + timedelta(minutes=1)) is True
    assert repo.list_signals(limit=10, reader=MemoryReader.organisation()) == []


def test_a_null_conversation_end_after_a_stored_timestamp_is_rejected(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "timestamped")], end=T0)
    assert _replace(repo, [_row(0, "nulled")], end=None) is False
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["timestamped"]


def test_a_null_conversation_end_over_a_stored_null_is_accepted(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "first null")], end=None)
    assert _replace(repo, [_row(0, "second null")], end=None) is True
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["second null"]


def test_other_conversations_are_untouched(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "keep me")], thread="other")
    _replace(repo, [_row(0, "mine")], thread="c1")
    _replace(repo, [], end=T0 + timedelta(minutes=1), thread="c1")
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["keep me"]


def test_list_filters_by_kind_and_counts_by_kind(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "a"), _row(1, "b", kind="user_corrected"), _row(2, "c", kind="knowledge_missing")])
    assert [
        r["subject"] for r in repo.list_signals(limit=10, kind="user_corrected", reader=MemoryReader.organisation())
    ] == ["b"]
    assert repo.counts_by_kind(reader=MemoryReader.organisation()) == {
        "user_taught": 1,
        "user_corrected": 1,
        "knowledge_missing": 1,
    }


def test_list_respects_the_limit(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(i, f"s{i}") for i in range(5)])
    assert len(repo.list_signals(limit=2, reader=MemoryReader.organisation())) == 2


def test_the_factory_resolves_the_postgres_repository(pg_engine, monkeypatch):
    _make_repo(pg_engine, monkeypatch)
    from src.repositories.memory_signals_pg import MemorySignalsPgRepository

    from src.repositories import memory_signals_repo

    assert isinstance(memory_signals_repo(), MemorySignalsPgRepository)


REFS = [{"kind": "user_taught", "subject": "active customer", "turn_ids": [1]}]


def _incomplete(repo, end=T0, version=2, thread="c1", max_attempts=3):
    return repo.record_incomplete(
        source="chat",
        thread_id=thread,
        conversation_end=end,
        prompt_version=version,
        knowledge_signals=REFS,
        max_attempts=max_attempts,
    )


def test_an_empty_set_keeps_its_watermark_against_a_late_older_capture(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    assert _replace(repo, [], end=T0 + timedelta(minutes=5)) is True
    assert _replace(repo, [_row(0, "obsolete")], end=T0) is False
    assert repo.list_signals(limit=10, reader=MemoryReader.organisation()) == []


def test_an_incomplete_capture_is_pending_with_its_references(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "kept")])
    assert _incomplete(repo, end=T0 + timedelta(minutes=5)) == "pending"
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["kept"]
    pending = repo.pending_captures(
        source="chat", prompt_version=2, thread_ids=["c1", "other"], reader=MemoryReader.organisation()
    )
    assert pending == {"c1": (T0 + timedelta(minutes=5), REFS)}


def test_repeated_incomplete_captures_are_abandoned_after_the_cap(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    assert _incomplete(repo, max_attempts=2) == "pending"
    assert _incomplete(repo, max_attempts=2) == "abandoned"
    assert (
        repo.pending_captures(source="chat", prompt_version=2, thread_ids=["c1"], reader=MemoryReader.organisation())
        == {}
    )


def test_a_successful_retry_completes_the_capture(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _incomplete(repo)
    assert _replace(repo, [_row(0, "recovered")]) is True
    assert (
        repo.pending_captures(source="chat", prompt_version=2, thread_ids=["c1"], reader=MemoryReader.organisation())
        == {}
    )
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["recovered"]


def test_an_incomplete_capture_of_an_older_state_is_ignored(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "current")], end=T0 + timedelta(minutes=5))
    assert _incomplete(repo, end=T0) is None
    assert (
        repo.pending_captures(source="chat", prompt_version=2, thread_ids=["c1"], reader=MemoryReader.organisation())
        == {}
    )


def test_deleting_threads_removes_signals_and_capture_state(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "a"), _row(1, "b")], thread="c1")
    _replace(repo, [_row(0, "kept")], thread="c2")
    _incomplete(repo, thread="c3")
    assert repo.delete_threads([("chat", "c1"), ("chat", "c3"), ("analyst", "c2")]) == 2
    assert [r["thread_id"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["c2"]
    assert (
        repo.pending_captures(source="chat", prompt_version=2, thread_ids=["c3"], reader=MemoryReader.organisation())
        == {}
    )


def test_a_failed_capture_never_reopens_a_completed_capture_of_the_same_state(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    _replace(repo, [_row(0, "done")])
    assert _incomplete(repo) is None
    assert (
        repo.pending_captures(source="chat", prompt_version=2, thread_ids=["c1"], reader=MemoryReader.organisation())
        == {}
    )
    assert [r["subject"] for r in repo.list_signals(limit=10, reader=MemoryReader.organisation())] == ["done"]


def test_a_personal_signal_and_a_decline_are_invisible_to_every_organisation_read(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    personal = {
        **_row(1, "user's manager", kind="user_stated_self"),
        "owner_user_id": "u1",
        "audience_hint": "personal",
        "content_hash": "c1",
    }
    assert _replace(repo, [_row(0, "active customer")], version=4) is True
    assert (
        repo.record_personal_signals(
            source="chat", thread_id="c1", conversation_end=T0, prompt_version=4, rows=[personal]
        )
        == 1
    )
    assert (
        repo.record_personal_signals(
            source="chat", thread_id="c1", conversation_end=T0, prompt_version=4, rows=[personal]
        )
        == 0
    )
    assert _replace(repo, [_row(0, "active customer")], version=4) is True
    repo.record_personal_decline(owner_user_id="u1", content_hash="h1")
    repo.record_personal_decline(owner_user_id="u1", content_hash="h1")

    assert [
        r["subject"]
        for r in repo.signals_for_conversation(
            source="chat", thread_id="c1", prompt_version=4, reader=MemoryReader.organisation()
        )
    ] == ["active customer"]
    assert {
        r["subject"]
        for r in repo.list_signals(limit=10, prompt_version=4, include_direct=True, reader=MemoryReader.organisation())
    } == {"active customer"}
    assert repo.counts_by_kind(prompt_version=4, include_direct=True, reader=MemoryReader.organisation()) == {
        "user_taught": 1
    }
    assert repo.claim_direct(limit=10, lease_seconds=60, max_attempts=3) == []
    assert [
        r["subject"]
        for r in repo.personal_signals_for_conversation(
            source="chat", thread_id="c1", reader=MemoryReader.personal_router("u1")
        )
    ] == ["user's manager"]
    assert (
        repo.personal_signals_for_conversation(source="chat", thread_id="c1", reader=MemoryReader.personal_router("u2"))
        == []
    )
    assert (
        repo.personal_declined(owner_user_id="u1", content_hash="h1", reader=MemoryReader.personal_router("u1")) is True
    )
    assert (
        repo.personal_declined(owner_user_id="u2", content_hash="h1", reader=MemoryReader.personal_router("u2"))
        is False
    )


def test_erasing_a_person_removes_their_personal_signals_and_declines_only(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    assert _replace(repo, [_row(0, "active customer")], version=4) is True
    for owner in ("u1", "u2"):
        row = {**_row(1, "team", kind="user_stated_self"), "owner_user_id": owner, "content_hash": f"c-{owner}"}
        repo.record_personal_signals(source="chat", thread_id="c1", conversation_end=T0, prompt_version=4, rows=[row])
        repo.record_personal_decline(owner_user_id=owner, content_hash=f"h-{owner}")

    assert repo.delete_personal_for_owner("u1") == 2
    assert (
        repo.personal_declined(owner_user_id="u1", content_hash="h-u1", reader=MemoryReader.personal_router("u1"))
        is False
    )
    assert (
        repo.personal_declined(owner_user_id="u2", content_hash="h-u2", reader=MemoryReader.personal_router("u2"))
        is True
    )
    assert (
        repo.personal_signals_for_conversation(source="chat", thread_id="c1", reader=MemoryReader.personal_router("u1"))
        == []
    )
    assert [
        r["owner_user_id"]
        for r in repo.personal_signals_for_conversation(
            source="chat", thread_id="c1", reader=MemoryReader.personal_router("u2")
        )
    ] == ["u2"]
    assert [
        r["subject"]
        for r in repo.signals_for_conversation(
            source="chat", thread_id="c1", prompt_version=4, reader=MemoryReader.organisation()
        )
    ] == ["active customer"]


def test_agent_signals_and_declines_are_invisible_to_the_organisation_but_a_promoted_one_is_not(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    lesson = {**_row(1, "definition of churn"), "agent_id": "agent_7", "content_hash": "h-churn"}
    assert _replace(repo, [_row(0, "active customer")], version=4) is True
    assert (
        repo.record_agent_signals(source="chat", thread_id="c1", conversation_end=T0, prompt_version=4, rows=[lesson])
        == 1
    )
    reread = {**lesson, "user_id": "u2"}
    assert (
        repo.record_agent_signals(source="chat", thread_id="c1", conversation_end=T0, prompt_version=4, rows=[reread])
        == 0
    )
    assert [
        r["user_id"]
        for r in repo.unconsumed_agent_signals(
            agent_id="agent_7", since=T0 - timedelta(days=1), reader=MemoryReader.agent_router("agent_7")
        )
    ] == ["u2"]
    repo.record_agent_decline(agent_id="agent_7", content_hash="h-other")
    repo.record_agent_decline(agent_id="agent_7", content_hash="h-other")

    assert {
        r["subject"]
        for r in repo.list_signals(limit=10, prompt_version=4, include_direct=True, reader=MemoryReader.organisation())
    } == {"active customer"}
    assert repo.counts_by_kind(prompt_version=4, include_direct=True, reader=MemoryReader.organisation()) == {
        "user_taught": 1
    }
    assert repo.claim_direct(limit=10, lease_seconds=60, max_attempts=3) == []
    assert [
        r["subject"]
        for r in repo.unconsumed_agent_signals(
            agent_id="agent_7", since=T0 - timedelta(days=1), reader=MemoryReader.agent_router("agent_7")
        )
    ] == ["definition of churn"]
    assert (
        repo.agent_declined(agent_id="agent_7", content_hash="h-other", reader=MemoryReader.agent_router("agent_7"))
        is True
    )
    assert (
        repo.agent_declined(agent_id="agent_8", content_hash="h-other", reader=MemoryReader.agent_router("agent_8"))
        is False
    )

    promoted = repo.record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id="note:n1",
        user_id="owner",
        subject="definition of churn",
        statement="Churn counts accounts with no order in 90 days.",
        pii_findings=[],
        confirmed_by_user=True,
        capture_id="n1",
        agent_id="agent_7",
    )
    claimed = repo.claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    assert [row["id"] for row in claimed] == [promoted["id"]] and claimed[0]["agent_id"] == "agent_7"
