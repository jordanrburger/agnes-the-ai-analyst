from __future__ import annotations

import html

import pytest

from tests.db_pg import test_brain_pages_sync_pg as sync_tests
from tests.db_pg.test_brain_pages_comments_pg import _comment, pages  # noqa: F401

pytestmark = pytest.mark.pg

world = sync_tests.world

NEW = "Revenue is booked quarterly."


def _chat(session_id: str, owner: str) -> None:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    chat_session_repo().create_session(user_email=f"{owner}@example.com", surface=Surface.API, session_id=session_id)


def _sentence(w, artifact_id: str, item_id: str, revision: int | None = None) -> str:
    record = sync_tests._record(artifact_id, revision)
    return next(sid for sid, row in record["sentences"].items() if item_id in row["item_ids"])


def _card(w, user: str, artifact_id: str, sentence_id: str, revision: int | None = None):
    return w.client.get(
        f"/api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}",
        params={} if revision is None else {"revision": revision},
        headers=w.headers(user),
    )


def _suggestions(w, user: str, artifact_id: str):
    return w.client.get(f"/api/brain-pages/pages/{artifact_id}/suggestions", headers=w.headers(user))


def _proposal(target, *, domains=("md_company",), action="update", statement=NEW) -> str:
    from src.repositories import improvement_proposals_repo

    return improvement_proposals_repo().create(
        action=action,
        subject="revenue",
        target_id=target,
        payload={
            "title": "revenue",
            "statement": statement,
            "entities": [],
            "scope": "all",
            "domain_ids": list(domains),
            "conflict_item_ids": [],
        },
    )["id"]


def _curator(w, user: str, domain_id: str) -> None:
    from src.repositories import resource_grants_repo

    group = w.add_group(f"Curators {user}", [user], [])
    resource_grants_repo().create(group, "memory_domain_curation", domain_id, assigned_by="admin1")


def test_knowledge_search_memory_hit_has_page_url(pages, monkeypatch):  # noqa: F811
    from src.brain_pages.sync import page_url_for_item

    expected = page_url_for_item(pages.ids["revenue"], {"id": "fin1"})
    assert expected

    def hit(user: str) -> dict:
        response = pages.client.get(
            "/api/knowledge/search", params={"q": "revenue booked"}, headers=pages.headers(user)
        )
        assert response.status_code == 200, response.text
        return next(r for r in response.json()["results"] if r.get("id") == pages.ids["revenue"])

    assert hit("reader1")["page_url"] == expected
    sync_tests._switches(monkeypatch, brain_pages=False)
    assert "page_url" not in hit("reader1")


def test_card_reader_who_receives_gets_sources(pages):  # noqa: F811
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    response = _card(pages, "reader1", pages.everyone, sid)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["sources"] and all(s["who"] or s["when"] for s in body["sources"])
    assert body["review_url"] is None
    assert all(s["conversation_url"] is None for s in body["sources"])
    assert set(body["sources"][0]) == {"who", "when", "their_words", "conversation_url"}
    pairs = [(s["who"], s["when"]) for s in body["sources"]]
    assert len(pairs) == len(set(pairs))


def test_card_hides_words_from_plain_reader(pages):  # noqa: F811
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    sources = _card(pages, "reader1", pages.everyone, sid).json()["sources"]
    assert sources
    for source in sources:
        assert source["their_words"] is None
        assert {"who", "when"} <= set(source)
    people = [s["who"] for s in sources]
    assert len(people) == len(set(people))


def test_card_shows_words_to_curator_and_admin(pages):  # noqa: F811
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    for user in ("admin1",):
        sources = _card(pages, user, pages.everyone, sid).json()["sources"]
        assert sources and all(s["their_words"] for s in sources)
    _curator(pages, "cur1", "md_finance")
    sources = _card(pages, "cur1", pages.everyone, sid).json()["sources"]
    assert sources
    assert all(s["their_words"] is None for s in sources)
    _curator(pages, "cur2", "md_company")
    sources = _card(pages, "cur2", pages.everyone, sid).json()["sources"]
    assert sources and all(s["their_words"] for s in sources)


