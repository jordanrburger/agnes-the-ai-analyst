from __future__ import annotations

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

FILE = "/api/cant-answer-reports"
QUEUE = "/api/admin/data-requests"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.auth.jwt import create_access_token
    from src.repositories import table_registry_repo, users_repo

    users_repo().create(id="analyst2", email="analyst2@test.com", name="Second Analyst")
    table_registry_repo().register(id="payroll_tbl", name="payroll", source_type="local", query_mode="local")
    return (
        client,
        admin_token,
        create_access_token("analyst1", "analyst@test.com"),
        create_access_token("analyst2", "analyst2@test.com"),
    )


def _report(http, token, **body):
    payload = {
        "question": "How many refunds per country last week?",
        "missing": "data",
        "what": "daily refunds by country",
    }
    return http.post(FILE, json={**payload, **body}, headers=_h(token))


def _notify(monkeypatch):
    from app.services import admin_queue_notify as aqn
    from app.services.admin_dashboard import ResolvedSignal
    from app.web.admin_signals import Signal
    from src.repositories import admin_queue_items_repo

    def resolve():
        waiting = len(admin_queue_items_repo().waiting_ids("data_requests"))
        if not waiting:
            return []
        signal = Signal(count=waiting, href="/admin/improvement/data-requests", blurb="waiting")
        return [
            ResolvedSignal(
                key="data_requests", title="Data requests", zone="needs_you", severity="action", signal=signal
            )
        ]

    monkeypatch.setattr("app.services.admin_dashboard.resolve_waiting_decisions", resolve)
    aqn.run_admin_queue_notifications()


def _admin_items(user_id: str) -> list[dict]:
    from src.repositories import notifications_inbox_repo

    return [
        row
        for row in notifications_inbox_repo().list_for_user(user_id, limit=100)
        if row["kind"] == "admin_queue" and row["target_type"] == "data_requests"
    ]


def test_one_request_per_missing_thing_reaches_the_admins_and_closes(env, monkeypatch):
    client, admin_token, analyst, analyst2 = env
    _notify(monkeypatch)
    assert _report(client, analyst).status_code == 201
    assert (
        _report(client, analyst2, what="Daily refunds, by country!", question="Refunds by day per market?").status_code
        == 201
    )

    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    assert request["people"] == 2 and request["reports"] == 2

    _notify(monkeypatch)
    [item] = _admin_items("admin1")
    assert item["target_id"] == request["id"] and "2 people" in item["body"]

    resolved = client.post(f"{QUEUE}/{request['id']}/resolve", json={"resolution": "added"}, headers=_h(admin_token))
    assert resolved.status_code == 200 and resolved.json()["state"] == "added"
    _notify(monkeypatch)
    [handled] = _admin_items("admin1")
    assert handled["resolved_at"] is not None


def test_filing_reveals_nothing_about_other_reporters(env):
    client, _admin_token, analyst, analyst2 = env
    first = _report(client, analyst)
    joined = _report(client, analyst2)
    assert first.status_code == joined.status_code == 201
    assert set(first.json()) == set(joined.json()) == {"outcome", "report_id", "message"}
    assert first.json()["outcome"] == joined.json()["outcome"] == "recorded"
    assert first.json()["message"] == joined.json()["message"]


def test_a_non_admin_reads_no_request(env):
    client, admin_token, analyst, _analyst2 = env
    _report(client, analyst)
    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    assert client.get(QUEUE, headers=_h(analyst)).status_code == 403
    assert client.get(f"{QUEUE}/{request['id']}", headers=_h(analyst)).status_code == 403
    assert (
        client.post(f"{QUEUE}/{request['id']}/resolve", json={"resolution": "added"}, headers=_h(analyst)).status_code
        == 403
    )


def test_an_unreadable_table_is_refused_like_an_unknown_one(env):
    client, admin_token, analyst, _analyst2 = env
    unreadable = _report(client, analyst, table_ids=["payroll_tbl"])
    unknown = _report(client, analyst, table_ids=["no_such_tbl"])
    assert unreadable.status_code == unknown.status_code == 422
    assert unreadable.json() == unknown.json()
    assert _report(client, admin_token, table_ids=["no_such_tbl"]).json() == unknown.json()


def test_a_data_request_never_reaches_memory_review(env):
    from src.corporate_memory.review import ReviewError, decide
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    client, admin_token, analyst, _analyst2 = env
    _report(client, analyst)
    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    assert improvement_proposals_repo().get(request["id"], reader=MemoryReader.organisation()) is None
    with pytest.raises(ReviewError) as refused:
        decide(request["id"], decision="approve", actor_id="admin1")
    assert refused.value.code == "proposal_not_found"


