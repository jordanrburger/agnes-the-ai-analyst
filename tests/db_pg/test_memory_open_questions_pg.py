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


def _signal(engine, subject, user, thread, minutes_ago=0, version=None):
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    version = SIGNALS_PROMPT_VERSION if version is None else version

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
        prompt_version=version,
        rows=rows,
    )
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE memory_signals SET created_at = now() - make_interval(mins => :m) "
                "WHERE source = 'chat' AND thread_id = :t AND prompt_version = :v"
            ),
            {"m": minutes_ago, "t": thread, "v": version},
        )
    return rows


def _captured(engine, thread, version):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_signal_captures (source, thread_id, prompt_version, status, attempts, updated_at) "
                "VALUES ('chat', :t, :v, 'complete', 1, now()) ON CONFLICT DO NOTHING"
            ),
            {"t": thread, "v": version},
        )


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


def test_history_carries_across_prompt_versions_without_counting_a_reread_twice(open_world):
    from src.corporate_memory.open_questions import dismiss_open_question, list_open_questions
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION as current

    subject = "Do trainee hours count toward utilization?"
    _signal(open_world, subject, "u1", "old-only", 90, version=current - 1)
    _signal(open_world, subject, "u2", "reread", 80, version=current - 1)
    _signal(open_world, subject, "u2", "reread", 5)
    (question,) = list_open_questions(include_decided=False, limit=50)
    assert (question.conversations, question.signals) == (2, 2)
    assert question.versions == {str(current - 1): 1, str(current): 1}

    _captured(open_world, "old-only", current)
    (question,) = list_open_questions(include_decided=False, limit=50)
    assert question.conversations == 1

    dismiss_open_question(question.question_id, actor_id="admin1", note=None)
    _signal(open_world, subject, "u3", "history", 120, version=current - 1)
    assert list_open_questions(include_decided=False, limit=50) == []


def _topic_world(groups):
    from src.repositories import session_facets_repo, session_topics_repo
    from src.session_analysis.taxonomy import MatchPolicy

    def vec(*head):
        return [*head, *([0.0] * (384 - len(head)))]

    centroids = {1: vec(0.9, 0.1), 2: vec(0.1, 0.9)}
    now = datetime(2026, 10, 1, tzinfo=UTC)
    for threads in groups.values():
        for thread in threads:
            session_facets_repo().upsert(
                {
                    "source": "chat",
                    "thread_id": thread,
                    "extracted_at": now,
                    "model": "m",
                    "prompt_version": 1,
                    "task_label": "x",
                    "conversation_end": now,
                }
            )
    topics = session_topics_repo()
    topics.start_run("run-1", created_at=now, random_seed=1, n_init=1, embedding_model="m", embedding_version=1)
    topics.complete_run(
        "run-1",
        topics=[
            {
                "topic_id": t,
                "size": len(threads),
                "centroid": centroids[t],
                "mean_distance": 0.1,
                "medoid_source": "chat",
                "medoid_thread_id": threads[0],
                "provisional_name": f"topic {t}",
                "is_misc": False,
            }
            for t, threads in groups.items()
        ],
        assignments=[
            {
                "source": "chat",
                "thread_id": thread,
                "topic_id": t,
                "distance": 0.1,
                "assigned_by": "fit",
                "assigned_at": now,
            }
            for t, threads in groups.items()
            for thread in threads
        ],
        k=len(groups),
        n_conversations=sum(len(v) for v in groups.values()),
        mean_distance=0.1,
        completed_at=now,
        match_policy=MatchPolicy(),
    )


def test_paraphrases_merge_through_a_shared_conversation_topic(open_world):
    from src.corporate_memory.open_questions import OpenQuestionError, get_open_question, list_open_questions

    _topic_world({1: ["a1", "a2", "a3"], 2: ["b1"]})
    _signal(open_world, "Do trainee hours count toward utilization?", "u1", "a1", 30)
    _signal(open_world, "Do trainee hours count toward utilization?", "u2", "a2", 25)
    _signal(open_world, "Should utilization count trainee hours?", "u3", "a3", 20)
    _signal(open_world, "Do trainee hours count for bonuses?", "u4", "b1", 10)
    questions = {q.subject: q for q in list_open_questions(include_decided=False, limit=50)}
    assert set(questions) == {"Do trainee hours count toward utilization?", "Do trainee hours count for bonuses?"}
    main = questions["Do trainee hours count toward utilization?"]
    assert [v.subject for v in main.wordings] == [
        "Do trainee hours count toward utilization?",
        "Should utilization count trainee hours?",
    ]
    assert (main.distinct_users, main.conversations) == (3, 3)
    assert [t["conversations"] for t in main.topics] == [3]
    assert questions["Do trainee hours count for bonuses?"].paraphrases == []

    detail = get_open_question(main.wordings[1].question_id)
    assert detail.question.question_id == main.question_id
    assert {c["thread_id"] for c in detail.conversations} == {"a1", "a2", "a3"}
    with pytest.raises(OpenQuestionError) as missing:
        get_open_question("0" * 16)
    assert missing.value.code == "question_not_found"