def test_card_shows_who_and_when_for_a_fact_added_without_words(pages):  # noqa: F811
    note = {
        "evidence_kind": "signal",
        "source": "memory_note",
        "thread_id": "note-refunds",
        "user_id": "fin1",
        "statement": "Refunds over 500 EUR need a second approver.",
        "evidence_quote": "",
    }
    item = sync_tests._approve(
        "Refunds over 500 EUR need a second approver.",
        "refunds note",
        ["md_company"],
        evidence=[note, {**note, "thread_id": "note-refunds-2"}],
    )
    sync_tests._sync(pages.extractor)
    page = str(sync_tests._topic_by_slug("refunds")["artifact_id"])
    sid = _sentence(pages, page, item)
    for user in ("admin1", "reader1"):
        response = _card(pages, user, page, sid)
        assert response.status_code == 200, response.text
        sources = response.json()["sources"]
        assert [(s["who"], s["their_words"]) for s in sources] == [("fin1", None)]
        assert sources[0]["when"]


def test_card_lists_one_source_per_person_and_words(pages, monkeypatch):  # noqa: F811
    from src.brain_pages import panel

    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    single = _card(pages, "reader1", pages.everyone, sid).json()["sources"]
    real_rows = panel.evidence_rows

    def doubled(user, item_id, revision):
        rows = real_rows(user, item_id, revision)
        return None if rows is None else [*rows, *[dict(r) for r in rows]]

    monkeypatch.setattr(panel, "evidence_rows", doubled)
    response = _card(pages, "reader1", pages.everyone, sid)
    assert response.status_code == 200, response.text
    assert response.json()["sources"] == single


def test_card_non_reader_404(pages):  # noqa: F811
    payroll = sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"]
    sid = _sentence(pages, payroll, pages.ids["payroll"])
    assert _card(pages, "fin1", payroll, sid).status_code == 200
    assert _card(pages, "sales1", payroll, sid).status_code == 404


def test_sentences_route_lists_page_order_and_checks_access(pages):  # noqa: F811
    payroll = sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"]
    record = sync_tests._record(payroll)
    head = pages.client.get(f"/api/brain-pages/pages/{payroll}/sentences", headers=pages.headers("fin1"))
    assert head.status_code == 200, head.text
    expected = [{"id": sid, "text": record["sentences"][sid]["text"]} for sid in record["order"]]
    assert head.json() == {"sentences": expected} and expected
    assert all(isinstance(record["sentences"][sid]["section"], int) for sid in record["order"])
    number = sync_tests._service().repo.get(payroll)["head_version"]
    pinned = pages.client.get(
        f"/api/brain-pages/pages/{payroll}/sentences", params={"revision": number}, headers=pages.headers("fin1")
    )
    assert pinned.json() == head.json()
    missing = pages.client.get(
        f"/api/brain-pages/pages/{payroll}/sentences", params={"revision": number + 9}, headers=pages.headers("fin1")
    )
    assert missing.status_code == 404
    refused = pages.client.get(f"/api/brain-pages/pages/{payroll}/sentences", headers=pages.headers("sales1"))
    assert refused.status_code == 404
    space = sync_tests._home_of("everyone")["artifact_id"]
    assert (
        pages.client.get(f"/api/brain-pages/pages/{space}/sentences", headers=pages.headers("fin1")).status_code == 404
    )
    from src.artifacts.selectors import anchorable_text_of_html
    from src.brain_pages.classify import quote_sentence_ids

    shown = anchorable_text_of_html(sync_tests._service().read_html_text(payroll, number))
    for sid in record["order"]:
        assert sid in quote_sentence_ids(record, shown, {"exact": record["sentences"][sid]["text"]})


def test_card_unknown_sentence_or_bad_id_404(pages):  # noqa: F811
    assert _card(pages, "fin1", pages.everyone, "bs_0000000000000000").status_code == 404
    assert _card(pages, "fin1", pages.everyone, "mem_x").status_code == 404
    assert _card(pages, "fin1", "art_missing", "bs_0000000000000000").status_code == 404
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    assert _card(pages, "fin1", pages.everyone, sid, revision=99).status_code == 404


def test_card_conversation_url_only_for_session_owner(pages):  # noqa: F811
    _chat("thread-revenue", "fin1")
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])

    def urls(user: str) -> list[str | None]:
        return [s["conversation_url"] for s in _card(pages, user, pages.everyone, sid).json()["sources"]]

    assert "/chat?session=thread-revenue" in urls("fin1")
    assert "/admin/sessions/fin1/chat-thread-revenue.jsonl" in urls("admin1")
    assert set(urls("reader1")) == {None}


