from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import time
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def open_world(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.corporate_memory import open_questions, review

    monkeypatch.setattr(open_questions, "_enqueue", lambda: True)
    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    )
    return pg_engine_with_schema


def _signal(engine, subject, user, thread, minutes_ago=0):
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    rows = [
        {
            "signal_ordinal": 0,
            "user_id": user,
            "signal_kind": "knowledge_missing",
            "subject": subject,
            "statement": "",
            "evidence_quote": subject,
            "evidence_turn_ids": [1],
            "audience_hint": "org-wide",
            "entities": [],
            "pii_findings": [],
            "model": "m",
        }
    ]
    memory_signals_repo().replace_for_conversation(
        source="chat",
        thread_id=thread,
        conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=rows,
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE memory_signals SET created_at = now() - make_interval(mins => :m) "
                "WHERE source = 'chat' AND thread_id = :t"
            ),
            {"m": minutes_ago, "t": thread},
        )
    return rows


def test_signals_with_one_wording_group_with_distinct_users(open_world):
    from src.corporate_memory.open_questions import list_open_questions

    _signal(open_world, "Do trainee hours count toward utilization?", "u1", "c1", 30)
    _signal(open_world, "do trainee hours count toward  utilization?", "u2", "c2", 20)
    _signal(open_world, "Is the fiscal year July to June?", "u1", "c3", 10)
    rows = list_open_questions(include_decided=False, limit=50)
    first = next(r for r in rows if "trainee" in r.subject.lower())
    assert (first.signals, first.distinct_users, first.conversations, first.status) == (2, 2, 2, "open")
    assert len(rows) == 2


def test_answering_writes_a_signal_that_becomes_a_proposal(open_world):
    from src.corporate_memory.improvement_agent import run_improvement
    from src.corporate_memory.open_questions import OpenQuestionError, answer_open_question, list_open_questions
    from src.repositories import improvement_proposals_repo, memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_people", slug="people", name="People")
    _signal(open_world, "Do trainee hours count toward utilization?", "u1", "c1", 30)
    question = list_open_questions(include_decided=False, limit=50)[0]
    answered = answer_open_question(
        question.question_id, answer="No; utilization counts billable consultant hours only.", actor_id="admin1"
    )
    assert answered.status == "answered"
    assert list_open_questions(include_decided=False, limit=50) == []
    with pytest.raises(OpenQuestionError) as repeated:
        answer_open_question(question.question_id, answer="No.", actor_id="admin1")
    assert repeated.value.code == "question_decided"

    class Scripted:
        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
            return {
                "action": "create",
                "target_id": "",
                "conflict_item_ids": [],
                "title": "utilization",
                "statement": "Utilization counts billable consultant hours only.",
                "domain_ids": ["md_people"],
                "reason": "answered open question",
            }

    stats = run_improvement(Scripted(), deadline=time.monotonic() + 60, direct_only=True)
    assert stats["direct_signals"] == 1 and len(stats["proposal_ids"]) == 1
    proposal = improvement_proposals_repo().get(stats["proposal_ids"][0], reader=MemoryReader.organisation())
    assert [(e["source"], e["thread_id"]) for e in proposal["evidence"]] == [("open_question", question.question_id)]


def test_new_signals_reopen_a_decided_question(open_world):
    from src.corporate_memory.open_questions import dismiss_open_question, list_open_questions

    _signal(open_world, "Do trainee hours count toward utilization?", "u1", "c1", 30)
    question = list_open_questions(include_decided=False, limit=50)[0]
    dismiss_open_question(question.question_id, actor_id="admin1", note=None)
    assert list_open_questions(include_decided=False, limit=50) == []
    _signal(open_world, "Do trainee hours count toward utilization?", "u3", "c2", 0)
    reopened = list_open_questions(include_decided=False, limit=50)
    assert [(q.question_id, q.reopened) for q in reopened] == [(question.question_id, True)]


def test_recapturing_a_considered_conversation_does_not_reopen(open_world):
    from src.corporate_memory.open_questions import answer_open_question, list_open_questions

    _signal(open_world, "Is the fiscal year July to June?", "u1", "c1", 30)
    question = list_open_questions(include_decided=False, limit=50)[0]
    answer_open_question(question.question_id, answer="Yes, July to June.", actor_id="admin1")
    _signal(open_world, "Is the fiscal year July to June?", "u1", "c1", 0)
    assert list_open_questions(include_decided=False, limit=50) == []


def test_an_empty_answer_is_refused(open_world):
    from src.corporate_memory.open_questions import OpenQuestionError, answer_open_question, list_open_questions

    _signal(open_world, "Q?", "u1", "c1", 5)
    question = list_open_questions(include_decided=False, limit=50)[0]
    with pytest.raises(OpenQuestionError) as exc:
        answer_open_question(question.question_id, answer="   ", actor_id="admin1")
    assert exc.value.code == "empty_answer"


def test_decided_questions_do_not_crowd_out_open_ones(open_world):
    from src.corporate_memory.open_questions import dismiss_open_question, list_open_questions

    _signal(open_world, "Do trainee hours count toward utilization?", "u1", "c1", 30)
    _signal(open_world, "Do trainee hours count toward utilization?", "u2", "c2", 20)
    _signal(open_world, "Is the fiscal year July to June?", "u3", "c3", 10)
    most_asked = list_open_questions(include_decided=False, limit=1)[0]
    dismiss_open_question(most_asked.question_id, actor_id="admin1", note=None)
    assert [q.subject for q in list_open_questions(include_decided=False, limit=1)] == [
        "Is the fiscal year July to June?"
    ]
