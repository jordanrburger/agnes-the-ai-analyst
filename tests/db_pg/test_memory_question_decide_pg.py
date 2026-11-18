from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def decide_world(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.company_decisions import service
    from src.corporate_memory import open_questions, question_decide
    from src.repositories import users_repo

    monkeypatch.setattr(open_questions, "_enqueue", lambda: True)
    monkeypatch.setattr(question_decide, "decide_on", lambda: True)
    monkeypatch.setattr(question_decide, "decisions_on", lambda: True)
    monkeypatch.setattr(service, "owned_domain_ids", lambda user: None)
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: sent.append((user, payload)))
    for uid, name in (("owner1", "Olga Owner"), ("u1", "Uma One"), ("u2", "Ugo Two"), ("u3", "Una Three")):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=name)
    return pg_engine_with_schema, sent


def _signal(engine, subject, user, thread, hint="org-wide", minutes_ago=0):
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    memory_signals_repo().replace_for_conversation(
        source="chat",
        thread_id=thread,
        conversation_end=datetime(2026, 11, 1, tzinfo=UTC),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": user,
                "signal_kind": "knowledge_missing",
                "subject": subject,
                "statement": "",
                "evidence_quote": subject,
                "evidence_turn_ids": [1],
                "audience_hint": hint,
                "entities": [],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE memory_signals SET created_at = now() - make_interval(mins => :m) "
                "WHERE source = 'chat' AND thread_id = :t"
            ),
            {"m": minutes_ago, "t": thread},
        )


def test_deciding_records_a_decision_closes_the_question_and_tells_each_asker_in_their_words(decide_world):
    from src.corporate_memory.improvements import improvements, to_markdown
    from src.corporate_memory.open_questions import list_open_questions
    from src.corporate_memory.question_decide import resolve
    from src.repositories import company_decisions_repo

    engine, sent = decide_world
    _signal(engine, "Do shadow assignments get utilization credit?", "u1", "c1", minutes_ago=30)
    _signal(engine, "do shadow assignments get  utilization credit?", "u2", "c2", minutes_ago=20)
    _signal(engine, "Do shadow assignments get utilization credit?", "owner1", "c3", minutes_ago=10)
    question = list_open_questions(include_decided=False, limit=50)[0]

    done = resolve(
        question.question_id,
        user={"id": "owner1", "email": "owner1@example.com"},
        target="decision",
        text="Shadow assignments get no utilization credit; they count as learning time.",
        title="Shadow assignments and utilization",
    )

    decision = company_decisions_repo().get(done.decision_id)
    assert (decision["status"], decision["decided_by_user_id"]) == ("active", "owner1")
    assert done.question.status == "decided" and done.question.decision_id == done.decision_id
    assert list_open_questions(include_decided=False, limit=50) == []
    assert done.notified == 2
    assert sorted(user for user, _ in sent) == ["u1", "u2"]
    titles = {user: payload["title"] for user, payload in sent}
    assert titles["u2"] == "Decided: Do shadow assignments get utilization credit?"
    assert all(payload["url"] == f"/decisions/{done.decision_id}" for _, payload in sent)

    now = datetime.now(UTC)
    found = improvements(now - timedelta(days=7), now + timedelta(minutes=1))
    assert [row["id"] for row in found.decisions] == [done.decision_id]
    assert [(q.question_id, q.people, q.decision_title) for q in found.questions] == [
        (question.question_id, 3, "Shadow assignments and utilization")
    ]
    markdown = to_markdown(found)
    assert "## Questions we closed" in markdown and "**Shadow assignments and utilization**" in markdown


def test_a_closed_question_cannot_be_decided_twice(decide_world):
    from src.corporate_memory.open_questions import OpenQuestionError, list_open_questions
    from src.corporate_memory.question_decide import resolve

    engine, _ = decide_world
    _signal(engine, "Is the fiscal year July to June?", "u1", "c1")
    question = list_open_questions(include_decided=False, limit=50)[0]
    owner = {"id": "owner1", "email": "owner1@example.com"}
    resolve(question.question_id, user=owner, target="decision", text="It runs July to June.")
    with pytest.raises(OpenQuestionError) as again:
        resolve(question.question_id, user=owner, target="decision", text="It runs July to June.")
    assert again.value.code == "question_decided"


def test_askers_name_only_people_whose_signals_reach_the_viewer(decide_world):
    from src.corporate_memory.open_questions import list_open_questions
    from src.corporate_memory.question_asks import Directory
    from src.corporate_memory.question_decide import askers

    engine, _ = decide_world
    _signal(engine, "Who approves travel over 5000?", "u1", "c1", minutes_ago=50)
    _signal(engine, "Who approves travel over 5000?", "u1", "c2", minutes_ago=40)
    _signal(engine, "who approves travel over 5000?", "u2", "c3", hint="personal")
    _signal(engine, "Who approves travel over 5000?", "u3", "c4", hint="team")
    question = list_open_questions(include_decided=False, limit=50)[0]
    groups = {"owner1": ["g_ops"], "u3": ["g_sales"]}
    directory = Directory(group_ids_of=lambda p: groups.get(p, []), group_names_of=lambda p: [])

    found = askers(question, "owner1", directory)

    assert [(a.user_id, a.times) for a in found.named] == [("u1", 2)]
    assert found.named[0].first_asked_at < found.named[0].last_asked_at
    assert found.others == 2


def test_a_draft_reads_only_the_wording_and_suggests_a_destination(decide_world):
    from src.corporate_memory.open_questions import list_open_questions
    from src.corporate_memory.question_decide import draft_answer

    engine, _ = decide_world
    _signal(engine, "How is utilization rate calculated?", "u1", "c1")
    question = list_open_questions(include_decided=False, limit=50)[0]
    seen: dict = {}

    class Stub:
        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
            seen["prompt"] = prompt
            return {"answer": "Billable hours over [available hours].", "destination": "metric", "reason": "A formula."}

    drafted = draft_answer(question, domain_name="People", extractor=Stub())

    assert (drafted.answer, drafted.destination, drafted.failure) == (
        "Billable hours over [available hours].",
        "metric",
        None,
    )
    assert "How is utilization rate calculated?" in seen["prompt"] and "People" in seen["prompt"]


def test_a_memory_answer_is_announced_when_its_proposal_is_applied_not_before(decide_world, monkeypatch):
    import time

    from src.corporate_memory import review
    from src.corporate_memory.improvement_agent import run_improvement
    from src.corporate_memory.open_questions import list_open_questions
    from src.corporate_memory.question_decide import resolve

    monkeypatch.setattr(
        review, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 1}
    )
    engine, sent = decide_world
    _signal(engine, "Which fiscal year do we report in?", "u1", "c1")
    question = list_open_questions(include_decided=False, limit=50)[0]
    done = resolve(
        question.question_id,
        user={"id": "owner1", "email": "owner1@example.com"},
        target="memory",
        text="We report in fiscal years that run July to June.",
    )
    assert (done.question.status, done.notified, sent) == ("answered", 0, [])

    class Scripted:
        def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
            return {
                "action": "create",
                "target_id": "",
                "conflict_item_ids": [],
                "title": "fiscal year",
                "statement": "Fiscal years run July to June.",
                "domain_ids": [],
                "reason": "answered open question",
            }

    proposal_id = run_improvement(Scripted(), deadline=time.monotonic() + 60, direct_only=True)["proposal_ids"][0]
    review.decide(proposal_id, decision="approve", actor_id="owner1")

    assert [(user, payload["title"]) for user, payload in sent] == [
        ("u1", "Answered: Which fiscal year do we report in?")
    ]