def test_card_review_url_for_curator_and_admin(pages):  # noqa: F811
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    expected = f"/knowledge/memory?sel={pages.ids['revenue']}"
    assert _card(pages, "reader1", pages.everyone, sid).json()["review_url"] is None
    assert _card(pages, "admin1", pages.everyone, sid).json()["review_url"] == expected
    _curator(pages, "cur1", "md_finance")
    assert _card(pages, "cur1", pages.everyone, sid).json()["review_url"] is None
    _curator(pages, "cur2", "md_company")
    assert _card(pages, "cur2", pages.everyone, sid).json()["review_url"] == expected


def test_card_older_revision_uses_its_items(pages):  # noqa: F811
    first = sync_tests._service().repo.get(pages.everyone)["head_version"]
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    before = _card(pages, "reader1", pages.everyone, sid).json()["sources"]
    sync_tests._approve(
        "Revenue is booked weekly.", "revenue", ["md_company"], action="update", target_id=pages.ids["revenue"]
    )
    sync_tests._sync(pages.extractor)
    assert sync_tests._service().repo.get(pages.everyone)["head_version"] > first
    assert _card(pages, "reader1", pages.everyone, sid).status_code == 404
    assert _card(pages, "reader1", pages.everyone, sid, revision=first).json()["sources"] == before


def test_card_drops_items_the_caller_no_longer_receives(pages):  # noqa: F811
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    assert _card(pages, "reader1", pages.everyone, sid).json()["sources"]
    from app.services.library_sharing import set_shares

    from src.repositories import brain_pages_repo

    set_shares(resource_type="memory_domain", resource_id="md_company", group_ids=[], actor_id="admin1", is_admin=True)
    assert _card(pages, "reader1", pages.everyone, sid).status_code == 404
    brain_pages_repo().set_closed(pages.everyone, False)
    assert _card(pages, "reader1", pages.everyone, sid).json()["sources"] == []


def test_suggestions_curator_sees_own_domain(pages):  # noqa: F811
    from tests.db_pg.test_brain_pages_settle_pg import _consume

    _curator(pages, "cur1", "md_company")
    mine = _proposal(pages.ids["revenue"])
    _proposal(pages.ids["revenue"], domains=("md_finance",))
    _proposal(pages.ids["refunds"])
    thread = _comment(pages, body="This page misses the VAT rule.")
    created = _proposal(None, action="create", statement="VAT is added on invoices.")
    _consume(thread["id"], created)
    page_id = pages.everyone

    response = _suggestions(pages, "cur1", page_id)
    assert response.status_code == 200, response.text
    rows = response.json()["suggestions"]
    assert [r["proposal_id"] for r in rows] == [mine, created]
    assert rows[0] == {
        "proposal_id": mine,
        "item_id": pages.ids["revenue"],
        "action": "update",
        "proposed_statement": NEW,
        "current_statement": sync_tests.REVENUE,
        "check_state": "drafted",
        "evaluation": None,
        "needs_person": None,
    }
    assert rows[1]["item_id"] is None and rows[1]["current_statement"] is None
    assert [r["proposal_id"] for r in _suggestions(pages, "admin1", page_id).json()["suggestions"]] == [mine, created]
    assert _suggestions(pages, "cur1", "page_missing").status_code == 404


def test_suggestions_carry_the_latest_check(pages):  # noqa: F811
    from src.repositories import memory_checks_repo

    _curator(pages, "cur1", "md_company")
    mine = _proposal(pages.ids["revenue"])
    checks = memory_checks_repo()
    evaluation = checks.open_evaluation(
        proposal_id=mine, trigger="proposal", runs_per_arm=1, margin=0.2, leased_by="test", lease_seconds=60
    )
    checks.close_evaluation(
        evaluation["id"], status="unverified", reason="no_lift", baseline_rate=0.5, candidate_rate=0.5, cost_usd=0.1
    )

    rows = _suggestions(pages, "cur1", pages.everyone).json()["suggestions"]
    assert rows[0]["evaluation"]["status"] == "unverified"
    assert rows[0]["evaluation"]["reason"] == "no_lift"
    assert rows[0]["needs_person"] is None


