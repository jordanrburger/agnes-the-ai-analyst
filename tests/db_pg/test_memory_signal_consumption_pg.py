from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime, timedelta

import pytest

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


def _row(ordinal, statement="Bench means the is_bench flag."):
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


def _capture(repo, thread="c1", end=T0, rows=None):
    repo.replace_for_conversation(
        source="chat",
        thread_id=thread,
        conversation_end=end,
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[_row(0)] if rows is None else rows,
    )


def _pending(repo):
    return repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())


def _consume(repo, conversation):
    return repo.mark_consumed(
        source=conversation["source"],
        thread_id=conversation["thread_id"],
        prompt_version=SIGNALS_PROMPT_VERSION,
        updated_at=conversation["updated_at"],
    )


def test_a_new_capture_is_unconsumed_until_marked(repo):
    _capture(repo)
    pending = _pending(repo)
    assert [(p["source"], p["thread_id"]) for p in pending] == [("chat", "c1")]
    assert pending[0]["updated_at"] is not None
    assert _consume(repo, pending[0]) is True
    assert _pending(repo) == []


def test_an_empty_capture_is_still_offered_once(repo):
    _capture(repo, rows=[])
    assert len(repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())) == 1
    assert (
        repo.signals_for_conversation(source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()) == []
    )


def test_a_newer_capture_makes_the_conversation_eligible_again(repo):
    _capture(repo)
    _consume(repo, _pending(repo)[0])
    _capture(repo, end=T0 + timedelta(minutes=5), rows=[_row(0), _row(1, "Fiscal year starts in July.")])
    pending = repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())
    assert [p["thread_id"] for p in pending] == ["c1"]
    signals = repo.signals_for_conversation(source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation())
    assert [s["signal_ordinal"] for s in signals] == [0, 1]


def test_marking_an_outdated_state_does_nothing(repo):
    _capture(repo)
    [read] = _pending(repo)
    _capture(repo, end=T0 + timedelta(minutes=5))
    assert _consume(repo, read) is False
    assert len(_pending(repo)) == 1


def test_a_same_end_recapture_of_a_consumed_conversation_is_offered_again(repo):
    _capture(repo)
    assert _consume(repo, _pending(repo)[0]) is True
    _capture(repo, rows=[_row(0), _row(1, "Fiscal year starts in July.")])
    [again] = _pending(repo)
    assert again["thread_id"] == "c1"
    assert _consume(repo, again) is True
    assert _pending(repo) == []


def test_a_same_end_recapture_between_read_and_mark_keeps_the_conversation_unconsumed(repo):
    _capture(repo)
    [read] = _pending(repo)
    _capture(repo, rows=[_row(0), _row(1, "Fiscal year starts in July.")])
    assert _consume(repo, read) is False
    [still] = _pending(repo)
    assert still["updated_at"] > read["updated_at"]


def test_a_conversation_without_an_end_is_consumed_at_the_marking_time(repo):
    _capture(repo, end=None)
    assert _consume(repo, _pending(repo)[0]) is True
    assert _pending(repo) == []


def test_defer_moves_a_capture_to_the_back_of_the_queue(repo):
    _capture(repo, thread="c1")
    _capture(repo, thread="c2")
    before = {p["thread_id"]: p["updated_at"] for p in _pending(repo)}
    repo.defer(source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION)
    after = _pending(repo)
    assert [p["thread_id"] for p in after] == ["c2", "c1"]
    assert after[1]["updated_at"] > before["c1"]
    assert after[0]["updated_at"] == before["c2"]


def test_pending_captures_are_not_offered(repo):
    repo.record_incomplete(
        source="chat",
        thread_id="c9",
        conversation_end=T0,
        prompt_version=SIGNALS_PROMPT_VERSION,
        knowledge_signals=[],
        max_attempts=3,
    )
    assert repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation()) == []


def test_the_limit_is_respected(repo):
    for i in range(3):
        _capture(repo, thread=f"c{i}")
    assert len(repo.unconsumed_conversations(prompt_version=SIGNALS_PROMPT_VERSION, limit=2, reader=MemoryReader.organisation())) == 2


