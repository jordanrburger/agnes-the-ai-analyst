from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg import test_brain_pages_sync_pg as sync_tests

pytestmark = pytest.mark.pg

world = sync_tests.world


@pytest.fixture
def pages(world, monkeypatch):
    from app.worker import kinds_corporate_memory

    enqueued: list[bool] = []
    monkeypatch.setattr(kinds_corporate_memory, "enqueue_direct_improvement", lambda: enqueued.append(True) or True)
    sync_tests._sync(world.extractor)
    world.revenue = sync_tests._topic_by_slug("revenue")
    world.everyone = world.revenue["artifact_id"]
    world.home = sync_tests._areas()["~home"]["artifact_id"]
    world.enqueued = enqueued
    world.add_user("reader1")
    return world


def _head(artifact_id: str) -> int:
    from src.repositories import artifacts_repo

    return int(artifacts_repo().get(artifact_id)["head_version"])


def _classify() -> dict:
    from src.brain_pages.settle import classify_pending

    return dict(classify_pending())


def _comment(
    w, *, user="reader1", exact=None, body="It is booked quarterly now.", artifact_id=None, version=None, classify=True
):
    from src.artifacts.service import service

    target = artifact_id or w.everyone
    kwargs = {"selector": {"exact": exact}} if exact else {}
    thread = service().create_comment(
        actor={"id": user, "email": f"{user}@example.com", "is_admin": False},
        artifact_id=target,
        page_id="home",
        version_number=version or _head(target),
        body=body,
        **kwargs,
    )
    if classify:
        _classify()
    return thread


def _signals(capture_id: str) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT * FROM memory_signals WHERE capture_id = :c"), {"c": capture_id}).mappings()
        return [dict(r) for r in rows]


def _thread_signals(thread_id: str) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text("SELECT * FROM memory_signals WHERE capture_id LIKE :c ORDER BY capture_id"),
            {"c": f"artcomment:{thread_id}%"},
        ).mappings()
        return [dict(r) for r in rows]


def _link(thread_id: str) -> dict | None:
    from src.repositories import brain_pages_repo

    return brain_pages_repo().comment_link(thread_id)


def _link_items(thread_id: str) -> list[dict]:
    from src.repositories import brain_pages_repo

    return brain_pages_repo().link_items(thread_id)


def _replies(thread_id: str) -> list[dict]:
    from src.repositories import artifact_comments_repo

    return artifact_comments_repo().get_thread(thread_id)["replies"]


def test_statement_comment_records_item_report(pages):
    revenue = pages.ids["revenue"]
    thread = _comment(pages, exact="booked monthly")
    assert _signals(f"artcomment:{thread['id']}") == []
    signals = _signals(f"artcomment:{thread['id']}:{revenue}")
    assert len(signals) == 1
    signal = signals[0]
    assert signal["origin"] == "item_report"
    assert signal["thread_id"] == revenue
    assert signal["source_ref"] == thread["id"]
    assert signal["user_id"] == "reader1"
    assert signal["signal_kind"] == "user_corrected"
    assert signal["statement"] == "It is booked quarterly now."
    assert pages.enqueued == [True]
    link = _link(thread["id"])
    assert link["kind"] == "correction" and link["state"] == "open"
    assert [(r["item_id"], r["signal_id"]) for r in _link_items(thread["id"])] == [(revenue, signal["id"])]


def test_new_comment_waits_for_the_settle_job(pages):
    from src.repositories import jobs_repo

    thread = _comment(pages, exact="booked monthly", classify=False)
    assert _link(thread["id"])["kind"] == "pending"
    assert _thread_signals(thread["id"]) == []
    assert len(jobs_repo().list(status="queued", kind="brain-pages-settle")) == 1


def test_same_thread_once(pages):
    from src.brain_pages.comments import on_comment
    from src.repositories import artifact_comments_repo, artifacts_repo

    thread = _comment(pages, exact="booked monthly")
    stored = artifact_comments_repo().get_thread(thread["id"])
    again = on_comment(artifacts_repo().get(pages.everyone), stored, {"id": "reader1"})
    assert again is None
    _classify()
    assert len(_thread_signals(thread["id"])) == 1
    assert pages.enqueued == [True]


def test_page_comment_records_explicit_capture(pages):
    thread = _comment(pages, body="This page misses the VAT rule.")
    signals = _signals(f"artcomment:{thread['id']}")
    assert len(signals) == 1
    signal = signals[0]
    assert signal["origin"] == "explicit_capture"
    assert signal["source"] == "artifact_comment"
    assert signal["signal_kind"] == "user_corrected"
    assert signal["subject"] == pages.revenue["title"]
    assert signal["statement"] == "This page misses the VAT rule."
    assert signal["confirmed_by_user"] is True and signal["user_id"] == "reader1"
    assert pages.enqueued == [True]
    link = _link(thread["id"])
    assert link["kind"] == "new_knowledge" and link["signal_id"] == signal["id"]
    assert _link_items(thread["id"]) == []


