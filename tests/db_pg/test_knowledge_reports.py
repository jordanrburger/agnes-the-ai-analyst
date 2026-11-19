from __future__ import annotations

import pytest

from tests.db_pg._memory_delivery_util import MemoryWorld
from tests.db_pg.test_company_decisions_api import decision_world
from tests.metric_governance_helpers import enable_metric_governance

pytestmark = pytest.mark.pg_only

ROUTE = "/api/knowledge/reports/route"
SEND = "/api/knowledge/reports"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(monkeypatch, seeded_app_both):
    from src.corporate_memory import delivery, review

    client, tokens, finance = decision_world(monkeypatch, seeded_app_both)
    config = {"enabled": True, "approval_policy": "review", "min_distinct_users": 2}
    monkeypatch.setattr(delivery, "get_memory_config", lambda: config)
    monkeypatch.setattr(review, "get_memory_config", lambda: config)
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    world = MemoryWorld(client=client, admin_headers=_h(tokens["admin"]))
    return client, tokens, finance, world


@pytest.fixture(autouse=True)
def _roomy_allowance(monkeypatch):
    from app.api import knowledge_reports

    monkeypatch.setattr(knowledge_reports, "REPORTS_PER_HOUR", 1000)
    monkeypatch.setattr("app.instance_config.get_company_decisions_request_file_per_minute", lambda: 1000)


def _inbox(user_id: str) -> list[dict]:
    from src.repositories import notifications_inbox_repo

    return notifications_inbox_repo().list_for_user(user_id, limit=100)


def _reports(user_id: str) -> list[dict]:
    return [row for row in _inbox(user_id) if row["kind"] == "knowledge_report"]


def _decision(client, tokens, finance) -> dict:
    return client.post(
        "/api/decisions",
        json={"title": "Travel policy", "statement": "Economy class under six hours.", "domain_id": finance},
        headers=_h(tokens["owner"]),
    ).json()


def _term(term_id="finance/arr", name="ARR"):
    from src.repositories import glossary_repo

    glossary_repo().create(id=term_id, term=name, definition="Annual recurring revenue.")
    return term_id


def _metric(metric_id="growth/signups"):
    from src.repositories import metric_repo

    metric_repo().create(
        id=metric_id, name="signups", display_name="Signups", category="growth", sql="SELECT 1", source="manual"
    )
    return metric_id


def _send(client, token, target_type, target_id, intent, note="This looks off.", **extra):
    return client.post(
        SEND,
        json={"target_type": target_type, "target_id": target_id, "intent": intent, "note": note, **extra},
        headers=_h(token),
    )


def test_everything_is_a_404_while_the_knowledge_switch_is_off(env, monkeypatch):
    client, tokens, finance, _ = env
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: False)
    decision = _decision(client, tokens, finance)
    assert _send(client, tokens["reader"], "decision", decision["id"], "wrong").status_code == 404
    got = client.get(
        ROUTE, params={"target_type": "decision", "target_id": decision["id"]}, headers=_h(tokens["reader"])
    )
    assert got.status_code == 404


