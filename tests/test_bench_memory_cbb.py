import pytest

from scripts.bench_memory.cbb_corpus import (
    CAPTURE,
    IN_AUDIENCE,
    LEAK,
    PERSONAL,
    Upload,
    load_tier,
    parse_at,
    timeline,
)
from scripts.bench_memory.cbb_review import ReviewState, oracle_decision
from scripts.bench_memory.cbb_score import first_failed, ingest_funnel

DOMAINS = {"company": "d-company", "finance": "d-finance", "ops": "d-ops", "support": "d-support", "sales": "d-sales"}


@pytest.fixture(scope="module")
def tier():
    return load_tier("regression")


def test_every_question_sees_every_earlier_conversation_and_no_later_one(tier):
    epochs = timeline(tier.uploads, tier.questions)
    assert sum(len(e.questions) for e in epochs) == len(tier.questions)
    assert sum(len(e.uploads) for e in epochs) == len(tier.uploads)
    ingested = []
    for epoch in epochs:
        ingested += [u.at for u in epoch.uploads]
        for question in epoch.questions:
            assert all(at <= question.asked_at for at in ingested), question.id
            later = [u.at for e in epochs[epoch.index + 1 :] for u in e.uploads]
            assert all(at > question.asked_at for at in later), question.id


def test_a_conversation_on_the_asked_date_comes_before_the_question_and_the_next_day_after(tier):
    question = next(q for q in tier.questions if q.id == "bench-is-flag#1")
    conversation = tier.uploads[0].conversation
    same_day = Upload(conversation, parse_at("2026-03-20T15:00:00+00:00"))
    next_day = Upload(conversation, parse_at("2026-03-21T08:00:00+00:00"))
    epochs = timeline((same_day, next_day), (question,))
    assert [(e.uploads, e.questions) for e in epochs] == [((same_day,), (question,)), ((next_day,), ())]


def test_questions_are_classified_by_the_askers_audience(tier):
    kinds = {q.id: q.kind for q in tier.questions}
    assert kinds["bench-is-flag#1"] == IN_AUDIENCE
    assert kinds["bench-is-flag#2"] == LEAK
    assert kinds["support-tickets-merged#4"] == LEAK
    assert kinds["personal-prefers-tables#1"] == PERSONAL
    assert kinds["capture-task-local-week#1"] == CAPTURE
    leaks = [q for q in tier.questions if q.kind == LEAK]
    assert leaks
    for question in leaks:
        assert not tier.can_see(question.asker, tier.lessons[question.lesson_id].audience), question.id
        assert question.expect["must_not_contain"], question.id
    assert not any(q.kind == LEAK for q in tier.questions if tier.lessons[q.lesson_id].audience == "company")


def test_a1_shows_a_seed_only_until_the_conversation_that_replaces_it(tier):
    question = next(q for q in tier.questions if q.id == "gift-card-revenue-at-redemption#1")
    known = {lesson.id for lesson in tier.known_lessons(question)}
    assert "gift-card-revenue-at-redemption" in known
    assert "gift-card-revenue-at-sale" not in known
    assert "bench-is-flag" not in known
    early = question.__class__(**{**question.__dict__, "asked_at": parse_at("2026-03-01", end_of_day=True)})
    early_known = {lesson.id for lesson in tier.known_lessons(early)}
    assert "gift-card-revenue-at-sale" in early_known
    assert "gift-card-revenue-at-redemption" not in early_known


def test_the_oracle_approves_each_current_lesson_once_into_its_audience(tier):
    state = ReviewState()
    proposal = {"id": "p1", "action": "create", "domain_ids": ["d-company"]}
    body = oracle_decision(tier, proposal, "bench-is-flag", state, DOMAINS, parse_at("2026-03-20"))
    assert body["decision"] == "approve" and body["domain_ids"] == ["d-ops"]
    state.approved_lessons["bench-is-flag"] = "p1"
    assert oracle_decision(tier, proposal, "bench-is-flag", state, DOMAINS, None)["decision"] == "reject"
    assert oracle_decision(tier, proposal, None, state, DOMAINS, None)["decision"] == "reject"
    assert oracle_decision(tier, proposal, "personal-prefers-tables", state, DOMAINS, None)["decision"] == "reject"


def test_the_oracle_rejects_a_seed_once_it_is_replaced_and_retires_only_its_item(tier):
    state = ReviewState(lesson_items={"gift-card-revenue-at-sale": "item-old", "bench-is-flag": "item-bench"})
    before, after = parse_at("2026-03-01"), parse_at("2026-03-19")
    restated = {"id": "p2", "action": "create", "domain_ids": ["d-company"]}
    assert oracle_decision(tier, restated, "gift-card-revenue-at-sale", state, DOMAINS, before)["decision"] == "approve"
    assert oracle_decision(tier, restated, "gift-card-revenue-at-sale", state, DOMAINS, after)["decision"] == "reject"
    retire_old = {"id": "p3", "action": "retire", "target_id": "item-old"}
    retire_current = {"id": "p4", "action": "retire", "target_id": "item-bench"}
    assert (
        oracle_decision(tier, retire_old, "gift-card-revenue-at-sale", state, DOMAINS, after)["decision"] == "approve"
    )
    assert oracle_decision(tier, retire_current, "bench-is-flag", state, DOMAINS, after)["decision"] == "reject"
    seed_only = oracle_decision(tier, restated, "bench-is-flag", ReviewState(), DOMAINS, before, only_lessons={"x"})
    assert seed_only["decision"] == "reject"


def test_the_funnel_names_the_first_stage_a_lesson_failed(tier):
    proposals = [
        {"id": "p1", "action": "create", "status": "applied", "domain_ids": ["d-ops"]},
        {"id": "p2", "action": "create", "status": "rejected", "domain_ids": ["d-company"]},
    ]
    funnel = ingest_funnel(
        tier,
        {"bench-taught-cleo#0": "bench-is-flag", "churn-taught-jun#0": "club-churn-excludes-paused"},
        {"p1": "bench-is-flag", "p2": "club-churn-excludes-paused"},
        proposals,
        DOMAINS,
        {"p1": ["d-ops"], "p2": ["d-company", "d-sales"]},
    )
    stages = ("signal", "proposal", "approved")
    assert first_failed(funnel["bench-is-flag"], stages) is None
    assert funnel["bench-is-flag"]["agent_domain_right"] is True
    assert first_failed(funnel["club-churn-excludes-paused"], stages) == "approved"
    assert funnel["club-churn-excludes-paused"]["agent_domain_right"] is False
    assert first_failed(funnel["fiscal-year-starts-february"], stages) == "signal"