def _structure_requests() -> dict:
    from datetime import UTC, datetime

    from src.brain_pages.sync import Run

    return Run(extractor=None, full=False, now=datetime.now(UTC))._requests()


def test_overview_comment_becomes_structure_request(pages):
    thread = _comment(pages, artifact_id=pages.home, body="Pricing should be its own area.")
    assert _link(thread["id"])["kind"] == "structure"
    assert _thread_signals(thread["id"]) == []
    assert _structure_requests() == {"everyone": [(thread["id"], "Pricing should be its own area.")]}
    assert pages.enqueued == []


def test_comment_naming_two_items_records_two_signals(pages):
    revenue, eur = pages.ids["revenue"], pages.ids["revenue2"]
    pages.extractor.classify = {"kind": "correction", "item_ids": [revenue, eur, "not-on-the-page"]}
    thread = _comment(pages, body="It is booked quarterly and reported in USD.")
    signals = _thread_signals(thread["id"])
    assert sorted(s["capture_id"] for s in signals) == sorted(
        [f"artcomment:{thread['id']}:{revenue}", f"artcomment:{thread['id']}:{eur}"]
    )
    assert {s["origin"] for s in signals} == {"item_report"}
    assert {r["item_id"] for r in _link_items(thread["id"])} == {revenue, eur}
    assert _link(thread["id"])["kind"] == "correction"


def test_routing_twice_records_once(pages):
    from src.repositories import brain_pages_repo

    revenue, eur = pages.ids["revenue"], pages.ids["revenue2"]
    pages.extractor.classify = {"kind": "correction", "item_ids": [revenue, eur]}
    thread = _comment(pages, body="It is booked quarterly and reported in USD.")
    brain_pages_repo().set_link_kind(thread["id"], "pending")
    pages.extractor.classify = {"kind": "new_knowledge", "item_ids": []}
    _classify()
    assert len(_thread_signals(thread["id"])) == 2
    assert len(_link_items(thread["id"])) == 2
    assert _link(thread["id"])["kind"] == "correction"


def test_none_gets_no_signal_and_no_reply(pages):
    pages.extractor.classify = {"kind": "none", "item_ids": []}
    thread = _comment(pages, body="Thanks, very useful.")
    assert _thread_signals(thread["id"]) == []
    link = _link(thread["id"])
    assert link["kind"] == "none" and link["state"] == "replied"
    assert _replies(thread["id"]) == []
    assert pages.enqueued == []


def test_structure_comment_feeds_assignment(pages):
    pages.extractor.classify = {"kind": "structure", "item_ids": []}
    thread = _comment(pages, body="Refunds belong on this page too.")
    assert _link(thread["id"])["kind"] == "structure"
    assert _thread_signals(thread["id"]) == []
    extractor = sync_tests.FakeExtractor()
    sync_tests._sync(extractor)
    assert "Refunds belong on this page too." in extractor.prompts[-1]
    assert _link(thread["id"])["arranged_at"] is not None


def test_comment_on_older_revision_maps_through_its_record(pages):
    revenue = pages.ids["revenue"]
    first = _head(pages.everyone)
    sync_tests._approve("Revenue is booked weekly.", "revenue", ["md_company"], action="update", target_id=revenue)
    sync_tests._sync(pages.extractor)
    assert _head(pages.everyone) > first
    assert "booked monthly" not in sync_tests._artifact_html(pages.everyone)
    thread = _comment(pages, exact="booked monthly", version=first)
    assert f'Likely items: ["{revenue}"]' in pages.extractor.classify_prompts[-1]
    assert [s["capture_id"] for s in _thread_signals(thread["id"])] == [f"artcomment:{thread['id']}:{revenue}"]
    assert _link(thread["id"])["kind"] == "correction"


def test_comment_on_trashed_page_does_not_break_settle(pages):
    from src.brain_pages.settle import PAGE_GONE, settle
    from src.db_pg import get_engine

    thread = _comment(pages, exact="booked monthly", classify=False)
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :id"), {"id": pages.everyone})
    sync_tests._sync(pages.extractor)
    recreated = sync_tests._topic_by_slug("revenue")["artifact_id"]
    assert recreated != pages.everyone
    calls = len(pages.extractor.classify_prompts)
    result = settle()
    assert result["failed"] == 0 and result["closed_gone"] == 1
    assert len(pages.extractor.classify_prompts) == calls
    assert _thread_signals(thread["id"]) == [] and _link_items(thread["id"]) == []
    assert _link(thread["id"])["state"] == "replied"
    assert PAGE_GONE not in [r["body"] for r in _replies(thread["id"])]