def test_a_prompt_version_bump_keeps_consumed_lessons_consumed_and_offers_only_new_ones(repo):
    old, new = SIGNALS_PROMPT_VERSION, SIGNALS_PROMPT_VERSION + 1
    taught = _row(0)
    gap = {**_row(1, "Nobody knows where churn is defined."), "signal_kind": "knowledge_missing", "subject": "churn"}
    _capture(repo, rows=[taught, gap])
    [conversation] = _pending(repo)
    first, second = repo.signals_for_conversation(source="chat", thread_id="c1", prompt_version=old, reader=MemoryReader.organisation())
    gap_unconsumed_elsewhere = {**gap, "signal_ordinal": 0}
    repo.replace_for_conversation(
        source="chat", thread_id="c3", conversation_end=T0, prompt_version=old, rows=[gap_unconsumed_elsewhere]
    )
    [c3_gap] = repo.signals_for_conversation(source="chat", thread_id="c3", prompt_version=old, reader=MemoryReader.organisation())
    assert repo.mark_consumed(
        source="chat",
        thread_id="c1",
        prompt_version=old,
        updated_at=conversation["updated_at"],
        proposal_ids={first["id"]: "prop_bench", second["id"]: None},
    )

    reworded = {**_row(0, "Bench is the is_bench flag."), "subject": "  Definition   of BENCH "}
    fresh = {**_row(1, "Fiscal year starts in July."), "subject": "fiscal year"}
    repo.replace_for_conversation(
        source="chat", thread_id="c1", conversation_end=T0, prompt_version=new, rows=[reworded, fresh]
    )
    rows = {r["subject"]: r for r in repo.list_signals(prompt_version=new, limit=10, reader=MemoryReader.organisation())}
    assert rows["  Definition   of BENCH "]["consumed_by_proposal_id"] == "prop_bench"
    assert rows["  Definition   of BENCH "]["consumed_at"] is not None
    assert rows["fiscal year"]["consumed_at"] is None
    assert rows["  Definition   of BENCH "]["created_at"] == first["created_at"]
    [offered] = repo.unconsumed_conversations(prompt_version=new, limit=10, reader=MemoryReader.organisation())
    remaining = repo.signals_for_conversation(source="chat", thread_id="c1", prompt_version=new, reader=MemoryReader.organisation())
    assert [s["subject"] for s in remaining] == ["fiscal year"]
    assert [r["thread_id"] for r in repo.list_signals(prompt_version=old, limit=10, reader=MemoryReader.organisation())] == ["c3"]

    repo.replace_for_conversation(
        source="chat", thread_id="c2", conversation_end=T0, prompt_version=old, rows=[_row(0)]
    )
    [other] = [p for p in _pending(repo) if p["thread_id"] == "c2"]
    _consume(repo, other)
    repo.replace_for_conversation(
        source="chat", thread_id="c2", conversation_end=T0, prompt_version=new, rows=[_row(0)]
    )
    assert [p["thread_id"] for p in repo.unconsumed_conversations(prompt_version=new, limit=10, reader=MemoryReader.organisation())] == ["c1"]
    assert offered["thread_id"] == "c1"

    repo.replace_for_conversation(
        source="chat", thread_id="c3", conversation_end=T0, prompt_version=new, rows=[{**gap, "subject": "Churn"}]
    )
    [c3_new] = repo.signals_for_conversation(source="chat", thread_id="c3", prompt_version=new, reader=MemoryReader.organisation())
    assert c3_new["created_at"] == c3_gap["created_at"]

    for thread, old_end, new_end in (("c4", T0, T0 + timedelta(minutes=5)), ("c5", None, None)):
        repo.replace_for_conversation(
            source="chat", thread_id=thread, conversation_end=old_end, prompt_version=old, rows=[_row(0)]
        )
        [pending_old] = [p for p in _pending(repo) if p["thread_id"] == thread]
        _consume(repo, pending_old)
        corrected = _row(0, "Bench means the on_bench flag since the migration.")
        repo.replace_for_conversation(
            source="chat", thread_id=thread, conversation_end=new_end, prompt_version=new, rows=[corrected]
        )
    offered_now = {p["thread_id"] for p in repo.unconsumed_conversations(prompt_version=new, limit=10, reader=MemoryReader.organisation())}
    assert offered_now == {"c1", "c3", "c4"}
    [c4_corrected] = repo.signals_for_conversation(source="chat", thread_id="c4", prompt_version=new, reader=MemoryReader.organisation())
    assert c4_corrected["consumed_at"] is None