def test_a_wrong_decision_reaches_the_person_who_decided_it_once(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    preview = client.get(
        ROUTE, params={"target_type": "decision", "target_id": decision["id"]}, headers=_h(tokens["reader"])
    ).json()
    assert preview["no_owner"] is False and preview["needs_area"] is False
    assert [(r["name"], r["role"]) for r in preview["recipients"]] == [("Owner", "who decided it")]
    assert "owner@example.com" not in str(preview)
    sent = _send(client, tokens["reader"], "decision", decision["id"], "wrong", "Six hours is too short.")
    assert sent.status_code == 201, sent.text
    body = sent.json()
    assert body["sent_to"] == ["Owner"] and body["stored_as"]["type"] == "issue_report"
    from src.repositories import issue_reports_repo

    stored = issue_reports_repo().get(body["stored_as"]["id"])
    assert stored["kind"] == "wrong_answer" and stored["body"] == "Six hours is too short."
    notes = _reports("owner1")
    assert len(notes) == 1
    assert notes[0]["target_type"] == "decision" and notes[0]["target_id"] == decision["id"]
    assert notes[0]["url"] == f"/decisions/{decision['id']}"
    assert _reports("reader1") == []


def test_undecided_files_a_decision_request_and_does_not_notify_twice(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    sent = _send(client, tokens["reader"], "decision", decision["id"], "undecided", "Does this cover rail?")
    assert sent.status_code == 201, sent.text
    body = sent.json()
    assert body["stored_as"]["type"] == "decision_request"
    assert set(body["sent_to"]) == {"Owner", "Head of Finance"}
    request = client.get(f"/api/decision-requests/{body['stored_as']['id']}", headers=_h(tokens["reader"])).json()
    assert request["domain_id"] == finance and request["status"] == "open"
    for owner in ("owner1", "head1"):
        kinds = [row["kind"] for row in _inbox(owner)]
        assert kinds.count("decision_request_routed") == 1
        assert "knowledge_report" not in kinds


def test_undecided_on_an_item_without_an_area_needs_one(env):
    client, tokens, finance, _ = env
    term = _term()
    preview = client.get(
        ROUTE,
        params={"target_type": "glossary_term", "target_id": term, "intent": "undecided"},
        headers=_h(tokens["reader"]),
    ).json()
    assert preview["needs_area"] is True and preview["recipients"] == []
    refused = _send(client, tokens["reader"], "glossary_term", term, "undecided")
    assert refused.status_code == 422 and refused.json()["detail"]["needs_area"] is True
    chosen = client.get(
        ROUTE,
        params={"target_type": "glossary_term", "target_id": term, "intent": "undecided", "area_id": finance},
        headers=_h(tokens["reader"]),
    ).json()
    assert {r["name"] for r in chosen["recipients"]} == {"Owner", "Head of Finance"}
    sent = _send(client, tokens["reader"], "glossary_term", term, "undecided", area_id=finance)
    assert sent.status_code == 201 and sent.json()["stored_as"]["type"] == "decision_request"


def test_a_glossary_term_nobody_owns_goes_to_admins(env):
    client, tokens, _finance, _ = env
    term = _term()
    preview = client.get(
        ROUTE, params={"target_type": "glossary_term", "target_id": term}, headers=_h(tokens["reader"])
    ).json()
    assert preview["no_owner"] is True
    assert [r["name"] for r in preview["recipients"]] == ["Admin"]
    sent = _send(client, tokens["reader"], "glossary_term", term, "wrong")
    assert sent.status_code == 201 and sent.json()["stored_as"]["type"] == "issue_report"
    assert _reports("admin1") == []


def test_a_wrong_metric_lands_as_semantic_feedback_for_its_owner(env, monkeypatch):
    client, tokens, _finance, _ = env
    metric = _metric()
    monkeypatch.setattr("src.semantic.metric_owner_routes.live_owners", lambda: {metric: "owner1"})
    sent = _send(client, tokens["reader"], "metric", metric, "wrong", "Counts test accounts.")
    assert sent.status_code == 201, sent.text
    assert sent.json()["sent_to"] == ["Owner"] and sent.json()["stored_as"]["type"] == "semantic_feedback"
    from src.repositories import semantic_feedback_repo

    row = semantic_feedback_repo().get(sent.json()["stored_as"]["id"])
    assert row["metric_id"] == metric and row["comment"] == "Counts test accounts."
    assert _reports("owner1") == []


def test_define_files_an_issue_request_without_governance_and_a_certification_request_with_it(env, monkeypatch):
    client, tokens, _finance, _ = env
    metric = _metric()
    plain = _send(client, tokens["reader"], "metric", metric, "define", "Please define it.")
    assert plain.status_code == 201 and plain.json()["stored_as"]["type"] == "issue_report"
    enable_metric_governance(monkeypatch)
    governed = _send(client, tokens["reader"], "metric", metric, "define", "Please approve it.")
    assert governed.status_code == 201, governed.text
    assert governed.json()["stored_as"]["type"] == "certification_request"
    from src.repositories import certification_requests_repo

    assert certification_requests_repo().get(governed.json()["stored_as"]["id"])["metric_id"] == metric
    term = _send(client, tokens["reader"], "glossary_term", _term(), "define", "Explain ARR for new joiners.")
    assert term.status_code == 201 and term.json()["stored_as"]["type"] == "certification_request"


def test_a_memory_report_goes_through_the_item_report_path_to_the_area_curators(env):
    client, tokens, finance, world = env
    item = world.approve("Payroll closes on the 25th.", domains=[finance], title="Payroll")
    preview = client.get(
        ROUTE, params={"target_type": "memory_item", "target_id": item}, headers=_h(tokens["reader"])
    ).json()
    assert [(r["name"], r["role"]) for r in preview["recipients"]] == [("Curator", "Finance curator")]
    sent = _send(client, tokens["reader"], "memory_item", item, "wrong", "It closes on the 27th now.")
    assert sent.status_code == 201, sent.text
    assert sent.json()["sent_to"] == ["Curator"] and sent.json()["stored_as"]["type"] == "memory_signal"
    assert sent.json()["stored_as"]["id"]
    assert len(_reports("curator1")) == 1


def test_the_memory_report_keeps_its_own_daily_limit(env):
    client, tokens, finance, world = env
    item = world.approve("Payroll closes on the 25th.", domains=[finance], title="Payroll")
    codes = [_send(client, tokens["reader"], "memory_item", item, "wrong", f"Note {i}").status_code for i in range(6)]
    assert codes == [201] * 5 + [429]


def test_a_member_cannot_report_what_they_cannot_read(env):
    client, tokens, finance, world = env
    item = world.approve("Payroll closes on the 25th.", domains=[finance], title="Payroll")
    assert _send(client, tokens["outsider"], "memory_item", item, "wrong").status_code == 404
    decision = _decision(client, tokens, finance)
    hidden = client.post(
        "/api/decisions",
        json={"title": "Pending", "statement": "Not yet.", "domain_id": finance, "decided_by_user_id": "head1"},
        headers=_h(tokens["owner"]),
    ).json()
    assert hidden["status"] == "pending"
    assert _send(client, tokens["reader"], "decision", hidden["id"], "wrong").status_code == 404
    assert _send(client, tokens["outsider"], "decision", decision["id"], "wrong").status_code == 404
    assert _send(client, tokens["reader"], "metric", "nope/missing", "wrong").status_code == 404


def test_an_agent_credential_cannot_send_or_preview(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    assert _send(client, tokens["owner_agent"], "decision", decision["id"], "wrong").status_code == 403
    got = client.get(
        ROUTE, params={"target_type": "decision", "target_id": decision["id"]}, headers=_h(tokens["owner_agent"])
    )
    assert got.status_code == 403


def test_an_empty_note_gets_a_default_text_and_a_request_only_takes_wrong(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    assert _send(client, tokens["reader"], "decision", decision["id"], "wrong", note="x" * 2001).status_code == 422
    blank = _send(client, tokens["reader"], "decision", decision["id"], "wrong", note="   ")
    assert blank.status_code == 201
    from src.repositories import issue_reports_repo

    assert "no details given" in issue_reports_repo().get(blank.json()["stored_as"]["id"])["body"]
    request = client.post(
        "/api/decision-requests", json={"question": "Do we hedge?", "domain_id": finance}, headers=_h(tokens["reader"])
    ).json()["request"]
    preview = client.get(
        ROUTE, params={"target_type": "decision_request", "target_id": request["id"]}, headers=_h(tokens["reader"])
    ).json()
    assert preview["intents"] == ["wrong"]
    assert _send(client, tokens["reader"], "decision_request", request["id"], "define").status_code == 422
    sent = _send(client, tokens["reader"], "decision_request", request["id"], "wrong", "The question is unclear.")
    assert sent.status_code == 201 and set(sent.json()["sent_to"]) == {"Owner", "Head of Finance"}
    assert len(_reports("head1")) == 1


def test_reports_are_rate_limited_per_person(env, monkeypatch):
    client, tokens, _finance, _ = env
    from app.api import knowledge_reports

    monkeypatch.setattr(knowledge_reports, "REPORTS_PER_HOUR", 2)
    term = _term()
    codes = [_send(client, tokens["head"], "glossary_term", term, "wrong", f"n{i}").status_code for i in range(3)]
    assert codes == [201, 201, 429]


def test_the_recipient_sees_the_open_report_and_resolving_it_closes_it_for_everyone(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    stored = _send(client, tokens["reader"], "decision", decision["id"], "wrong", "Six hours is too short.").json()
    params = {"target_type": "decision", "target_id": decision["id"]}
    seen = client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"]
    assert [(r["reporter_name"], r["intent"], r["note"]) for r in seen] == [
        ("Reader", "wrong", "Six hours is too short.")
    ]
    assert "reader@example.com" not in str(seen)
    assert client.get(SEND + "/open", params=params, headers=_h(tokens["reader"])).json()["reports"] == []
    report_id = seen[0]["report_id"]
    assert client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["curator"])).status_code == 404
    assert client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["owner_agent"])).status_code == 403
    done = client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["owner"]))
    assert done.status_code == 200, done.text
    assert client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"] == []
    assert client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["owner"])).status_code == 404
    from src.repositories import issue_reports_repo

    assert issue_reports_repo().get(stored["stored_as"]["id"])["status"] == "resolved"
    told = [r for r in _inbox("reader1") if r["kind"] == "knowledge_report_resolved"]
    assert len(told) == 1
    assert told[0]["title"] == "Owner resolved your report about Travel policy"
    assert told[0]["url"] == f"/decisions/{decision['id']}"