def test_comment_on_a_page_no_longer_shown_gets_a_short_reply(pages):
    from src.brain_pages.settle import PAGE_GONE, settle
    from src.repositories import brain_pages_repo

    thread = _comment(pages, exact="booked monthly", classify=False)
    brain_pages_repo().set_topic_artifact(pages.revenue["id"], None)
    assert settle()["closed_gone"] == 1
    assert [r["body"] for r in _replies(thread["id"])] == [PAGE_GONE]
    assert _link(thread["id"])["state"] == "replied"


def test_daily_limit_replies_in_thread(pages, monkeypatch):
    from app.auth.system_users import BRAIN_USER_EMAIL
    from src.brain_pages.comments import LIMIT_REPLY
    from src.corporate_memory import item_reports
    from src.repositories import users_repo

    monkeypatch.setattr(item_reports, "REPORTS_PER_DAY", 0)
    thread = _comment(pages, exact="booked monthly")
    assert _thread_signals(thread["id"]) == []
    assert _link(thread["id"])["state"] == "replied"
    replies = _replies(thread["id"])
    brain = users_repo().get_by_email(BRAIN_USER_EMAIL)
    assert [(r["author_user_id"], r["body"]) for r in replies] == [(brain["id"], LIMIT_REPLY)]
    _classify()
    assert len(_replies(thread["id"])) == 1


def test_switch_off_records_nothing(pages, monkeypatch):
    from src.artifacts.errors import ArtifactError

    sync_tests._switches(monkeypatch, brain_pages=False)
    with pytest.raises(ArtifactError):
        _comment(pages, exact="booked monthly", classify=False)
    assert pages.enqueued == []


def test_brain_reply_records_nothing(pages):
    from app.auth.system_users import BRAIN_USER_EMAIL
    from src.repositories import users_repo

    brain = users_repo().get_by_email(BRAIN_USER_EMAIL)
    thread = _comment(pages, user=brain["id"], exact="booked monthly")
    assert _thread_signals(thread["id"]) == []
    assert _link(thread["id"]) is None


def test_failing_hook_keeps_the_comment(pages, monkeypatch):
    from src.brain_pages import comments
    from src.repositories import artifact_comments_repo

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(comments, "on_comment", broken)
    thread = _comment(pages, exact="booked monthly")
    assert artifact_comments_repo().get_thread(thread["id"]) is not None
    assert _link(thread["id"]) is None


def test_page_level_daily_limit_replies_in_thread(pages, monkeypatch):
    from app.auth.system_users import BRAIN_USER_EMAIL
    from src.corporate_memory import item_reports
    from src.repositories import users_repo

    first = _comment(pages, body="The page misses the VAT rule.")
    assert _link(first["id"])["kind"] == "new_knowledge"
    monkeypatch.setattr(item_reports, "REPORTS_PER_DAY", 1)
    thread = _comment(pages, body="And the reverse charge rule.")
    assert _thread_signals(thread["id"]) == []
    assert _link(thread["id"])["state"] == "replied"
    brain = users_repo().get_by_email(BRAIN_USER_EMAIL)
    assert [(r["author_user_id"], "tomorrow" in r["body"]) for r in _replies(thread["id"])] == [(brain["id"], True)]


def test_page_comments_leave_the_chat_capture_budget_alone(pages):
    from datetime import UTC, datetime, timedelta

    from src.corporate_memory.scope import MemoryReader
    from src.db_pg import get_engine
    from src.repositories import memory_signals_repo

    _comment(pages, body="The page misses the VAT rule.")
    since = datetime.now(UTC) - timedelta(hours=1)
    signals = memory_signals_repo()
    reader = MemoryReader.organisation()
    assert signals.count_direct_since(origin="explicit_capture", user_id="reader1", since=since, reader=reader) == 0
    with get_engine().begin() as conn:
        signals.hold_direct_cap(origin="explicit_capture", user_id="reader1", since=since, cap=1, conn=conn)


class _UpdateTheItem:
    def __init__(self, item_id, statement):
        self.item_id = item_id
        self.statement = statement

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        return {
            "action": "update",
            "target_id": self.item_id,
            "conflict_item_ids": [],
            "title": "returns window",
            "statement": self.statement,
            "statement_kind": "rule",
            "domain_ids": ["md_company"],
            "reason": "a person commented on the Brain page",
        }


