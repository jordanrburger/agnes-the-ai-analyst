from __future__ import annotations

import json
import uuid

import pytest
import sqlalchemy as sa

from src.brain_pages.audience import key_tag
from src.repositories import brain_pages_repo
from tests.db_pg import test_brain_pages_sync_pg as sync_tests
from tests.db_pg.test_brain_pages_comments_pg import _comment, _head, _link, _structure_requests, pages  # noqa: F401

pytestmark = pytest.mark.pg

world = sync_tests.world

NEW = "Revenue is booked quarterly."


def _proposal(w, statement=NEW, action="update", target=None, domains=("md_company",)) -> str:
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().create(
        action=action,
        subject="revenue",
        target_id=target or w.ids["revenue"],
        payload={
            "title": "revenue",
            "statement": statement,
            "entities": [],
            "scope": "all",
            "domain_ids": list(domains),
            "conflict_item_ids": [],
        },
    )["id"]


def _decide(proposal_id: str, decision: str, note: str | None = None) -> None:
    from src.corporate_memory.review import decide

    decide(proposal_id, decision=decision, actor_id="admin1", note=note)


def _consume(thread_id: str, proposal_id: str | None, item_id: str | None = None) -> None:
    from src.db_pg import get_engine

    pattern = f"artcomment:{thread_id}:{item_id}" if item_id else f"artcomment:{thread_id}%"
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE memory_signals SET consumed_at = now(), consumed_by_proposal_id = :p WHERE capture_id LIKE :c"
            ),
            {"p": proposal_id, "c": pattern},
        )


def _sync_job_done() -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO jobs (id, kind, payload_json, status, created_at, started_at, finished_at) "
                "VALUES (:id, 'brain-pages-sync', :payload, 'done', now(), now(), now())"
            ),
            {"id": uuid.uuid4().hex, "payload": json.dumps({"result": {"published": 1}})},
        )


def _thread(thread_id: str) -> dict:
    from src.repositories import artifact_comments_repo

    return artifact_comments_repo().get_thread(thread_id)


def _brain_replies(thread_id: str) -> list[str]:
    from app.auth.system_users import BRAIN_USER_EMAIL
    from src.repositories import users_repo

    brain = users_repo().get_by_email(BRAIN_USER_EMAIL)["id"]
    return [r["body"] for r in _thread(thread_id)["replies"] if r["author_user_id"] == brain]


def _settle() -> dict:
    from src.brain_pages.settle import settle

    return settle()


def _queued_syncs() -> int:
    from src.repositories import jobs_repo

    return len(jobs_repo().list(status="queued", kind="brain-pages-sync"))


