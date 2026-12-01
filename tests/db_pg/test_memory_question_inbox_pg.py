from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.corporate_memory.question_routing import (
    ADMIN,
    CURATOR,
    DECISION_OWNER,
    METRIC_OWNER,
    TEACHER,
    candidates,
    metric_owners_for,
    metric_ref,
)

pytestmark = pytest.mark.pg

NRR = "Does net revenue retention include churned accounts?"
NRR_ALIKE = "Does net revenue retention include churned accounts from the old plan?"


def test_candidates_follow_the_order_and_skip_askers():
    found = candidates(
        metric_owners=["owner"],
        teachers=["teacher", "owner"],
        curators=["curator", "asker"],
        admins=["admin", "curator"],
        askers=["asker"],
    )
    assert [(c.user_id, c.reason) for c in found] == [
        ("owner", METRIC_OWNER),
        ("teacher", TEACHER),
        ("curator", CURATOR),
        ("admin", ADMIN),
    ]


def test_business_owner_order_puts_curators_before_teachers_and_decision_owners_before_admins():
    found = candidates(
        metric_owners=["owner"],
        teachers=["teacher"],
        curators=["curator"],
        admins=["admin", "decider"],
        decision_owners=["decider"],
    )
    assert [(c.user_id, c.reason) for c in found] == [
        ("owner", METRIC_OWNER),
        ("curator", CURATOR),
        ("teacher", TEACHER),
        ("decider", DECISION_OWNER),
        ("admin", ADMIN),
    ]


def test_metric_owner_is_found_by_the_metric_name_in_the_question():
    metrics = [
        metric_ref("m1", "owner", ["net_revenue_retention", "Net Revenue Retention"]),
        metric_ref("m2", "other", ["revenue"]),
    ]
    assert metric_owners_for([NRR], metrics) == ["owner", "other"]
    assert metric_owners_for(["Is net revenue retained after churn?"], metrics) == ["other"]
    assert metric_owners_for(["What is the fiscal year?"], metrics) == []


def test_a_curators_not_me_drops_an_unconfirmed_suggested_domain():
    from src.corporate_memory.open_questions import OpenQuestion, QuestionWording
    from src.corporate_memory.question_inbox import RoutingContext

    def question(**kwargs):
        base = dict(
            question_id="q1",
            question_key="k1",
            subject=NRR,
            status="open",
            reopened=False,
            signals=1,
            distinct_users=1,
            conversations=1,
            first_seen_at=None,
            last_seen_at=None,
            suggested_domain_id="finance",
            suggested_domain_confident=True,
        )
        return OpenQuestion(**{**base, **kwargs})

    context = RoutingContext(
        metrics=[],
        teachers_by_topic={},
        curators_by_domain={"finance": ["curator"]},
        admins=["admin"],
        groups=[],
        curator_passes={"k1": {"curator"}},
    )
    unconfirmed = question()
    unconfirmed.wordings = [QuestionWording("q1", "k1", NRR, "open", 1, 1, 1, None, False)]
    assert context.domain_for(unconfirmed) is None
    assert [c.user_id for c in context.candidates(unconfirmed)] == ["admin"]
    confirmed = question(domain_id="finance")
    confirmed.wordings = unconfirmed.wordings
    assert context.domain_for(confirmed) == "finance"
    context.curator_passes = {}
    assert context.domain_for(unconfirmed) == "finance"


@pytest.fixture
def ask_world(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.corporate_memory import open_questions, question_inbox
    from src.repositories import users_repo

    for user_id in ("asker", "owner", "curator", "admin"):
        users_repo().create(id=user_id, email=f"{user_id}@example.com", name=user_id)
    monkeypatch.setattr(open_questions, "_enqueue", lambda: True)
    monkeypatch.setattr(question_inbox, "asks_on", lambda: True)
    monkeypatch.setattr(
        question_inbox, "_metrics", lambda: [metric_ref("m1", "owner", ["net revenue retention", "NRR"])]
    )
    monkeypatch.setattr(question_inbox, "_curators_by_domain", lambda: {})
    monkeypatch.setattr("app.notifications.admin_recipients", lambda: [{"id": "admin"}, {"id": "curator"}])
    return pg_engine_with_schema


def _signal(subject: str, user: str, thread: str, audience: str = "org-wide") -> None:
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
                "audience_hint": audience,
                "entities": [],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )


def _person(user_id: str) -> dict:
    from src.repositories import users_repo

    return users_repo().get_by_id(user_id)


def _open_asks(engine) -> list[tuple[str, str, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT user_id, subject, routed_as FROM memory_question_asks WHERE outcome IS NULL ORDER BY user_id"
            )
        ).all()
    return [tuple(row) for row in rows]


def test_ask_goes_to_the_metric_owner_then_on_after_not_me(ask_world):
    from src.corporate_memory import question_inbox
    from src.repositories import memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    assert question_inbox.run_asks()["asked"] == 1
    assert _open_asks(ask_world) == [("owner", NRR, METRIC_OWNER)]
    with ask_world.connect() as conn:
        kinds = conn.execute(sa.text("SELECT kind FROM notifications WHERE user_id = 'owner'")).scalars().all()
    assert kinds == ["memory_question_ask"]

    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    question_inbox.not_me(ask["id"], user_id="owner")
    assert _open_asks(ask_world) == [("admin", NRR, ADMIN)]
    assert question_inbox.run_asks()["asked"] == 0


def test_a_question_the_screen_holds_back_is_never_asked(ask_world, monkeypatch):
    from src.corporate_memory import question_asks, question_inbox

    _signal(NRR, "asker", "c1")
    monkeypatch.setattr(question_asks, "question_is_offerable", lambda question, people=None: question.subject != NRR)
    assert question_inbox.run_asks()["asked"] == 0
    assert _open_asks(ask_world) == []


def test_answer_merges_the_ticked_lookalikes_and_closes_them_all(ask_world):
    from src.corporate_memory import question_inbox
    from src.corporate_memory.open_questions import list_open_questions
    from src.repositories import memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    _signal(NRR_ALIKE, "asker", "c2")
    assert question_inbox.run_asks()["asked"] == 1
    assert _open_asks(ask_world) == [("owner", NRR, METRIC_OWNER)]
    assert question_inbox.run_asks()["asked"] == 0
    assert question_inbox.unasked_open_question_count() == 0
    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    _, question = question_inbox.ask_detail(ask["id"], user=_person("owner"))
    assert question is not None
    lookalikes = [question_id for question_id, _ in question.suggested]
    assert len(lookalikes) == 1

    settled = question_inbox.answer(
        ask["id"],
        user=_person("owner"),
        text="Yes, churned accounts count as lost revenue.",
        merge_question_ids=lookalikes,
    )
    assert settled["outcome"] == "answered" and settled["answer_signal_id"]
    assert list_open_questions(include_decided=False, limit=50) == []
    assert _open_asks(ask_world) == []
    with ask_world.connect() as conn:
        outcomes = conn.execute(
            sa.text("SELECT outcome, answer_signal_id IS NOT NULL FROM memory_question_asks ORDER BY subject")
        ).all()
    assert [tuple(row) for row in outcomes] == [("answered", True)]


def test_a_lookalike_by_meaning_alone_gets_its_own_ask(ask_world, monkeypatch):
    from src.corporate_memory import item_vectors, question_inbox
    from src.corporate_memory.open_questions import list_open_questions
    from src.repositories import search_index_repo

    paraphrase = "When a client leaves, is their money still in the retention figure?"
    _signal(NRR, "asker", "c1")
    _signal(paraphrase, "asker", "c2")
    model = item_vectors.VectorModel("bge-m3|3|test", "bge-m3", None)
    monkeypatch.setattr(item_vectors, "vector_model", lambda: model)
    ids = {q.subject: q.question_id for q in list_open_questions(include_decided=False, limit=50)}
    item_vectors.refresh(item_vectors.QUESTION_KIND, {question_id: subject for subject, question_id in ids.items()})
    index = search_index_repo()
    rows = index.documents_missing(model.fingerprint, 10, kinds=[item_vectors.QUESTION_KIND])
    index.set_vectors(model.fingerprint, [(doc_id, [1.0, 0.0, 0.0]) for doc_id, _, _ in rows])

    admin_view = {q.question_id: q for q in list_open_questions(include_decided=False, limit=50)}
    assert [other for other, _ in admin_view[ids[NRR]].suggested] == [ids[paraphrase]]
    assert question_inbox.run_asks()["asked"] == 2
    assert {subject for _, subject, _ in _open_asks(ask_world)} == {NRR, paraphrase}