@pytest.fixture
def owners(pg_engine_with_schema, monkeypatch, tmp_path):
    from src.corporate_memory import review
    from src.repositories import resource_grants_repo
    from tests.db_pg._memory_delivery_util import memory_world

    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.config = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 2}
    monkeypatch.setattr(review, "get_memory_config", lambda: w.config)
    monkeypatch.setattr("app.worker.kinds_corporate_memory.enqueue_direct_improvement", lambda: True)
    w.add_domain("md_company", "company", "Company")
    w.add_group("Finance", ["fin1"], ["md_company"])
    resource_grants_repo().create(w.groups["Finance"], "decision_domain", "md_company", assigned_by="admin1")
    return w


def test_a_domain_owners_page_comment_is_no_owner_update(owners):
    import time

    from src.brain_pages.comments import record_new_knowledge
    from src.corporate_memory import review
    from src.corporate_memory.conflict_owner import decision_owner
    from src.corporate_memory.improvement_agent import run_improvement
    from src.corporate_memory.policy import policy_decision
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo, memory_items_repo

    returns = "The returns window is fourteen days."
    reworded = "Customers may now return items within fourteen days, having moved from thirty."
    parking = "The parking garage closes at eleven."
    cases = (
        ("The returns window is thirty days.", "returns", returns, reworded),
        ("The parking garage closes at nine.", "parking", parking, parking),
    )
    proposals = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    review_config = {**owners.config, "approval_policy": "review"}
    outcome = []
    for n, (old, title, note, model_statement) in enumerate(cases):
        item_id = owners.approve(old, domains=["md_company"], title=title)
        assert record_new_knowledge(title, user_id="fin1", note=note, thread_id=f"pct_owner_{n}") is not None
        run_improvement(_UpdateTheItem(item_id, model_statement), deadline=time.monotonic() + 60, direct_only=True)
        [proposal] = proposals.open_for_item(item_id, reader=reader)
        proposal = proposals.get(proposal["id"], reader=reader)
        assert decision_owner(proposal) is None
        assert policy_decision(proposal, review_config, owner=decision_owner(proposal)) == "review"
        assert proposals.claim_for_evaluation(limit=1, proposal_ids=[proposal["id"]])
        assert proposals.finish_evaluation(proposal["id"], status="verified")
        applied = review.auto_apply_if_allowed(proposal["id"])
        item = memory_items_repo().get(item_id, reader=reader)
        outcome.append(
            (proposal["payload"]["statement"], applied and applied["proposal"]["decided_by"], item["statement"])
        )

    assert outcome == [
        (reworded, None, "The returns window is thirty days."),
        (parking, None, "The parking garage closes at nine."),
    ]


def test_statement_comment_by_someone_who_no_longer_receives_it_is_ignored(pages):
    pages.extractor.classify = {"kind": "correction", "item_ids": [pages.ids["revenue"]]}
    thread = _comment(pages, exact="booked monthly", classify=False)
    sync_tests._approve(sync_tests.REVENUE, "revenue", ["md_finance"], action="update", target_id=pages.ids["revenue"])
    _classify()
    assert _thread_signals(thread["id"]) == []
    assert _link(thread["id"])["state"] == "replied"
    assert [(r["item_id"], r["outcome"]) for r in _link_items(thread["id"])] == [(pages.ids["revenue"], "not_received")]
    assert _replies(thread["id"]) == []
    assert pages.enqueued == []


def _withdraw(thread: dict, user: str = "reader1") -> None:
    from src.artifacts.service import service

    service().set_comment_status(
        actor={"id": user, "email": f"{user}@example.com", "is_admin": False},
        artifact_id=thread["artifact_id"],
        thread_id=thread["id"],
        status="dismissed",
    )


def test_withdrawn_comment_is_not_classified(pages):
    from src.brain_pages.settle import settle

    thread = _comment(pages, exact="booked monthly", classify=False)
    _withdraw(thread)
    calls = len(pages.extractor.classify_prompts)
    assert settle()["withdrawn"] == 1
    assert len(pages.extractor.classify_prompts) == calls
    assert _thread_signals(thread["id"]) == []
    assert _link(thread["id"])["state"] == "replied"


def test_withdrawn_correction_drops_its_pending_signal(pages):
    from src.brain_pages.settle import settle

    thread = _comment(pages, exact="booked monthly")
    [signal] = _thread_signals(thread["id"])
    assert signal["withdrawn_at"] is None
    _withdraw(thread)
    assert settle()["withdrawn"] == 1
    assert _thread_signals(thread["id"])[0]["withdrawn_at"] is not None
    assert _link(thread["id"])["state"] == "replied"


def test_withdrawn_structure_request_is_not_used(pages):
    thread = _comment(pages, artifact_id=pages.home, body="Pricing should be its own area.")
    assert _link(thread["id"])["kind"] == "structure"
    _withdraw(thread)
    assert _structure_requests() == {}