def test_an_explicit_same_end_recapture_keeps_consumed_lessons_consumed_and_reconciles_what_it_replaces(repo):
    _capture(repo)
    [conversation] = _pending(repo)
    [first] = repo.signals_for_conversation(
        source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    )
    assert repo.mark_consumed(
        source="chat",
        thread_id="c1",
        prompt_version=SIGNALS_PROMPT_VERSION,
        updated_at=conversation["updated_at"],
        proposal_ids={first["id"]: "prop_bench"},
    )
    replaced = []
    fresh = {**_row(1, "Fiscal year starts in July."), "subject": "fiscal year"}
    repo.replace_for_conversation(
        source="chat",
        thread_id="c1",
        conversation_end=T0,
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[_row(0), fresh],
        on_superseded=lambda conn, old, new: replaced.append(([o["subject"] for o in old], len(new))),
        same_end_recapture=True,
    )
    assert replaced == [(["definition of bench"], 2)]
    rows = {
        r["subject"]: r
        for r in repo.list_signals(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())
    }
    assert rows["definition of bench"]["consumed_by_proposal_id"] == "prop_bench"
    assert rows["definition of bench"]["created_at"] == first["created_at"]
    assert rows["fiscal year"]["consumed_at"] is None
    [offered] = _pending(repo)
    remaining = repo.signals_for_conversation(
        source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    )
    assert [s["subject"] for s in remaining] == ["fiscal year"]

    assert _consume(repo, offered) is True
    repo.replace_for_conversation(
        source="chat",
        thread_id="c1",
        conversation_end=T0,
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[_row(0), fresh],
        same_end_recapture=True,
    )
    assert _pending(repo) == []


def test_a_reanalysis_keeps_where_each_remark_was_placed(repo):
    from src.repositories import memory_signal_placements_repo

    placements = memory_signal_placements_repo()
    churn = {**_row(0, "Churn counts accounts lost in the month."), "signal_kind": "source_gap", "subject": "churn"}
    orders = {**_row(1, "The orders table has no region column."), "signal_kind": "source_gap", "subject": "orders"}
    refunds = {**_row(2, "Refunds were exported once."), "signal_kind": "source_gap", "subject": "refunds"}
    _capture(repo, rows=[churn, orders, refunds])
    old = {
        r["subject"]: r["id"]
        for r in repo.list_signals(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())
    }
    placements.place(
        old["churn"], place="definition", subject_kind=None, subject="churn", scope="all", states_rule=False, reason="r"
    )
    placements.settle([old["churn"]])
    placements.place(
        old["orders"],
        place="brief",
        subject_kind="existing_table",
        subject="orders",
        scope="all",
        states_rule=False,
        reason="r",
        proposal_id="prop_orders",
    )
    placements.place(
        old["refunds"], place="drop", subject_kind=None, subject="refunds", scope="all", states_rule=False, reason="r"
    )
    changed = {**refunds, "statement": "No refunds table exists at all."}
    added = {**_row(3, "Fiscal year starts in July."), "subject": "fiscal year"}
    _capture(
        repo,
        end=T0 + timedelta(minutes=5),
        rows=[{**churn, "statement": " churn COUNTS accounts lost in the month."}, orders, changed, added],
    )
    new = {
        r["subject"]: r["id"]
        for r in repo.list_signals(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())
    }
    assert set(new.values()).isdisjoint(old.values())
    placed = placements.placed(list(new.values()))
    assert placed[new["churn"]]["place"] == "definition"
    assert placed[new["churn"]]["settled_at"] is not None
    assert placed[new["orders"]]["proposal_id"] == "prop_orders"
    assert new["refunds"] not in placed
    assert new["fiscal year"] not in placed

    assert _consume(repo, _pending(repo)[0]) is True
    repo.replace_for_conversation(
        source="chat",
        thread_id="c1",
        conversation_end=T0 + timedelta(minutes=5),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[churn, {**orders, "statement": "The orders table has no country column either."}],
        same_end_recapture=True,
    )
    pending = repo.signals_for_conversation(
        source="chat", thread_id="c1", prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    )
    assert [s["subject"] for s in pending] == ["orders"]
    assert [p["thread_id"] for p in _pending(repo)] == ["c1"]
    again = {
        r["subject"]: r["id"]
        for r in repo.list_signals(prompt_version=SIGNALS_PROMPT_VERSION, limit=10, reader=MemoryReader.organisation())
    }
    assert set(placements.placed(list(again.values()))) == {again["churn"]}