def test_an_ask_the_person_can_no_longer_open_does_not_cover_its_lookalikes(ask_world):
    from src.corporate_memory import question_inbox
    from src.corporate_memory.open_questions import set_open_question_domain
    from src.repositories import memory_domains_repo, memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    _signal(NRR_ALIKE, "asker", "c2")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    memory_domains_repo().ensure_seed(domain_id="md_hr", slug="hr", name="HR")
    set_open_question_domain(ask["question_id"], domain_id="md_hr", actor_id="admin")
    question_inbox.run_asks()
    assert ("owner", NRR_ALIKE, METRIC_OWNER) in _open_asks(ask_world)


def test_an_answer_is_refused_before_merging_once_the_question_no_longer_reaches_them(ask_world, monkeypatch):
    from src.corporate_memory import question_inbox
    from src.corporate_memory.open_questions import OpenQuestionError, list_open_questions
    from src.repositories import memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    _signal(NRR_ALIKE, "asker", "c2")
    question_inbox.run_asks()
    ask = next(a for a in memory_question_asks_repo().open_for_user("owner", channel="inbox") if a["subject"] == NRR)
    _, question = question_inbox.ask_detail(ask["id"], user=_person("owner"))
    lookalikes = [question_id for question_id, _ in question.suggested]
    monkeypatch.setattr(question_inbox, "still_meant_for", lambda user, question_id: False)
    with pytest.raises(OpenQuestionError) as refused:
        question_inbox.answer(ask["id"], user=_person("owner"), text="Yes.", merge_question_ids=lookalikes)
    assert refused.value.code == "ask_not_found"
    assert len(list_open_questions(include_decided=False, limit=50)) == 2
    assert question_inbox.my_asks(_person("owner")) == []


def test_the_chat_offer_opt_out_does_not_stop_inbox_asks(ask_world):
    from src.corporate_memory import question_inbox
    from src.repositories import user_preferences_repo

    user_preferences_repo().set_question_offers("owner", False)
    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    assert _open_asks(ask_world) == [("owner", NRR, METRIC_OWNER)]


def test_lookalikes_the_person_may_not_see_are_hidden_and_never_merged(ask_world):
    from src.corporate_memory import question_inbox
    from src.corporate_memory.open_questions import OpenQuestionError, list_open_questions
    from src.repositories import memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    _signal(NRR_ALIKE, "asker", "c2", audience="personal")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    assert ask["subject"] == NRR
    restricted = next(q for q in list_open_questions(include_decided=False, limit=50) if q.subject == NRR_ALIKE)
    _, question = question_inbox.ask_detail(ask["id"], user=_person("owner"))
    assert question.suggested == []
    with pytest.raises(OpenQuestionError) as refused:
        question_inbox.answer(
            ask["id"], user=_person("owner"), text="Yes.", merge_question_ids=[restricted.question_id]
        )
    assert refused.value.code == "not_a_suggested_merge"


def test_an_answer_settled_by_the_sweep_in_between_still_succeeds(ask_world, monkeypatch):
    from src.corporate_memory import question_asks, question_inbox
    from src.repositories import memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    real = question_asks.answer_open_question

    def answer_then_sweep(question_id, **kwargs):
        answered = real(question_id, **kwargs)
        question_inbox.close_settled_elsewhere()
        return answered

    monkeypatch.setattr(question_asks, "answer_open_question", answer_then_sweep)
    settled = question_inbox.answer(ask["id"], user=_person("owner"), text="Yes.", merge_question_ids=[])
    assert settled["outcome"] == "answered" and settled["answer_signal_id"]


def test_not_me_while_the_daily_run_holds_the_lock_queues_a_follow_up_run(ask_world):
    from src.corporate_memory import question_inbox
    from src.repositories import memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    with memory_question_asks_repo().routing_lock():
        question_inbox.not_me(ask["id"], user_id="owner")
    assert _open_asks(ask_world) == []
    with ask_world.connect() as conn:
        queued = conn.execute(
            sa.text("SELECT count(*) FROM jobs WHERE kind = 'memory-question-asks' AND status = 'queued'")
        ).scalar()
    assert queued == 1
    question_inbox.run_asks()
    assert _open_asks(ask_world) == [("admin", NRR, ADMIN)]