def test_a_conversation_files_each_question_once_and_at_most_three(env):
    client, _admin_token, analyst, _analyst2 = env
    session = {"client": "claude_code", "client_session_id": "sess-1"}
    first = _report(client, analyst, **session)
    again = _report(client, analyst, **session)
    assert again.json()["report_id"] == first.json()["report_id"]
    for n in (2, 3):
        assert _report(client, analyst, question=f"Question {n}?", **session).status_code == 201
    refused = _report(client, analyst, question="Question 4?", **session)
    assert refused.status_code == 429 and refused.json()["detail"]["code"] == "cant_answer_rate_limited"


def test_search_ignores_case_and_accents(env):
    client, admin_token, analyst, _analyst2 = env
    _report(client, analyst, what="Café sales by day")
    found = client.get(QUEUE, params={"q": "CAFE day"}, headers=_h(admin_token)).json()["items"]
    assert [r["what"] for r in found] == ["Café sales by day"]
    assert client.get(QUEUE, params={"q": "tea"}, headers=_h(admin_token)).json()["items"] == []


def test_a_reporter_lists_only_their_own_reports(env):
    client, _admin_token, analyst, analyst2 = env
    _report(client, analyst)
    _report(client, analyst2, question="Refunds by market?")
    _report(client, analyst, missing="definition", what="active customer", question="How many active customers?")
    mine = client.get(FILE, headers=_h(analyst)).json()["items"]
    assert [r["question"] for r in mine] == ["How many active customers?", "How many refunds per country last week?"]
    assert [(r["missing"], r["state"], r["closing_note"]) for r in mine] == [
        ("definition", "open", None),
        ("data", "open", None),
    ]
    assert "people" not in mine[0] and "Refunds by market?" not in str(mine)


def test_a_merged_report_shows_the_surviving_request_without_its_words(env):
    client, admin_token, analyst, analyst2 = env
    _report(client, analyst, what="refunds per day by country")
    _report(client, analyst2, what="daily refund counts per market")
    items = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    keep, merge = items[0]["id"], items[1]["id"]
    client.post(
        f"{QUEUE}/{merge}/resolve", json={"resolution": "duplicate", "duplicate_of": keep}, headers=_h(admin_token)
    )
    client.post(f"{QUEUE}/{keep}/resolve", json={"resolution": "declined", "note": "Not ours"}, headers=_h(admin_token))
    for token in (analyst, analyst2):
        [row] = client.get(FILE, headers=_h(token)).json()["items"]
        assert row["state"] == "declined" and row["closing_note"] == "Not ours"
    assert client.get(FILE, headers=_h(analyst2)).json()["items"][0]["what"] == "daily refund counts per market"


def test_reporters_are_told_once_each_and_in_their_own_words(env):
    from src.repositories import notifications_inbox_repo

    client, admin_token, analyst, analyst2 = env
    _report(client, analyst)
    _report(client, analyst, question="And per region?")
    _report(client, analyst2, what="Daily refunds, by country!")
    _report(client, admin_token, what="DAILY refunds by country", question="Refunds per day?")
    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    client.post(
        f"{QUEUE}/{request['id']}/resolve", json={"resolution": "declined", "note": "Not ours"}, headers=_h(admin_token)
    )
    told = {
        user_id: [
            row
            for row in notifications_inbox_repo().list_for_user(user_id, limit=100)
            if row["kind"] == "data_request_resolved"
        ]
        for user_id in ("analyst1", "analyst2", "admin1")
    }
    assert {user_id: [row["body"] for row in rows] for user_id, rows in told.items()} == {
        "analyst1": ["daily refunds by country · Not ours"],
        "analyst2": ["Daily refunds, by country! · Not ours"],
        "admin1": ["DAILY refunds by country · Not ours"],
    }
    assert told["analyst1"][0]["url"] == "/documentation/finding-data#when-a-table-is-missing"


def test_a_duplicate_tells_nobody_and_one_failed_notice_stops_no_other(env, monkeypatch):
    sent = []

    def first_fails(uid, p):
        sent.append(uid)
        if len(sent) == 1:
            raise RuntimeError("down")

    monkeypatch.setattr("app.notifications.publish_notification", first_fails)
    client, admin_token, analyst, analyst2 = env
    _report(client, analyst, what="a")
    _report(client, analyst2, what="b")
    keep, merge = [i["id"] for i in client.get(QUEUE, headers=_h(admin_token)).json()["items"]]
    merged = client.post(
        f"{QUEUE}/{merge}/resolve", json={"resolution": "duplicate", "duplicate_of": keep}, headers=_h(admin_token)
    )
    assert merged.status_code == 200 and sent == []
    added = client.post(f"{QUEUE}/{keep}/resolve", json={"resolution": "added"}, headers=_h(admin_token))
    assert added.status_code == 200 and sorted(sent) == ["analyst1", "analyst2"]