def test_an_admin_can_resolve_a_report_sent_to_someone_else(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    _send(client, tokens["reader"], "decision", decision["id"], "wrong", "Unclear.")
    params = {"target_type": "decision", "target_id": decision["id"]}
    report_id = client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"][0]["report_id"]
    assert client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["admin"])).status_code == 200
    assert client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"] == []


def test_a_memory_report_links_to_the_item_in_knowledge_and_open_is_off_with_the_switch(env, monkeypatch):
    client, tokens, finance, world = env
    item = world.approve("Payroll closes on the 25th.", domains=[finance], title="Payroll")
    _send(client, tokens["reader"], "memory_item", item, "wrong", "It moved.")
    assert _reports("curator1")[0]["url"] == f"/knowledge/memory?sel={item}"
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: False)
    off = client.get(
        SEND + "/open", params={"target_type": "memory_item", "target_id": item}, headers=_h(tokens["curator"])
    )
    assert off.status_code == 404


def test_reporting_your_own_item_goes_to_the_area_deciders_then_admins(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    params = {"target_type": "decision", "target_id": decision["id"]}
    preview = client.get(ROUTE, params=params, headers=_h(tokens["owner"])).json()
    assert [r["name"] for r in preview["recipients"]] == ["Head of Finance"]
    assert preview["recipients"][0]["role"] == "area deciders"
    sent = _send(client, tokens["owner"], "decision", decision["id"], "wrong", "I got it wrong.")
    assert sent.status_code == 201 and sent.json()["sent_to"] == ["Head of Finance"]
    assert len(_reports("head1")) == 1 and _reports("owner1") == []
    term = _term()
    alone = _send(client, tokens["admin"], "glossary_term", term, "wrong")
    assert alone.status_code == 201 and alone.json()["sent_to"] == []
    assert alone.json()["stored_as"]["type"] == "issue_report"
    preview = client.get(
        ROUTE, params={"target_type": "glossary_term", "target_id": term}, headers=_h(tokens["admin"])
    ).json()
    assert preview["recipients"] == [] and preview["no_owner"] is True


def test_closing_the_issue_in_the_admin_queue_settles_the_report_once(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    stored = _send(client, tokens["reader"], "decision", decision["id"], "wrong", "Too short.").json()["stored_as"]
    params = {"target_type": "decision", "target_id": decision["id"]}
    report_id = client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"][0]["report_id"]
    closed = client.post(f"/api/admin/issues/{stored['id']}/resolve", json={}, headers=_h(tokens["admin"]))
    assert closed.status_code == 200, closed.text
    assert client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"] == []
    told = [r for r in _inbox("reader1") if r["kind"] == "knowledge_report_resolved"]
    assert [r["title"] for r in told] == ["Admin resolved your report about Travel policy"]
    assert client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["owner"])).status_code == 404
    assert len([r for r in _inbox("reader1") if r["kind"] == "knowledge_report_resolved"]) == 1