def test_an_admin_answer_closes_the_ask_and_a_later_dismiss_cannot_overwrite_it(ask_world):
    from src.corporate_memory import question_inbox
    from src.corporate_memory.open_questions import OpenQuestionError, answer_open_question, find_open_question
    from src.repositories import memory_question_asks_repo

    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    answer_open_question(ask["question_id"], answer="Yes, they count.", actor_id="admin")
    assert question_inbox.my_asks(_person("owner")) == []
    with pytest.raises(OpenQuestionError) as refused:
        question_inbox.dismiss(ask["id"], user=_person("owner"), note=None)
    assert refused.value.code == "question_decided"
    assert find_open_question(ask["question_id"]).status == "answered"
    assert question_inbox.close_settled_elsewhere() == 1
    assert memory_question_asks_repo().get(ask["id"])["outcome"] == "expired"


def test_a_confident_suggested_domain_reaches_curators_without_curator_routing(ask_world, monkeypatch):
    from src.corporate_memory import question_inbox
    from src.repositories import memory_domains_repo

    memory_domains_repo().ensure_seed(
        domain_id="md_fin", slug="finance", name="Net revenue retention include churned accounts"
    )
    monkeypatch.setattr(question_inbox, "_metrics", lambda: [])
    monkeypatch.setattr(question_inbox, "_curators_by_domain", lambda: {"md_fin": ["curator"]})
    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    assert _open_asks(ask_world) == [("curator", NRR, CURATOR)]


def test_nobody_gets_a_fourth_ask_in_a_week(ask_world):
    from src.corporate_memory import question_inbox

    subjects = [
        "Is NRR reported monthly?",
        "Who approves NRR targets?",
        "Where is NRR defined for partners?",
        "Does NRR exclude one-off fees?",
    ]
    for index, subject in enumerate(subjects):
        _signal(subject, "asker", f"c{index}")
    question_inbox.run_asks()
    by_user: dict[str, int] = {}
    for user_id, _, _ in _open_asks(ask_world):
        by_user[user_id] = by_user.get(user_id, 0) + 1
    assert by_user["owner"] == 3 and sum(by_user.values()) == 4


def test_an_unsettled_ask_expires_after_a_week(ask_world):
    from src.corporate_memory import question_inbox

    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    assert question_inbox.expire(datetime.now(UTC) + timedelta(days=8)) == 1
    assert question_inbox.health(since=datetime.now(UTC) - timedelta(days=1))["expired"] == 1


def test_a_curator_asks_the_decision_owners_and_they_get_it_in_their_digest(ask_world, monkeypatch):
    from src.corporate_memory import owner_digest, question_inbox, question_routing
    from src.repositories import memory_domains_repo, memory_question_asks_repo

    memory_domains_repo().ensure_seed(
        domain_id="md_fin", slug="finance", name="Net revenue retention include churned accounts"
    )
    for module in (question_routing, question_inbox, owner_digest):
        monkeypatch.setattr(module, "owners_on", lambda: True)
    monkeypatch.setattr("app.instance_config.get_company_decisions_enabled", lambda: True)
    monkeypatch.setattr("src.company_decisions.routing.owners_by_domain", lambda: {"md_fin": ["owner"]})
    monkeypatch.setattr(question_inbox, "_metrics", lambda: [])
    monkeypatch.setattr(question_inbox, "_curators_by_domain", lambda: {"md_fin": ["curator"]})
    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("curator", channel="inbox")[0]

    settled, request = question_inbox.pass_on(ask["id"], user=_person("curator"), reason="A partner decides this")

    assert settled["outcome"] == "escalated"
    assert (request["domain_id"], request["context"], request["passed_by"]) == (
        "md_fin",
        "A partner decides this",
        "curator",
    )
    assert question_inbox.run_asks()["asked"] == 0
    assert owner_digest.run_owner_digest(datetime(2026, 11, 18, tzinfo=UTC))["owners"] == 1
    with ask_world.connect() as conn:
        title = conn.execute(
            sa.text("SELECT title FROM notifications WHERE user_id = 'owner' AND kind = 'memory_owner_digest'")
        ).scalar_one()
    assert title == "1 item waits on you"