def test_answering_a_group_closes_every_wording_and_a_later_paraphrase_joins_it(open_world):
    from src.corporate_memory.open_questions import answer_open_question, list_open_questions

    _topic_world({1: ["a1", "a2", "a3", "a4"]})
    _signal(open_world, "Do trainee hours count toward utilization?", "u1", "a1", 30)
    _signal(open_world, "Should utilization count trainee hours?", "u2", "a2", 20)
    (group,) = list_open_questions(include_decided=False, limit=50)
    answer_open_question(group.question_id, answer="No, billable hours only.", actor_id="admin1")
    assert list_open_questions(include_decided=False, limit=50) == []

    _signal(open_world, "Does utilization count trainee hours at all?", "u3", "a3", 60)
    assert list_open_questions(include_decided=False, limit=50) == []
    (closed,) = list_open_questions(include_decided=True, limit=50)
    assert (closed.status, len(closed.wordings), closed.distinct_users) == ("answered", 3, 3)

    _signal(open_world, "Does utilization count trainee hours at all?", "u4", "a4", 0)
    (reopened,) = list_open_questions(include_decided=False, limit=50)
    assert (reopened.question_id, reopened.reopened, len(reopened.wordings)) == (group.question_id, True, 3)


def test_a_wrongly_grouped_question_is_split_out_and_stays_out(open_world):
    from src.corporate_memory.open_questions import (
        dismiss_open_question,
        list_open_questions,
        split_open_question,
        unsplit_open_question,
    )

    _topic_world({1: ["a1", "a2", "a3"]})
    _signal(open_world, "Do trainee hours count toward utilization?", "u1", "a1", 30)
    _signal(open_world, "Do trainee hours count toward billing?", "u2", "a2", 20)
    (group,) = list_open_questions(include_decided=False, limit=50)
    stray = next(v for v in group.wordings if "billing" in v.subject)
    dismiss_open_question(group.question_id, actor_id="admin1", note=None)

    assert group.question_id == stray.question_id
    alone = split_open_question(stray.question_id, actor_id="admin1")
    assert (alone.question_id, alone.status, alone.split, len(alone.wordings)) == (stray.question_id, "open", True, 1)
    (rest,) = [q for q in list_open_questions(include_decided=True, limit=50) if q.question_id != stray.question_id]
    assert rest.group_id == rest.question_id
    assert [q.question_id for q in list_open_questions(include_decided=False, limit=50)] == [stray.question_id]
    assert {q.status for q in list_open_questions(include_decided=True, limit=50)} == {"dismissed", "open"}

    _signal(open_world, "Do trainee hours count toward billing?", "u3", "a3", 0)
    assert len(list_open_questions(include_decided=True, limit=50)) == 2
    regrouped = unsplit_open_question(stray.question_id, actor_id="admin1")
    assert len(regrouped.wordings) == 2