def test_an_open_report_stays_visible_after_the_inbox_row_is_read_and_removed(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    _send(client, tokens["reader"], "decision", decision["id"], "wrong", "Too short.")
    row = _reports("owner1")[0]
    from app.notifications import NEEDS_YOU_KINDS
    from src.repositories import notifications_inbox_repo

    notifications_inbox_repo().mark_read("owner1", row["id"])
    notifications_inbox_repo().delete("owner1", row["id"], sorted(NEEDS_YOU_KINDS))
    params = {"target_type": "decision", "target_id": decision["id"]}
    assert len(client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"]) == 1


def test_define_falls_back_to_an_issue_when_the_matching_request_is_not_visible(env, monkeypatch):
    client, tokens, _finance, _ = env
    enable_metric_governance(monkeypatch)
    metric = _metric()
    from src.repositories import certification_requests_repo
    from src.repositories.certification_requests_pg import RequestNotAuthorized

    def refuse(self, **kwargs):
        raise RequestNotAuthorized()

    monkeypatch.setattr(type(certification_requests_repo()), "file", refuse)
    sent = _send(client, tokens["reader"], "metric", metric, "define", "Please approve it.")
    assert sent.status_code == 201, sent.text
    assert sent.json()["stored_as"]["type"] == "issue_report"


def test_a_refused_report_does_not_use_up_the_hourly_allowance(env, monkeypatch):
    client, tokens, _finance, _ = env
    from app.api import knowledge_reports

    monkeypatch.setattr(knowledge_reports, "REPORTS_PER_HOUR", 2)
    term = _term()
    for _ in range(4):
        refused = _send(client, tokens["curator"], "glossary_term", term, "undecided", area_id="no-such-area")
        assert refused.status_code == 422
    assert _send(client, tokens["curator"], "glossary_term", term, "wrong").status_code == 201
    assert _send(client, tokens["curator"], "glossary_term", term, "wrong").status_code == 201
    assert _send(client, tokens["curator"], "glossary_term", term, "wrong").status_code == 429


def test_resolving_a_report_closes_its_issue_the_way_the_admin_queue_does(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    stored = _send(client, tokens["reader"], "decision", decision["id"], "wrong", "Too short.").json()["stored_as"]
    params = {"target_type": "decision", "target_id": decision["id"]}
    report_id = client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"][0]["report_id"]
    from src.repositories import audit_repo, issue_reports_repo

    browsed, _ = audit_repo().query(action="knowledge_report.browse", limit=10)
    assert browsed
    assert client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["owner"])).status_code == 200
    issue = issue_reports_repo().get(stored["id"])
    assert issue["status"] == "resolved" and issue["resolution_note"] == "Resolved from Knowledge"
    closed, _ = audit_repo().query(action="issue.resolved", resource=stored["id"], limit=10)
    assert len(closed) == 1
    settled, _ = audit_repo().query(action="knowledge_report.resolved", limit=10)
    assert len(settled) == 1
    told = [r for r in _inbox("reader1") if r["kind"] == "knowledge_report_resolved"]
    assert [r["title"] for r in told] == ["Owner resolved your report about Travel policy"]


def test_a_report_still_resolves_when_its_issue_was_closed_already(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    stored = _send(client, tokens["reader"], "decision", decision["id"], "wrong", "Too short.").json()["stored_as"]
    params = {"target_type": "decision", "target_id": decision["id"]}
    report_id = client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"][0]["report_id"]
    from src.repositories import issue_reports_repo

    issue_reports_repo().resolve(stored["id"], resolved_by="admin@example.com", resolution_note="Done.")
    assert client.post(f"{SEND}/{report_id}/resolution", headers=_h(tokens["owner"])).status_code == 200
    assert client.get(SEND + "/open", params=params, headers=_h(tokens["owner"])).json()["reports"] == []


def test_an_empty_undecided_report_does_not_put_the_item_name_in_the_question(env):
    client, tokens, finance, _ = env
    decision = _decision(client, tokens, finance)
    sent = _send(client, tokens["reader"], "decision", decision["id"], "undecided", note="")
    assert sent.status_code == 201, sent.text
    from src.repositories import decision_requests_repo

    request = decision_requests_repo().get(sent.json()["stored_as"]["id"])
    assert "Travel policy" not in request["question"]
    assert "Travel policy" in request["context"]
    asked = _send(client, tokens["reader"], "decision", decision["id"], "undecided", note="Does it cover rail?")
    assert decision_requests_repo().get(asked.json()["stored_as"]["id"])["question"] == "Does it cover rail?"