def test_applied_replies_and_addresses(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    pid = _proposal(pages)
    _decide(pid, "approve")
    _consume(thread["id"], pid)

    first = _settle()
    assert first["still_open"] == 1 and first["replied_applied"] == 0
    assert _link(thread["id"])["state"] == "open"
    assert _queued_syncs() == 1

    sync_tests._sync(sync_tests.FakeExtractor())
    second = _settle()
    assert second["replied_applied"] == 1
    stored = _thread(thread["id"])
    assert stored["status"] == "addressed"
    assert stored["addressed_in_version"] == _head(pages.everyone)
    assert _brain_replies(thread["id"]) == [f"Thanks, this is now on the page: {NEW}"]
    assert _link(thread["id"])["state"] == "replied"


def test_rejected_replies_and_dismisses(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    pid = _proposal(pages)
    _decide(pid, "reject", note="Finance confirmed it is monthly.")
    _consume(thread["id"], pid)

    assert _settle()["replied_rejected"] == 1
    stored = _thread(thread["id"])
    assert stored["status"] == "dismissed"
    assert "Finance confirmed" not in stored["status_note"]
    assert _brain_replies(thread["id"]) == ["Thanks. A reviewer declined this change."]
    assert _link(thread["id"])["state"] == "replied"


def test_no_change_dismisses(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    _consume(thread["id"], None)

    assert _settle()["replied_no_change"] == 1
    assert _thread(thread["id"])["status"] == "dismissed"
    assert _brain_replies(thread["id"])[0].startswith("No change:")
    assert _link(thread["id"])["state"] == "replied"


def test_unconsumed_signal_left(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    assert _settle()["still_open"] == 1
    assert _link(thread["id"])["state"] == "open"
    assert _brain_replies(thread["id"]) == []


def test_open_proposal_left(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    pid = _proposal(pages)
    _consume(thread["id"], pid)

    assert _settle()["still_open"] == 1
    assert _link(thread["id"])["state"] == "open"
    assert _thread(thread["id"])["status"] == "open"
    assert _brain_replies(thread["id"]) == []


def test_merged_follows_target(pages):  # noqa: F811
    from src.db_pg import get_engine
    from src.repositories import improvement_proposals_repo

    thread = _comment(pages, exact="booked monthly")
    merged = _proposal(pages, "Revenue is booked weekly.")
    target = _proposal(pages)
    with get_engine().begin() as conn:
        improvement_proposals_repo().mark_merged(merged, into=target, decided_by=None, conn=conn)
    _consume(thread["id"], merged)
    assert _settle()["still_open"] == 1

    _decide(target, "reject", note="Not now.")
    assert _settle()["replied_rejected"] == 1
    assert _thread(thread["id"])["status"] == "dismissed"


def test_replies_once(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    _consume(thread["id"], None)
    _settle()
    again = _settle()
    assert again["replied_no_change"] == 0 and again["still_open"] == 0
    assert len(_brain_replies(thread["id"])) == 1


def test_crash_after_status_does_not_reply_twice(pages, monkeypatch):  # noqa: F811
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import ArtifactsService

    thread = _comment(pages, exact="booked monthly")
    _consume(thread["id"], None)
    real = ArtifactsService.reply
    monkeypatch.setattr(
        ArtifactsService, "reply", lambda *a, **k: (_ for _ in ()).throw(ArtifactError("down", 500, "down"))
    )
    assert _settle()["failed"] == 1
    assert _link(thread["id"])["state"] == "open"
    monkeypatch.setattr(ArtifactsService, "reply", real)
    assert _settle()["replied_no_change"] == 1
    assert len(_brain_replies(thread["id"])) == 1


def test_structure_request_answered_after_an_assignment_saw_it(pages):  # noqa: F811
    thread = _comment(pages, artifact_id=pages.home, body="Pricing should be its own area.")
    assert _settle()["still_open"] == 1
    _sync_job_done()
    assert _settle()["still_open"] == 1
    assert _link(thread["id"])["state"] == "open"

    extractor = sync_tests.FakeExtractor()
    sync_tests._sync(extractor)
    assert extractor.assign_calls == 1
    assert "Pricing should be its own area." in extractor.prompts[-1]
    assert _link(thread["id"])["arranged_at"] is not None
    assert _settle()["replied_structure"] == 1
    assert _thread(thread["id"])["status"] == "dismissed"
    assert _brain_replies(thread["id"]) == ["Thanks, Agnes will use this when it next arranges the pages."]
    assert _link(thread["id"])["state"] == "replied"


def test_switch_off_settles_nothing(pages, monkeypatch):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    _consume(thread["id"], None)
    sync_tests._switches(monkeypatch, brain_pages=False)
    assert _settle() == {"skipped": "disabled"}
    assert _link(thread["id"])["state"] == "open"


def _age_link(thread_id: str, hours: int) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE brain_comment_links SET created_at = now() - make_interval(hours => :h) WHERE thread_id = :t"
            ),
            {"h": hours, "t": thread_id},
        )
        conn.execute(
            sa.text(
                "UPDATE memory_signals SET created_at = now() - make_interval(hours => :h) WHERE capture_id LIKE :c"
            ),
            {"h": hours, "c": f"artcomment:{thread_id}%"},
        )


def test_escaped_statement_is_found_on_the_page(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    statement = "Revenue <b>is</b> booked [quarterly](http://x.example) now."
    pid = _proposal(pages, statement)
    _decide(pid, "approve")
    _consume(thread["id"], pid)

    sync_tests._sync(sync_tests.FakeExtractor())
    assert _settle()["replied_applied"] == 1
    assert _thread(thread["id"])["status"] == "addressed"
    assert _link(thread["id"])["state"] == "replied"


def _keep_revenue_page_after_one_leaves(w) -> None:
    sync_tests._approve("Revenue is recognised on delivery.", "revenue 4", ["md_company"])
    sync_tests._sync(w.extractor)


def test_retired_statement_is_answered_once_gone_from_the_page(pages):  # noqa: F811
    _keep_revenue_page_after_one_leaves(pages)
    thread = _comment(pages, exact="booked monthly")
    pid = _proposal(pages, action="retire")
    _decide(pid, "approve")
    _consume(thread["id"], pid)

    assert _settle()["still_open"] == 1
    assert _link(thread["id"])["state"] == "open"
    assert _queued_syncs() == 1

    sync_tests._sync(sync_tests.FakeExtractor())
    assert _settle()["replied_applied"] == 1
    stored = _thread(thread["id"])
    assert stored["status"] == "addressed"
    assert stored["addressed_in_version"] == _head(pages.everyone)
    assert _brain_replies(thread["id"]) == ["Thanks, this is no longer on the page."]


def test_item_on_no_page_is_dismissed_after_a_sync(pages):  # noqa: F811
    from src.repositories import brain_pages_repo

    thread = _comment(pages, exact="booked monthly")
    pid = _proposal(pages)
    _decide(pid, "approve")
    _consume(thread["id"], pid)
    brain_pages_repo().unassign(pages.ids["revenue"], "everyone")

    assert _settle()["still_open"] == 1
    assert _link(thread["id"])["state"] == "open"

    _sync_job_done()
    assert _settle()["replied_applied"] == 1
    assert _thread(thread["id"])["status"] == "dismissed"
    assert "not on a page" in _brain_replies(thread["id"])[0]


def test_applied_with_missing_item_waits_then_gives_up(pages):  # noqa: F811
    from src.db_pg import get_engine

    thread = _comment(pages, exact="booked monthly")
    pid = _proposal(pages, target="missing-item")
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE improvement_proposals SET status = 'applied' WHERE id = :p"), {"p": pid})
    _consume(thread["id"], pid)

    assert _settle()["still_open"] == 1
    assert _link(thread["id"])["state"] == "open"

    _age_link(thread["id"], 25)
    assert _settle()["expired"] == 1
    assert _thread(thread["id"])["status"] == "dismissed"
    assert len(_brain_replies(thread["id"])) == 1
    assert _link(thread["id"])["state"] == "replied"


def test_waiting_links_are_all_visited_across_runs(pages):  # noqa: F811
    from src.brain_pages.settle import settle

    threads = [_comment(pages, body=f"The page misses rule {n}.")["id"] for n in range(3)]
    seen: set[str] = set()
    for _ in range(2):
        before = {t: _checked(t) for t in threads}
        assert settle(limit=2)["still_open"] == 2
        seen |= {t for t in threads if _checked(t) != before[t]}
    assert seen == set(threads)


def _checked(thread_id: str):
    return _link(thread_id)["last_checked_at"]


def test_one_poison_link_does_not_block_the_rest(pages, monkeypatch):  # noqa: F811
    from src.brain_pages import settle as settle_module

    poison = _comment(pages, exact="booked monthly")
    fine = _comment(pages, body="The page misses the VAT rule.")
    _consume(poison["id"], "p-1")
    _consume(fine["id"], None)
    monkeypatch.setattr(settle_module, "_proposal", lambda proposal_id: (_ for _ in ()).throw(RuntimeError("boom")))

    result = _settle()
    assert result["failed"] == 1 and result["replied_no_change"] == 1
    assert _link(poison["id"])["state"] == "open"
    assert _link(fine["id"])["state"] == "replied"


def test_wait_is_measured_from_the_decision_not_the_comment(pages):  # noqa: F811
    thread = _comment(pages, exact="booked monthly")
    _age_link(thread["id"], 72)
    pid = _proposal(pages)
    _decide(pid, "approve")
    _consume(thread["id"], pid)

    first = _settle()
    assert first["still_open"] == 1 and first["expired"] == 0
    assert _queued_syncs() == 1
    assert _thread(thread["id"])["status"] == "open"

    sync_tests._sync(sync_tests.FakeExtractor())
    assert _settle()["replied_applied"] == 1
    assert _thread(thread["id"])["status"] == "addressed"
    assert _brain_replies(thread["id"]) == [f"Thanks, this is now on the page: {NEW}"]


def test_applied_change_now_on_another_audience_page_is_not_quoted(pages):  # noqa: F811
    from src.brain_pages.naming import GENERAL_PAGE_SLUG

    narrowed = "Revenue is booked monthly, Finance only."
    _keep_revenue_page_after_one_leaves(pages)
    thread = _comment(pages, exact="booked monthly")
    pid = _proposal(pages, narrowed, domains=["md_finance"])
    _decide(pid, "approve")
    _consume(thread["id"], pid)

    sync_tests._sync(sync_tests.FakeExtractor())
    finance = sync_tests._topic_by_slug(GENERAL_PAGE_SLUG, everyone=False)["artifact_id"]
    assert narrowed in sync_tests._artifact_html(finance)
    assert sync_tests._status(pages.everyone) == "trashed"
    assert _settle()["replied_applied"] == 1
    assert narrowed not in str(_thread(thread["id"]))
    assert _brain_replies(thread["id"]) == []
    assert _link(thread["id"])["state"] == "replied"


def test_comment_on_a_trashed_artifact_is_closed_not_retried(pages):  # noqa: F811
    from src.db_pg import get_engine

    thread = _comment(pages, exact="booked monthly")
    _consume(thread["id"], None)
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :id"), {"id": pages.everyone})

    result = _settle()
    assert result["failed"] == 0
    assert _link(thread["id"])["state"] == "replied"


def test_unconsumed_signal_is_answered_after_a_day(pages):  # noqa: F811
    from src.brain_pages.settle import GAVE_UP, NOT_TAKEN

    thread = _comment(pages, exact="booked monthly")
    assert _settle()["still_open"] == 1
    _age_link(thread["id"], 25)
    assert _settle()["expired"] == 1
    assert _brain_replies(thread["id"]) == [GAVE_UP] and GAVE_UP != NOT_TAKEN
    assert "reviewer" not in GAVE_UP
    assert _thread(thread["id"])["status"] == "dismissed"
    assert _link(thread["id"])["state"] == "replied"


def test_structure_requests_are_found_behind_many_open_comments(pages):  # noqa: F811
    for n in range(3):
        _comment(pages, body=f"The page misses rule {n}.")
    thread = _comment(pages, artifact_id=pages.home, body="Pricing should be its own area.")
    finance = sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"]
    split = _comment(pages, user="fin1", artifact_id=finance, body="Split payroll by country.")
    brain_pages_repo().set_link_kind(split["id"], "structure")
    tag = key_tag("domain:md_finance")
    requests = _structure_requests()
    assert requests == {
        "everyone": [(thread["id"], "Pricing should be its own area.")],
        tag: [(split["id"], "Split payroll by country.")],
    }


def test_structure_request_that_was_applied_says_what_was_done(pages):  # noqa: F811
    thread = _comment(pages, artifact_id=pages.home, body="Call the refunds topic returns.")
    extractor = sync_tests.FakeExtractor()
    extractor.restructures = [
        {"kind": "rename", "from": ["finance/refunds"], "to": ["finance/returns"], "reason": "asked"}
    ]
    sync_tests._sync(extractor)
    assert _settle()["replied_structure"] == 1
    assert _brain_replies(thread["id"]) == ["Done: Agnes renamed Refunds to Returns."]
    assert _thread(thread["id"])["status"] == "addressed"
    assert sync_tests.REFUNDS not in _brain_replies(thread["id"])[0]


def test_two_item_correction_replies_once(pages):  # noqa: F811
    revenue, eur = pages.ids["revenue"], pages.ids["revenue2"]
    pages.extractor.classify = {"kind": "correction", "item_ids": [revenue, eur]}
    thread = _comment(pages, body="It is booked quarterly and reported in USD.")
    changed = _proposal(pages)
    declined = _proposal(pages, "Revenue is reported in USD.", target=eur)
    _consume(thread["id"], changed, revenue)
    _consume(thread["id"], declined, eur)
    _decide(declined, "reject", note="Still EUR.")

    assert _settle()["still_open"] == 1
    assert _brain_replies(thread["id"]) == []
    assert _thread(thread["id"])["status"] == "open"

    _decide(changed, "approve")
    assert _settle()["still_open"] == 1
    assert _queued_syncs() == 1
    sync_tests._sync(sync_tests.FakeExtractor())
    assert _settle()["replied_applied"] == 1
    assert _brain_replies(thread["id"]) == [
        f"Changed:\n- {NEW}\n\nNot changed:\n- revenue 2: a reviewer declined this change."
    ]
    stored = _thread(thread["id"])
    assert stored["status"] == "addressed" and stored["addressed_in_version"] == _head(pages.everyone)
    assert {r["item_id"]: r["outcome"] for r in brain_pages_repo().link_items(thread["id"])} == {
        revenue: "applied",
        eur: "rejected",
    }
    _settle()
    assert len(_brain_replies(thread["id"])) == 1


def test_two_item_correction_never_names_an_item_its_author_cannot_see(pages):  # noqa: F811
    revenue, eur = pages.ids["revenue"], pages.ids["revenue2"]
    pages.extractor.classify = {"kind": "correction", "item_ids": [revenue, eur]}
    thread = _comment(pages, body="It is booked quarterly and reported in USD.")
    _consume(thread["id"], None)
    sync_tests._approve("Revenue is reported in EUR.", "secret eur", ["md_finance"], action="update", target_id=eur)

    assert _settle()["replied_no_change"] == 1
    assert _brain_replies(thread["id"]) == ["Not changed:\n- revenue: Agnes found nothing to change."]


def test_unarranged_structure_request_gives_up_without_naming_a_reviewer(pages):  # noqa: F811
    from src.brain_pages.settle import GAVE_UP

    thread = _comment(pages, artifact_id=pages.home, body="Pricing should be its own area.")
    assert _link(thread["id"])["kind"] == "structure"
    _age_link(thread["id"], 25)
    assert _settle()["expired"] == 1
    assert _brain_replies(thread["id"]) == [GAVE_UP]


def test_multi_item_reply_names_no_item_outside_the_page_reach(pages):  # noqa: F811
    revenue, eur = pages.ids["revenue"], pages.ids["revenue2"]
    pages.extractor.classify = {"kind": "correction", "item_ids": [revenue, eur]}
    thread = _comment(pages, user="fin1", body="It is booked quarterly and reported in USD.")
    _consume(thread["id"], None)
    sync_tests._approve("Revenue is reported in EUR.", "finance eur", ["md_finance"], action="update", target_id=eur)

    assert _settle()["replied_no_change"] == 1
    reply = _brain_replies(thread["id"])
    assert len(reply) == 1
    lines = reply[0].split("\n")
    assert lines[0] == "Not changed:" and sorted(lines[1:]) == [
        "- Something not on this page: Agnes found nothing to change.",
        "- revenue: Agnes found nothing to change.",
    ]
    assert "finance eur" not in reply[0] and "revenue 2" not in reply[0]


def test_applied_comment_on_a_space_gets_the_generic_reply(pages):  # noqa: F811
    from src.brain_pages.settle import APPLIED_GENERIC

    pages.extractor.classify = {"kind": "new_knowledge", "item_ids": []}
    thread = _comment(pages, artifact_id=pages.home, body="Revenue is booked quarterly now.")
    assert _link(thread["id"])["kind"] == "new_knowledge"
    pid = _proposal(pages)
    _decide(pid, "approve")
    _consume(thread["id"], pid)

    assert _settle()["replied_applied"] == 1
    assert _brain_replies(thread["id"]) == [APPLIED_GENERIC]
    assert "not on this page" not in APPLIED_GENERIC


def test_out_of_page_line_is_listed_once(pages):  # noqa: F811
    from src.brain_pages.settle import ELSEWHERE_OUTCOME, OUT_OF_PAGE_LINE, UNPLACED, Outcome, Settle

    link = {"thread_id": "t", "artifact_id": pages.everyone}
    outcomes = [("i1", Outcome(ELSEWHERE_OUTCOME)), ("i2", Outcome(UNPLACED)), ("i3", Outcome(ELSEWHERE_OUTCOME))]
    assert Settle()._reply_text(link, "reader1", outcomes) == f"Not changed:\n{OUT_OF_PAGE_LINE}"


def test_failing_classification_rotates_and_gives_up(pages, monkeypatch):  # noqa: F811
    from src.brain_pages import settle as settle_module
    from src.brain_pages.settle import GAVE_UP, classify_pending

    real = settle_module.classify_comment

    def flaky(note, *args, **kwargs):
        if "poison" in note:
            raise RuntimeError("model down")
        return real(note, *args, **kwargs)

    monkeypatch.setattr(settle_module, "classify_comment", flaky)
    poison = _comment(pages, body="This poison comment breaks the classifier.", classify=False)
    fine = _comment(pages, body="The page misses the VAT rule.", classify=False)

    assert classify_pending(limit=1)["failed"] == 1
    assert _link(poison["id"])["last_checked_at"] is not None
    assert _link(fine["id"])["kind"] == "pending"
    assert classify_pending(limit=1)["classified_new_knowledge"] == 1
    assert _link(fine["id"])["kind"] == "new_knowledge"

    _age_link(poison["id"], 25)
    assert classify_pending(limit=1)["failed"] == 1
    link = _link(poison["id"])
    assert (link["kind"], link["state"]) == ("none", "replied")
    assert _brain_replies(poison["id"]) == [GAVE_UP]