def test_a_source_hint_reaches_the_admin_and_in_progress_reaches_the_reporter(env, monkeypatch):
    from app import switches

    client, admin_token, analyst, analyst2 = env
    hint = {"system": "NetSuite", "location": "finance.vendor_bills", "report": "", "quote": "it's in vendor_bills"}
    assert _report(client, analyst, source_hint=hint).status_code == 201
    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    start = f"{QUEUE}/{request['id']}/start"
    assert client.get(f"{QUEUE}/{request['id']}", headers=_h(admin_token)).json()["source_hints"] == []
    off = client.post(start, headers=_h(admin_token))
    assert off.status_code == 409 and off.json()["detail"]["code"] == "data_request_source_hints_disabled"

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "data_request_source_hints" or real(name))
    no_quote = _report(client, analyst2, source_hint={**hint, "quote": ""})
    assert no_quote.status_code == 400 and no_quote.json()["detail"]["code"] == "hint_quote_required"
    noisy = {**hint, "system": "Net\x00Suite\u202e", "quote": "it's in\nvendor_bills"}
    assert _report(client, analyst2, source_hint=noisy).status_code == 201
    detail = client.get(f"{QUEUE}/{request['id']}", headers=_h(admin_token)).json()
    assert detail["source_hints"] == [hint] and detail["can_mark_in_progress"] is True

    _notify(monkeypatch)
    [item] = _admin_items("admin1")
    assert "In NetSuite / finance.vendor_bills" in item["body"]

    assert client.post(start, headers=_h(analyst)).status_code == 403
    marked = client.post(start, headers=_h(admin_token))
    assert marked.status_code == 200 and marked.json()["state"] == "in_progress"
    [mine] = client.get(FILE, headers=_h(analyst2)).json()["items"]
    assert mine["state"] == "in_progress" and mine["resolved_at"] is None
    monkeypatch.setattr(switches, "switch_value", real)
    assert [r["state"] for r in client.get(QUEUE, headers=_h(admin_token)).json()["items"]] == ["open"]
    assert client.get(FILE, headers=_h(analyst2)).json()["items"][0]["state"] == "open"
    added = client.post(f"{QUEUE}/{request['id']}/resolve", json={"resolution": "added"}, headers=_h(admin_token))
    assert added.status_code == 200 and added.json()["state"] == "added"
    assert client.post(start, headers=_h(admin_token)).status_code == 409


def test_a_private_conversation_keeps_the_hint_but_not_the_quote(env, monkeypatch):
    from app import switches
    from app.api import cant_answer

    client, admin_token, analyst, _analyst2 = env
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "data_request_source_hints" or real(name))
    monkeypatch.setattr(cant_answer, "_private_conversation", lambda *args: True)
    hint = {"system": "NetSuite", "location": "", "report": "", "quote": "ask finance, it's in NetSuite"}
    assert _report(client, analyst, source_hint=hint).status_code == 201
    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    detail = client.get(f"{QUEUE}/{request['id']}", headers=_h(admin_token)).json()
    assert detail["source_hints"] == [{**hint, "quote": ""}]


def test_a_private_question_reaches_only_admins_who_may_read_conversations(env, monkeypatch):
    from app.api import cant_answer
    from app.auth import super_admin

    client, admin_token, analyst, _analyst2 = env
    monkeypatch.setattr(cant_answer, "_private_conversation", lambda *args: True)
    assert _report(client, analyst, detail="looked in the orders table").status_code == 201
    [request] = client.get(QUEUE, headers=_h(admin_token)).json()["items"]
    monkeypatch.setattr(super_admin, "can_read_transcripts", lambda *args, **kwargs: False)
    [withheld] = client.get(f"{QUEUE}/{request['id']}", headers=_h(admin_token)).json()["request_reports"]
    assert (withheld["question"], withheld["detail"]) == (cant_answer.PRIVATE_QUESTION, "")
    monkeypatch.setattr(super_admin, "can_read_transcripts", lambda *args, **kwargs: True)
    [shown] = client.get(f"{QUEUE}/{request['id']}", headers=_h(admin_token)).json()["request_reports"]
    assert shown["question"] == "How many refunds per country last week?"