def test_an_admin_merges_questions_no_topic_groups_and_one_dismissal_closes_both(open_world):
    from src.corporate_memory.open_questions import (
        OpenQuestionError,
        dismiss_open_question,
        list_open_questions,
        merge_open_questions,
    )

    _signal(open_world, "Which revenue measure is official?", "u1", "c1", 30)
    _signal(open_world, "Is net revenue or booked revenue the headline figure?", "u1", "c2", 20)
    _signal(open_world, "Is net revenue or booked revenue the headline figure?", "u2", "c3", 10)
    first, second = list_open_questions(include_decided=False, limit=50)
    with pytest.raises(OpenQuestionError) as alone:
        merge_open_questions([first.question_id, first.question_id], actor_id="admin1")
    assert alone.value.code == "nothing_to_merge"

    from src.corporate_memory.open_questions import set_open_question_domain
    from src.repositories import memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    memory_domains_repo().ensure_seed(domain_id="md_sales", slug="sales", name="Sales")
    set_open_question_domain(first.question_id, domain_id="md_finance", actor_id="admin1")
    set_open_question_domain(second.question_id, domain_id="md_sales", actor_id="admin1")
    merged = merge_open_questions([second.question_id, first.question_id], actor_id="admin1")
    assert (merged.question_id, merged.domain_id) == (first.question_id, "md_finance")
    assert (merged.distinct_users, merged.conversations, merged.group_id) == (2, 3, first.question_id)
    dismiss_open_question(second.question_id, actor_id="admin1", note="Owner decides")
    assert list_open_questions(include_decided=False, limit=50) == []
    (closed,) = list_open_questions(include_decided=True, limit=50)
    assert {v.status for v in closed.wordings} == {"dismissed"}


def test_a_group_carries_its_owning_domain(open_world):
    from src.corporate_memory.open_questions import OpenQuestionError, list_open_questions, set_open_question_domain
    from src.repositories import memory_domains_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    _signal(open_world, "Which revenue measure is official?", "u1", "c1", 30)
    (question,) = list_open_questions(include_decided=False, limit=50)
    assert (
        set_open_question_domain(question.question_id, domain_id="md_finance", actor_id="admin1").domain_id
        == "md_finance"
    )
    with pytest.raises(OpenQuestionError) as unknown:
        set_open_question_domain(question.question_id, domain_id="md_missing", actor_id="admin1")
    assert unknown.value.code == "unknown_domain"
    assert set_open_question_domain(question.question_id, domain_id=None, actor_id="admin1").domain_id is None


def test_similar_questions_are_suggested_never_merged_with_or_without_topics(open_world):
    from src.corporate_memory.open_questions import list_open_questions

    _signal(open_world, "Are trainee hours excluded from utilization?", "u1", "c1", 30)
    _signal(open_world, "Do trainee hours count toward utilization?", "u2", "c2", 20)
    _signal(open_world, "Which revenue measure is the official definition?", "u3", "c3", 10)
    questions = {q.subject: q for q in list_open_questions(include_decided=False, limit=50)}
    assert len(questions) == 3
    excluded = questions["Are trainee hours excluded from utilization?"]
    toward = questions["Do trainee hours count toward utilization?"]
    assert excluded.suggested == [(toward.question_id, toward.subject)]
    assert questions["Which revenue measure is the official definition?"].suggested == []

    _topic_world({1: ["c1", "c3", "c4"], 2: ["c2"]})
    _signal(open_world, "Should trainee hours be left out of the utilization figure?", "u4", "c4", 5)
    questions = {q.subject: q for q in list_open_questions(include_decided=False, limit=50)}
    assert len(questions) == 4
    left_out = questions["Should trainee hours be left out of the utilization figure?"]
    excluded = questions["Are trainee hours excluded from utilization?"]
    assert excluded.suggested == [(toward.question_id, toward.subject), (left_out.question_id, left_out.subject)]
    assert questions["Which revenue measure is the official definition?"].suggested == []


def test_merging_closed_groups_follows_the_latest_decision_not_an_older_reopening(open_world):
    from src.corporate_memory.open_questions import dismiss_open_question, list_open_questions, merge_open_questions

    _signal(open_world, "Which revenue measure is official?", "u1", "c1", 60)
    (older,) = list_open_questions(include_decided=False, limit=50)
    dismiss_open_question(older.question_id, actor_id="admin1", note=None)
    _signal(open_world, "Which revenue measure is official?", "u2", "c2", 0)
    _signal(open_world, "Is booked revenue the headline figure?", "u3", "c3", 0)
    newer = next(q for q in list_open_questions(include_decided=False, limit=50) if q.question_id != older.question_id)
    dismiss_open_question(newer.question_id, actor_id="admin1", note=None)
    assert [q.question_id for q in list_open_questions(include_decided=False, limit=50)] == [older.question_id]

    with open_world.begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_open_questions SET decided_at = now() + interval '1 minute' WHERE question_id = :q"),
            {"q": newer.question_id},
        )
    merge_open_questions([older.question_id, newer.question_id], actor_id="admin1")
    assert list_open_questions(include_decided=False, limit=50) == []