def test_only_a_curator_of_the_domain_may_ask_its_decision_owners(ask_world, monkeypatch):
    from src.corporate_memory import question_inbox, question_routing
    from src.corporate_memory.open_questions import OpenQuestionError
    from src.repositories import memory_question_asks_repo

    for module in (question_routing, question_inbox):
        monkeypatch.setattr(module, "owners_on", lambda: True)
    monkeypatch.setattr("app.instance_config.get_company_decisions_enabled", lambda: True)
    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("owner", channel="inbox")[0]
    with pytest.raises(OpenQuestionError) as refused:
        question_inbox.pass_on(ask["id"], user=_person("owner"), reason="A partner decides this")
    assert refused.value.code == "not_a_curator"


def test_passing_on_moves_an_open_domainless_request_to_the_curators_domain(ask_world, monkeypatch):
    from src.corporate_memory import question_inbox, question_routing
    from src.corporate_memory.open_questions import find_open_question
    from src.repositories import decision_requests_repo, memory_domains_repo, memory_question_asks_repo
    from src.repositories.decision_requests_pg import ORIGIN_OPEN_QUESTION, new_request_id

    memory_domains_repo().ensure_seed(
        domain_id="md_fin", slug="finance", name="Net revenue retention include churned accounts"
    )
    for module in (question_routing, question_inbox):
        monkeypatch.setattr(module, "owners_on", lambda: True)
    monkeypatch.setattr("app.instance_config.get_company_decisions_enabled", lambda: True)
    monkeypatch.setattr(question_inbox, "_metrics", lambda: [])
    monkeypatch.setattr(question_inbox, "_curators_by_domain", lambda: {"md_fin": ["curator"]})
    _signal(NRR, "asker", "c1")
    question_inbox.run_asks()
    ask = memory_question_asks_repo().open_for_user("curator", channel="inbox")[0]
    question = find_open_question(ask["question_id"])
    filed, _created, _voted = decision_requests_repo().file_open(
        {
            "id": new_request_id(),
            "question": question.subject,
            "question_key": question.question_key,
            "context": None,
            "readings": [],
            "domain_id": None,
            "origin": ORIGIN_OPEN_QUESTION,
            "origin_ref": question.question_id,
            "requested_by": "admin",
            "requested_via": "web",
        }
    )

    _settled, request = question_inbox.pass_on(ask["id"], user=_person("curator"), reason="A partner decides this")

    assert request["id"] == filed["id"]
    assert (request["domain_id"], request["context"], request["passed_by"]) == (
        "md_fin",
        "A partner decides this",
        "curator",
    )


def test_a_hand_off_reads_the_request_under_its_lock(ask_world):
    from src.repositories import decision_requests_repo, memory_domains_repo
    from src.repositories.decision_requests_pg import ORIGIN_OPEN_QUESTION, RequestStateError, new_request_id

    for domain_id, slug in (("md_fin", "finance"), ("md_ops", "operations")):
        memory_domains_repo().ensure_seed(domain_id=domain_id, slug=slug, name=slug.title())
    repo = decision_requests_repo()

    def filed(key: str) -> dict:
        row, _created, _voted = repo.file_open(
            {
                "id": new_request_id(),
                "question": key,
                "question_key": key,
                "context": "Initial notes",
                "readings": [],
                "domain_id": None,
                "origin": ORIGIN_OPEN_QUESTION,
                "origin_ref": None,
                "requested_by": "admin",
                "requested_via": "web",
            }
        )
        return row

    edited = filed("k-edited")
    repo.update_text(edited["id"], {"context": "Corrected notes"})
    handed, moved = repo.hand_off(edited["id"], domain_id="md_fin", user_id="curator", reason="A partner decides this")
    assert (moved, handed["domain_id"], handed["context"]) == (
        True,
        "md_fin",
        "Corrected notes\n\nA partner decides this",
    )

    rerouted = filed("k-rerouted")
    repo.move(rerouted["id"], "md_ops")
    with pytest.raises(RequestStateError) as refused:
        repo.hand_off(rerouted["id"], domain_id="md_fin", user_id="curator", reason="A partner decides this")
    assert refused.value.code == "request_routed_elsewhere"
    assert repo.get(rerouted["id"])["domain_id"] == "md_ops"