def test_suggestions_for_a_space_are_empty_and_other_artifacts_404(pages):  # noqa: F811
    from src.artifacts.service import service

    assert _suggestions(pages, "admin1", pages.home).json() == {"suggestions": []}
    own = service().create(
        actor={"id": "reader1"},
        title="My notes",
        content={"markdown": "# My notes\n"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )["id"]
    assert _suggestions(pages, "reader1", own).status_code == 404


def test_suggestions_reader_sees_none(pages):  # noqa: F811
    _proposal(pages.ids["revenue"])
    response = _suggestions(pages, "reader1", pages.everyone)
    assert response.status_code == 200, response.text
    assert response.json() == {"suggestions": []}


def test_switch_off_404(pages, monkeypatch):  # noqa: F811
    sid = _sentence(pages, pages.everyone, pages.ids["revenue"])
    sync_tests._switches(monkeypatch, brain_pages=False)
    assert _card(pages, "fin1", pages.everyone, sid).status_code == 404
    assert _suggestions(pages, "admin1", pages.everyone).status_code == 404


def test_page_url_for_item_is_the_page_reader_url(pages):  # noqa: F811
    from src.artifacts.service import service
    from src.brain_pages.sync import page_urls_for_items
    from src.repositories import brain_pages_repo

    payroll = sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"]
    found = page_urls_for_items([pages.ids["revenue"], pages.ids["payroll"], pages.ids["bonus"]], {"id": "fin1"})
    assert found == {
        pages.ids["revenue"]: service().reader_urls(service().repo.get(pages.everyone))["url"],
        pages.ids["payroll"]: service().reader_urls(service().repo.get(payroll))["url"],
    }
    assert "page_id" not in brain_pages_repo().item_pages([pages.ids["revenue"]])[pages.ids["revenue"]][0]


def test_suggestions_leave_audience_changes_to_review(pages):  # noqa: F811

    payroll_page = sync_tests._topic_by_slug("payroll", everyone=False)["artifact_id"]
    kept = _proposal(pages.ids["payroll"], domains=("md_finance",))
    _proposal(pages.ids["payroll"], domains=("md_company",))
    retire = _proposal(pages.ids["payroll"], domains=("md_company",), action="retire")
    rows = _suggestions(pages, "admin1", payroll_page).json()["suggestions"]
    assert [r["proposal_id"] for r in rows] == [kept, retire]


def test_page_url_omitted_for_a_stale_assignment(pages):  # noqa: F811
    from src.brain_pages.sync import page_url_for_item, page_urls_for_items
    from src.repositories import brain_pages_repo

    brain_pages_repo().assign(pages.ids["payroll"], pages.revenue["id"], "payroll")
    brain_pages_repo().unassign(pages.ids["payroll"], "domain:md_finance")
    assert page_url_for_item(pages.ids["payroll"], {"id": "fin1"}) is None
    subject = {"id": "fin1"}
    assert set(page_urls_for_items([pages.ids["revenue"], pages.ids["payroll"]], subject)) == {pages.ids["revenue"]}


def test_viewer_marks_only_brain_artifacts(pages, monkeypatch):  # noqa: F811
    from src.artifacts.service import service

    own = service().create(
        actor={"id": "reader1"},
        title="My notes",
        content={"markdown": "# My notes\n\nRevenue is booked monthly.\n"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )["id"]

    def is_brain(artifact_id: str) -> bool:
        response = pages.client.get(
            f"/api/artifacts/{artifact_id}", params={"include": "viewer"}, headers=pages.headers("reader1")
        )
        assert response.status_code == 200, response.text
        return response.json()["viewer"]["is_brain"]

    assert is_brain(pages.everyone) is True
    assert is_brain(own) is False
    sync_tests._switches(monkeypatch, brain_pages=False)
    hidden = pages.client.get(
        f"/api/artifacts/{pages.everyone}", params={"include": "viewer"}, headers=pages.headers("reader1")
    )
    assert hidden.status_code == 404
    assert is_brain(own) is False


def test_brain_page_frame_shows_sentences_and_loads_helper(pages, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient

    from src.repositories import artifacts_repo

    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    artifact = artifacts_repo().get(pages.everyone)
    number = artifact["head_version"]
    minted = pages.client.post(
        f"/api/artifacts/{pages.everyone}/embed-codes",
        json={"versions": [number], "purpose": "view"},
        headers=pages.headers("reader1"),
    )
    assert minted.status_code == 200, minted.text
    code = minted.json()["codes"][str(number)]
    reader = TestClient(pages.client.app, base_url="https://hub.agnes.example.com")
    response = reader.get(
        f"/p/{artifact['share_id']}/v/{number}/embed",
        params={"c": code, "view": "1"},
        headers={"Accept": "text/html,application/xhtml+xml"},
    )
    assert response.status_code == 200, response.text
    record = sync_tests._record(pages.everyone)
    assert "data-bp" not in response.text
    assert all(row["text"] in html.unescape(response.text) for row in record["sentences"].values())
    assert (
        '<script src="/_static/review-helper.js" data-origin="https://agnes.example.com" data-mode="viewer">'
        in response.text
    )
