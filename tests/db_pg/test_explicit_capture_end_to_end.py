from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time

import pytest
import sqlalchemy as sa

from app.chat.config import ChatConfig
from tests.db_pg._memory_check_util import CONFIG, DraftingExtractor, RecordedTurnExecutor, grant_everyone

pytestmark = pytest.mark.pg


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        return self.replies.pop(0)


def _create(statement):
    return {
        "action": "create",
        "target_id": "",
        "conflict_item_ids": [],
        "title": statement[:40],
        "statement": statement,
        "domain_ids": ["md_finance"],
        "reason": "stated by the user",
    }


@pytest.fixture
def instance(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    import app.api.agent_memory as am
    import app.worker.kinds_corporate_memory as job
    from app.auth.system_users import ensure_memory_check_runner_user
    from src.corporate_memory import check_runner, checks, delivery, explicit_capture, review

    config = {**CONFIG, "check_parallel_attempts": 4}
    for module in (checks, check_runner, delivery, explicit_capture, review, job):
        monkeypatch.setattr(module, "get_memory_config", lambda: config)
    monkeypatch.setattr(explicit_capture, "get_session_analysis_config", lambda: {"model": "m"})
    queued = []
    monkeypatch.setattr(explicit_capture, "_enqueue", lambda: queued.append(1) or True)
    monkeypatch.setattr(am, "enqueue_direct_improvement", lambda: queued.append(1) or True)
    monkeypatch.setattr(am, "read_turn", lambda session_id: None)
    from src.repositories import memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_groups_repo

    user_groups_repo().ensure_system(SYSTEM_EVERYONE_GROUP, "System: every user")
    grant_everyone("md_finance")
    ensure_memory_check_runner_user()
    return pg_engine_with_schema, queued


def _remember(content, *, confirm_line=True):
    import app.api.agent_memory as am

    return am.write_memory(
        user_id="u1",
        agent={"id": "a1", "owner_user_id": "u1", "is_default": True},
        session=None,
        session_id="s1",
        content=content,
        cfg=ChatConfig(),
        scope="organization",
        confirm_line=confirm_line,
    )


def _signals(engine):
    with engine.connect() as conn:
        return conn.execute(sa.text("SELECT count(*) FROM memory_signals")).scalar()


def _run_fast_path(monkeypatch, *replies):
    import app.worker.kinds_corporate_memory as job

    monkeypatch.setattr(job, "get_session_analysis_config", lambda: {"model": "m"})
    monkeypatch.setattr(job, "_build_extractor", lambda: Scripted(*replies))
    monkeypatch.setattr(job, "default_embedder", lambda: None)
    return job.run_corporate_memory_improve({"only": "direct"})


def _run_requested_checks(job_id):
    from src.corporate_memory.check_runner import Catalog, run_checks
    from src.repositories import jobs_repo

    fiscal = {
        "title": "Fiscal year",
        "question": "When does our fiscal year start?",
        "must_contain": ["July"],
        "must_not_contain": ["January"],
        "tables": [],
        "metrics": [],
    }
    return run_checks(
        executor=RecordedTurnExecutor(
            marker="fiscal year starts in July", right="It starts in July.", wrong="It starts in January."
        ),
        extractor=DraftingExtractor([fiscal]),
        deadline=time.monotonic() + 3600,
        catalog=Catalog(tables=frozenset(), metrics=frozenset()),
        proposal_ids=jobs_repo().get(job_id)["payload_json"]["proposal_ids"],
    )


def test_suggest_for_everyone_reaches_the_review_queue_with_a_run_check(instance, monkeypatch):
    from src.corporate_memory.explicit_capture import suggest_memory_note
    from app.chat.types import Surface
    from src.repositories import (
        chat_message_repo,
        chat_session_repo,
        improvement_proposals_repo,
        memory_checks_repo,
        memory_notes_repo,
    )

    engine, queued = instance
    earlier, said = "Something else entirely.", "Remember for the whole company: our fiscal year starts in July."
    chat = chat_session_repo().create_session(user_email="u1@example.com", surface=Surface.WEB)
    chat_message_repo().append_message(session_id=chat.id, role="user", content=earlier, turn_id="t0")
    chat_message_repo().append_message(session_id=chat.id, role="assistant", content="Noted.", turn_id="t0")
    chat_message_repo().append_message(session_id=chat.id, role="user", content=said, turn_id="t1")
    note = _remember("Our fiscal year starts in July.")
    assert _signals(engine) == 0
    stored = memory_notes_repo().get(note["id"], reader=MemoryReader.notebook_of_user("u1"))
    turn = {"source_session_id": chat.id, "source_turn_id": "t1"}
    suggest_memory_note(note={**stored, **turn}, user_id="u1", content=None, cfg=ChatConfig())
    assert queued == [1]
    result = _run_fast_path(monkeypatch, _create("Our fiscal year starts in July."))
    [proposal_id] = result["proposal_ids"]
    assert result["checks"]["status"] == "queued" and result["checks"]["proposal_ids"] == [proposal_id]
    assert _run_requested_checks(result["checks"]["job_id"])["claimed"] == 1
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    evaluation = memory_checks_repo().latest_evaluation(proposal_id, reader=MemoryReader.organisation())
    assert proposal["status"] == "verified"
    assert (evaluation["status"], evaluation["finished_at"] is not None) == ("verified", True)
    assert [(e["source"], e["thread_id"], e["user_id"]) for e in proposal["evidence"]] == [("chat", "s1", "u1")]
    assert proposal["evidence"][0]["evidence_quote"] == said
    assert proposal["support_distinct_users"] == 1


def test_save_for_me_writes_no_signal(instance):
    from src.repositories import memory_notes_repo

    engine, queued = instance
    note = _remember("Our fiscal year starts in July.")
    memory_notes_repo().approve(note["id"], reader=MemoryReader.notebook_of_user("u1"))
    assert _signals(engine) == 0 and queued == []


def test_an_unconfirmed_call_on_a_line_writes_nothing(instance):
    engine, queued = instance
    _remember("Our fiscal year starts in July.")
    assert _signals(engine) == 0 and queued == []


def test_two_facts_in_one_turn_are_two_signals_and_two_proposals(instance, monkeypatch):
    from src.corporate_memory.explicit_capture import suggest_memory_note
    from src.repositories import memory_notes_repo

    engine, _ = instance
    for content in ("Our fiscal year starts in July.", "Test orders never count as revenue."):
        note = _remember(content)
        suggest_memory_note(
            note=memory_notes_repo().get(note["id"], reader=MemoryReader.notebook_of_user("u1")),
            user_id="u1",
            content=None,
            cfg=ChatConfig(),
        )
    assert _signals(engine) == 2
    result = _run_fast_path(
        monkeypatch, _create("Our fiscal year starts in July."), _create("Test orders never count as revenue.")
    )
    assert len(result["proposal_ids"]) == 2


def test_without_a_line_the_signal_is_unconfirmed_and_carries_no_support(instance, monkeypatch):
    from src.repositories import improvement_proposals_repo

    engine, queued = instance
    out = _remember("Our fiscal year starts in July.", confirm_line=False)
    assert out["status"] == "queued_for_review" and queued == [1]
    result = _run_fast_path(monkeypatch, _create("Our fiscal year starts in July."))
    proposal = improvement_proposals_repo().get(result["proposal_ids"][0], reader=MemoryReader.organisation())
    assert proposal["support_distinct_users"] == 0
