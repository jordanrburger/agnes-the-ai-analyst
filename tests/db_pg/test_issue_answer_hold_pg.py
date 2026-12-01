from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg._issue_helpers import (
    TRACKER,
    Picks,
    answer_hold,
    auth,
    backdate_hold,
    file_report,
    needs_you,
    repo,
    run_route,
    run_triage,
)
from tests.issue_connector.fake_connector import FakeConnector

pytestmark = pytest.mark.pg_only

ANA = {"user_id": "U1", "name": "Ana"}
DATA = {"id": "data", "name": "Data team", "description": "Numbers.", "kind": "group"}


@pytest.fixture
def env(seeded_app_both, monkeypatch):
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    import app.services.support_sender as sender
    from app import switches
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    filed: list[str] = []
    real_post_file = sender.post_file

    def _file(row, before_routing=None):
        filed.append(row["id"])
        return sender.SendResult(external_id=f"SUP-{len(filed)}")

    def _no_wire(*_a, **_kw):
        raise AssertionError("a test reached the real HTTP layer")

    monkeypatch.setattr(sender, "_post", _no_wire)
    monkeypatch.setattr(sender, "post_file", _file)
    real = switches.switch_value
    flags = {"issue_triage": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    picks = Picks()
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", lambda *_a, **_kw: picks)
    monkeypatch.setattr("src.issue_triage._extractor_cache", None)

    def group(name: str, user_id: str, email: str) -> str:
        users_repo().create(id=user_id, email=email, name=name)
        created = user_groups_repo().create(name=name, description="t", created_by="test")
        user_group_members_repo().add_member(user_id, created["id"], source="admin", added_by="test")
        return str(created["id"])

    s = seeded_app_both
    client, admin = s["client"], auth(s["admin_token"])
    data = {**DATA, "group_id": group("data-team", "member1", "member@x.org")}
    rubric = {
        "responders": [TRACKER, data],
        "coordinators_group_id": group("coord", "coord1", "c@x.org"),
        "enabled": True,
    }
    r = client.put("/api/admin/issue-triage/rubric", json=rubric, headers=admin)
    assert r.status_code == 200, r.text
    created = client.post("/api/admin/issue-connectors", json={"name": "Answer bot"}, headers=admin)
    assert created.status_code == 201, created.text
    connector = created.json()["connector"]
    patched = client.patch(
        f"/api/admin/issue-connectors/{connector['id']}", json={"answers_first": True}, headers=admin
    )
    assert patched.status_code == 200 and patched.json()["answers_first"] is True, patched.text
    return {
        **s,
        "admin": admin,
        "rubric": rubric,
        "connector": connector,
        "fake": FakeConnector(client, created.json()["token"]["token"]),
        "filed": filed,
        "real_post_file": real_post_file,
        "flags": flags,
        "picks": picks,
    }


def _rows(sql: str, **params) -> list:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return list(conn.execute(sa.text(sql), params).all())


def _events(issue_id: str) -> list[tuple]:
    return _rows("SELECT kind, connector_id FROM issue_connector_events WHERE issue_id = :i ORDER BY id", i=issue_id)


def _pending(issue_id: str) -> bool:
    cutover = datetime.now(UTC) - timedelta(days=7)
    return issue_id in {r["id"] for r in repo().list_pending_reports(cutover_at=cutover)}


def _in_admin_queue(issue_id: str) -> bool:
    from src.repositories import admin_queue_items_repo

    return issue_id in admin_queue_items_repo().waiting_ids("issue_reports")


def _time_out(issue_id: str) -> None:
    from app.worker.kinds_issue_triage import time_out

    backdate_hold(issue_id, "answer_by")
    assert time_out({"issue_id": issue_id}) == {"timed_out": True}
    assert time_out({"issue_id": issue_id}) == {"timed_out": False}
    run_route(issue_id)


@pytest.mark.parametrize("responder", ["support", "data"])
def test_a_held_report_is_routed_once_when_its_answer_times_out(env, responder):
    from app.services.support_sender import deliver_report

    env["picks"].responder_id = responder
    fake = env["fake"]
    thread = fake.file(ANA, "The export fails")
    issue_id = thread.report_id

    assert run_triage(issue_id) == {"state": "decided", "responder_id": responder, "held": True}
    hold = answer_hold(issue_id)
    assert (hold["state"], hold["connector_id"]) == ("answering", env["connector"]["id"])
    assert hold["answer_by"] - hold["created_at"] >= timedelta(minutes=14)
    assert deliver_report(issue_id) is False and not _pending(issue_id)
    assert needs_you(issue_id) == [] and not _in_admin_queue(issue_id)
    assert _events(issue_id) == [("answer.requested", env["connector"]["id"])]
    [requested] = fake.poll()
    assert (requested["type"], requested["thread_ref"]) == ("answer.requested", thread.thread_ref)
    assert requested["data"]["responder"]["id"] == responder and requested["data"]["body"] == "The export fails"
    [job] = _rows("SELECT run_after FROM jobs WHERE idempotency_key = :k", k=f"issue-answer-timeout:{issue_id}")
    assert job[0] == hold["answer_by"]

    _time_out(issue_id)

    hold = answer_hold(issue_id)
    assert (hold["state"], hold["outcome"]) == ("routed", "timed_out")
    assert [e for e in fake.poll() if e["type"] == "responder.changed"] and fake.poll() == []
    assert [k for k, _ in _events(issue_id)].count("responder.changed") == 1
    if responder == "support":
        assert env["filed"] == [issue_id] and needs_you(issue_id) == [] and not _in_admin_queue(issue_id)
    else:
        assert env["filed"] == [] and needs_you(issue_id) == ["member1"] and _in_admin_queue(issue_id)
    from src.repositories import issue_triage_repo

    moves = [(m["move"], m["to_responder_id"]) for m in issue_triage_repo().list_moves(issue_id)]
    assert moves == [("triage", responder), ("answer_routed", responder)]


def test_a_held_report_whose_reporter_is_its_groups_only_member_routes_to_the_coordinators(env):
    from src.issue_triage import REASON_REPORTER_ALONE
    from src.repositories import issue_triage_repo

    fake, client = env["fake"], env["client"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"match_email_domains": ["x.org"]}, headers=env["admin"]).status_code == 200
    issue_id = fake.file({**ANA, "email": "member@x.org"}, "Numbers are off").report_id
    assert repo().get(issue_id)["created_by"] == "member1"
    assert run_triage(issue_id) == {"state": "decided", "responder_id": "data", "held": True}

    _time_out(issue_id)

    moves = issue_triage_repo().list_moves(issue_id)
    assert [(m["move"], m["to_responder_id"]) for m in moves] == [("triage", "data"), ("answer_routed", "default")]
    assert moves[-1]["reason"].endswith(REASON_REPORTER_ALONE)
    assert [
        (e["data"]["responder"]["id"], e["data"]["move"]) for e in fake.poll() if e["type"] == "responder.changed"
    ] == [("default", "answer_routed")]
    assert [k for k, _ in _events(issue_id)].count("responder.changed") == 1
    assert needs_you(issue_id) == ["coord1"]

    awaited = fake.file({**ANA, "email": "member@x.org"}, "Totals are off").report_id
    run_triage(awaited)
    version = client.get(f"/api/issues/{awaited}", headers=env["admin"]).json()["triage"]["version"]
    path = f"/api/issues/{awaited}/awaiting-reporter"
    assert client.post(path, json={"version": version}, headers=env["admin"]).status_code == 200
    assert issue_triage_repo().get(awaited)["responder_id"] == "default"


def _routing_state(issue_id: str) -> tuple:
    return (
        _rows(
            "SELECT id, move, to_responder_id FROM issue_responder_moves WHERE issue_id = :i ORDER BY id", i=issue_id
        ),
        _rows("SELECT responder_id, responder_kind, version FROM issue_triage WHERE issue_id = :i", i=issue_id),
        _rows("SELECT id FROM issue_connector_events WHERE issue_id = :i ORDER BY id", i=issue_id),
        _rows("SELECT id FROM jobs WHERE idempotency_key LIKE :k ORDER BY id", k=f"%{issue_id}%"),
        answer_hold(issue_id),
    )


@pytest.mark.parametrize(
    ("email", "gone", "routes_to"), [("member@x.org", False, "default"), (None, False, "data"), (None, True, "default")]
)
def test_an_escalation_names_where_it_goes_before_and_after_the_answer(env, email, gone, routes_to):
    fake, client = env["fake"], env["client"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"match_email_domains": ["x.org"]}, headers=env["admin"]).status_code == 200
    thread = fake.file({**ANA, "email": email} if email else ANA, "Numbers are off")
    issue_id = thread.report_id
    assert run_triage(issue_id) == {"state": "decided", "responder_id": "data", "held": True}
    if gone:
        from src.repositories import user_group_members_repo, user_groups_repo

        group_id = env["rubric"]["responders"][1]["group_id"]
        user_group_members_repo().remove_member("member1", group_id)
        user_groups_repo().delete(group_id)
    before = _routing_state(issue_id)

    [requested] = fake.poll()
    [pending] = fake.links()["answer_requests"]
    assert requested["data"]["responder"]["id"] == "data"
    assert requested["data"]["routes_to"] == pending["data"]["routes_to"]
    assert (requested["data"]["routes_to"]["id"], requested["data"]["routes_to"]["kind"]) == (routes_to, "group")
    assert _routing_state(issue_id) == before

    r = _answer(fake, thread_ref=thread.thread_ref, verdict="escalate")
    assert r.status_code == 200 and r.json()["responder"] == requested["data"]["routes_to"], r.text
    changed = [e["data"]["responder"] for e in fake.poll() if e["type"] == "responder.changed"]
    assert changed == [r.json()["responder"]]
    from app.worker.kinds_issue_triage import route

    assert route({"issue_id": issue_id}) == {"routed": routes_to}
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE issue_triage SET responder_id = 'support', responder_kind = 'support_tracker' WHERE issue_id = :i"
            ),
            {"i": issue_id},
        )
    replay = _answer(fake, thread_ref=thread.thread_ref, verdict="escalate")
    assert replay.status_code == 200 and replay.json()["replayed"] is True, replay.text
    assert replay.json()["responder"] == r.json()["responder"]


def test_a_held_report_the_tracker_would_now_refuse_routes_to_the_coordinators(env, monkeypatch):
    from src.issue_triage import REASON_TRACKER_REFUSED
    from src.repositories import issue_triage_repo

    env["picks"].responder_id = "support"
    issue_id = env["fake"].file(ANA, "The export fails").report_id
    assert run_triage(issue_id) == {"state": "decided", "responder_id": "support", "held": True}
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) + timedelta(days=1)).isoformat())

    _time_out(issue_id)

    moves = issue_triage_repo().list_moves(issue_id)
    assert [(m["move"], m["to_responder_id"]) for m in moves] == [("triage", "support"), ("answer_routed", "default")]
    assert moves[-1]["reason"].endswith(REASON_TRACKER_REFUSED)
    assert env["filed"] == [] and needs_you(issue_id) == ["coord1"]


def test_the_sweep_routes_a_hold_whose_timeout_job_was_lost(env):
    from app.worker.kinds_issue_triage import sweep
    from src.db_pg import get_engine

    issue_id = env["fake"].file(ANA, "Charts blank").report_id
    run_triage(issue_id)
    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM jobs WHERE idempotency_key LIKE 'issue-answer-%'"))
        conn.execute(
            sa.text("UPDATE issue_answer_holds SET answer_by = now() - interval '10 minutes' WHERE issue_id = :i"),
            {"i": issue_id},
        )
    assert sweep({})["timed_out"] == 1
    assert answer_hold(issue_id)["state"] == "routed"
    assert _rows("SELECT 1 FROM jobs WHERE idempotency_key = :k", k=f"issue-answer-route:{issue_id}")


@pytest.mark.parametrize("case", ["sensitive", "no_connector", "restricted"])
def test_no_hold_starts_and_the_report_routes_at_triage(env, case):
    client, admin = env["client"], env["admin"]
    token = env["analyst_token"]
    page_url = None
    if case == "sensitive":
        rubric = env["rubric"]
        rubric["responders"][1]["sensitive"] = True
        assert client.put("/api/admin/issue-triage/rubric", json=rubric, headers=admin).status_code == 200
    elif case == "no_connector":
        body = {"answers_first": False}
        r = client.patch(f"/api/admin/issue-connectors/{env['connector']['id']}", json=body, headers=admin)
        assert r.status_code == 200, r.text
    else:
        token, page_url = env["admin_token"], "https://agnes.example.com/admin/sessions/s1"
    issue_id = file_report(client, token, page_url=page_url)["id"]

    outcome = run_triage(issue_id)

    assert answer_hold(issue_id) is None
    assert "answer.requested" not in [k for k, _ in _events(issue_id)]
    if case == "restricted":
        assert outcome == {"skipped": "not_waiting"}
    else:
        assert outcome == {"state": "decided", "responder_id": "data"}
        assert needs_you(issue_id) == ["member1"]


def test_a_reassign_while_held_ends_the_hold_and_routes_once(env):
    fake, client = env["fake"], env["client"]
    issue_id = fake.file(ANA, "Login slow").report_id
    run_triage(issue_id)
    version = client.get(f"/api/issues/{issue_id}", headers=env["admin"]).json()["triage"]["version"]

    body = {"to": "default", "reason": "coordinators take it", "version": version}
    moved = client.post(f"/api/issues/{issue_id}/reassign", json=body, headers=env["admin"])
    assert moved.status_code == 200, moved.text

    hold = answer_hold(issue_id)
    assert (hold["state"], hold["outcome"]) == ("closed", "staff")
    assert needs_you(issue_id) == ["coord1"]
    assert [
        (e["data"]["responder"]["id"], e["data"]["move"]) for e in fake.poll() if e["type"] == "responder.changed"
    ] == [("default", "reassign")]
    assert _rows("SELECT 1 FROM jobs WHERE idempotency_key = :k", k=f"issue-answer-route:{issue_id}") == []


def test_a_second_answer_first_connector_is_refused(env):
    client, admin = env["client"], env["admin"]
    other = client.post("/api/admin/issue-connectors", json={"name": "Second bot"}, headers=admin).json()["connector"]
    path = f"/api/admin/issue-connectors/{other['id']}"

    taken = client.patch(path, json={"answers_first": True}, headers=admin)
    assert taken.status_code == 409 and taken.json()["detail"]["error"] == "answers_first_taken", taken.text
    assert client.patch(path, json={"answer_timeout_minutes": 121}, headers=admin).status_code == 422
    me = env["fake"]._call("get", "/me").json()
    assert (me["answers_first"], me["answer_timeout_minutes"]) == (True, 15)


def _answer(fake: FakeConnector, **body) -> object:
    return fake._call("post", "/answer", json=body)


def _notified(user_id: str, kind: str, issue_id: str) -> int:
    return len(
        _rows(
            "SELECT 1 FROM notifications WHERE user_id = :u AND kind = :k AND target_id = :i",
            u=user_id,
            k=kind,
            i=issue_id,
        )
    )


def test_a_solved_answer_waits_on_the_reporter_and_is_marked_automated(env):
    from app.services.support_sender import deliver_report
    from src.issue_answer_hold import resolve_after

    client, fake = env["client"], env["fake"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"match_email_domains": ["test.com"]}, headers=env["admin"]).status_code == 200
    thread = fake.file({**ANA, "email": "analyst@test.com"}, "Charts are blank")
    issue_id = thread.report_id
    run_triage(issue_id)
    [requested] = fake.poll()
    links = fake.links()
    [pending] = links["answer_requests"]
    assert pending["report"]["id"] == issue_id and pending["data"] == requested["data"]
    assert requested["data"]["routes_to"] == requested["data"]["responder"]
    assert requested["data"]["routes_to"] == {"id": "data", "name": "Data team", "kind": "group"}
    assert (links["data"][0]["responder"], links["data"][0]["answer"]["responder"]["id"]) == (None, "data")

    body = {"thread_ref": thread.thread_ref, "message_id": "A1", "body": "Refresh the table.", "verdict": "solved"}
    r = _answer(fake, **body)
    assert r.status_code == 200, r.text
    answered = r.json()
    assert (answered["report"]["status"], answered["verdict"], answered["replayed"], answered["responder"]) == (
        "awaiting_customer",
        "solved",
        False,
        None,
    )
    hold = answer_hold(issue_id)
    assert (hold["state"], hold["answer_comment_id"]) == ("solved", answered["comment_id"])
    assert hold["resolve_after"] == resolve_after(hold["answered_at"])
    [comment] = client.get(f"/api/issues/{issue_id}", headers=auth(env["analyst_token"])).json()["comments"]
    assert (comment["automated"], comment["author_kind"], comment["author_display_name"]) == (
        True,
        "admin",
        "Answer bot",
    )
    assert _notified("analyst1", "issue_awaiting_reply", issue_id) == 1
    events = fake.poll()
    assert [e["type"] for e in events] == ["status.changed"], events
    links = fake.links()
    assert links["answer_requests"] == [] and links["data"][0]["responder"] is None
    assert deliver_report(issue_id) is False and needs_you(issue_id) == []
    from src.repositories import issue_triage_repo

    moves = [(m["move"], m["actor_name"]) for m in issue_triage_repo().list_moves(issue_id)]
    assert moves == [("triage", None), ("answer_solved", "Answer bot")]
    shown = client.get(f"/api/issues/{issue_id}", headers=env["admin"]).json()["triage"]["moves"][-1]
    assert (shown["move"], shown["actor"], shown["actor_source"]) == ("answer_solved", "Answer bot", "issue_connector")

    replay = _answer(fake, **body)
    assert replay.status_code == 200 and replay.json()["replayed"] is True, replay.text
    assert (replay.json()["comment_id"], replay.json()["responder"]) == (answered["comment_id"], None)
    assert _notified("analyst1", "issue_awaiting_reply", issue_id) == 1
    other = _answer(fake, **{**body, "message_id": "A2", "verdict": "escalate"})
    assert other.status_code == 409 and other.json()["detail"]["error"] == "already_answered", other.text


@pytest.mark.parametrize("verdict", ["escalate", "solved"])
def test_the_answer_reaches_the_support_tracker_as_a_staff_comment_once_routed(env, monkeypatch, verdict):
    import app.services.support_sender as sender

    env["picks"].responder_id = "support"
    fake = env["fake"]
    issue_id = fake.file(ANA, "Login loops").report_id
    run_triage(issue_id)
    r = _answer(fake, report_id=issue_id, message_id="A1", body="Clear your cookies.", verdict=verdict)
    assert r.status_code == 200, r.text
    if verdict == "solved":
        assert env["filed"] == [] and answer_hold(issue_id)["state"] == "solved"
        staff = env["client"].post(
            f"/api/issues/{issue_id}/comments", json={"body": "Taking a look."}, headers=env["admin"]
        )
        assert staff.status_code == 201, staff.text
    hold = answer_hold(issue_id)
    assert (hold["state"], hold["outcome"]) == ("routed", "escalated" if verdict == "escalate" else "staff")
    if verdict == "escalate":
        shown = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"]).json()["triage"]["moves"][-1]
        assert (shown["move"], shown["actor"], shown["actor_source"]) == (
            "answer_routed",
            "Answer bot",
            "issue_connector",
        )
    run_route(issue_id)
    assert env["filed"] == [issue_id]
    sent: list[dict] = []

    def _post(payload, *, op):
        sent.append(payload)
        return {"external_comment_id": f"C{len(sent)}"}

    monkeypatch.setattr(sender, "_post", _post)
    for pending in repo().list_pending_comments():
        sender.deliver_comment(pending)
    answer = next(p["comment"] for p in sent if p["comment"]["id"] == r.json()["comment_id"])
    assert set(answer) == {"id", "body", "created_at", "author_kind", "author_display_name"}
    assert (answer["author_kind"], answer["author_display_name"]) == ("admin", "Answer bot")


def test_the_conversation_before_routing_goes_with_the_filing_and_is_not_sent_again(env, monkeypatch):
    import app.services.support_sender as sender

    env["picks"].responder_id = "support"
    fake = env["fake"]
    thread = fake.file(ANA, "Packages are missing")
    issue_id = thread.report_id
    run_triage(issue_id)
    answer = _answer(fake, thread_ref=thread.thread_ref, message_id="A1", body="Open the catalog.", verdict="solved")
    assert answer.status_code == 200, answer.text
    answer_id = answer.json()["comment_id"]
    reply_id = fake.send(thread, ANA, "didnt help")["comment_id"]
    sent: list[dict] = []

    def _post(payload, *, op):
        sent.append(payload)
        if op == "file":
            return {"issue_key": "SUP-1", "before_routing_ids": [answer_id, "isc_elsewhere"]}
        return {"external_comment_id": f"C{len(sent)}"}

    monkeypatch.setattr(sender, "post_file", env["real_post_file"])
    monkeypatch.setattr(sender, "_post", _post)
    run_route(issue_id)
    held = sent[0]["before_routing"]
    assert held["connector"] == "Answer bot"
    assert [(c["id"], c["author_kind"], c["automated"]) for c in held["comments"]] == [
        (answer_id, "admin", True),
        (reply_id, "reporter", False),
    ]
    assert repo().get(issue_id)["external_key"] == "SUP-1"
    for pending in repo().list_pending_comments():
        sender.deliver_comment(pending)
    assert [p["comment"]["id"] for p in sent[1:]] == [reply_id]


def test_a_followup_on_a_filed_report_reaches_the_tracker_at_once_and_in_order(env, monkeypatch):
    import app.services.support_sender as sender

    env["picks"].responder_id = "support"
    fake = env["fake"]
    thread = fake.file(ANA, "Login loops")
    issue_id = thread.report_id
    run_triage(issue_id)
    sent: list[str] = []

    def _post(payload, *, op):
        sent.append(payload["comment"]["id"])
        return {"external_comment_id": f"C-{payload['comment']['id']}"}

    monkeypatch.setattr(sender, "_post", _post)
    assert (
        _answer(fake, report_id=issue_id, message_id="A1", body="Clear cookies.", verdict="solved").status_code == 200
    )
    held = _followup(fake, report_id=issue_id, message_id="F1", body="Then sign in again.")
    assert held.status_code == 201, held.text
    assert sent == [] and env["filed"] == []

    staff = env["client"].post(f"/api/issues/{issue_id}/comments", json={"body": "On it."}, headers=env["admin"])
    assert staff.status_code == 201, staff.text
    run_route(issue_id)
    assert env["filed"] == [issue_id]
    for pending in repo().list_pending_comments():
        sender.deliver_comment(pending)
    sent.clear()

    followup = _followup(fake, report_id=issue_id, message_id="F2", body="Also clear the cache.")
    assert followup.status_code == 201, followup.text
    reply = fake.send(thread, ANA, "still looping")
    assert sent == [followup.json()["comment_id"], reply["comment_id"]]


def test_answers_are_refused_late_and_from_another_connector(env):
    client, admin, fake = env["client"], env["admin"], env["fake"]
    created = client.post("/api/admin/issue-connectors", json={"name": "Help desk"}, headers=admin)
    desk = FakeConnector(client, created.json()["token"]["token"])
    thread = desk.file(ANA, "Export is empty")
    issue_id = thread.report_id
    run_triage(issue_id)

    taken = _answer(desk, thread_ref=thread.thread_ref, message_id="D1", body="Hi", verdict="solved")
    assert taken.status_code == 409 and taken.json()["detail"]["error"] == "not_held", taken.text
    assert _answer(fake, thread_ref="T404", verdict="escalate").status_code == 404
    assert _answer(fake, report_id=issue_id, verdict="solved").status_code == 400
    r = _answer(fake, report_id=issue_id, message_id="A1", body="Pick a wider date range.", verdict="solved")
    assert r.status_code == 200, r.text
    comments = [e["data"] for e in desk.poll() if e["type"] == "comment.created"]
    assert [(c["body"], c["automated"]) for c in comments] == [("Pick a wider date range.", True)]

    late_id = fake.file(ANA, "Slow dashboard").report_id
    run_triage(late_id)

    backdate_hold(late_id, "answer_by")
    overdue = _answer(fake, report_id=late_id, message_id="A9", body="Too late.", verdict="solved")
    assert overdue.status_code == 409 and overdue.json()["detail"]["outcome"] == "timed_out", overdue.text
    _time_out(late_id)
    late = _answer(fake, report_id=late_id, verdict="escalate")
    assert late.status_code == 409, late.text
    assert (late.json()["detail"]["error"], late.json()["detail"]["outcome"]) == ("not_held", "timed_out")
    assert answer_hold(late_id)["verdict"] is None


def _solved(env, issue_id: str) -> None:
    run_triage(issue_id)
    r = _answer(env["fake"], report_id=issue_id, message_id=f"A-{issue_id}", body="Refresh it.", verdict="solved")
    assert r.status_code == 200 and r.json()["report"]["status"] == "awaiting_customer", r.text


def _report(issue_id: str) -> dict:
    return repo().get(issue_id)


def test_on_agnes_surfaces_a_thanks_resolves_any_other_reply_routes_and_escalate_routes(env):
    from src.issue_answer_hold import REPLY_NOTE

    client, analyst = env["client"], auth(env["analyst_token"])
    thanked, replied, asked = (file_report(client, env["analyst_token"])["id"] for _ in range(3))
    for issue_id in (thanked, replied, asked):
        _solved(env, issue_id)

    r = client.post(f"/api/issues/{thanked}/comments", json={"body": " Thanks! "}, headers=analyst)
    assert r.status_code == 201, r.text
    report = _report(thanked)
    assert (report["status"], report["resolution_note"], report["resolved_by"]) == (
        "resolved",
        REPLY_NOTE,
        "Answer bot",
    )
    hold = answer_hold(thanked)
    assert (hold["state"], hold["outcome"]) == ("resolved", "reporter_resolved")
    from src.repositories import issue_triage_repo

    assert [m["move"] for m in issue_triage_repo().list_moves(thanked)][-1] == "resolve"
    assert needs_you(thanked) == [] and env["filed"] == []

    r = client.post(f"/api/issues/{replied}/comments", json={"body": "Thanks, but it is still blank"}, headers=analyst)
    assert r.status_code == 201, r.text
    hold = answer_hold(replied)
    assert (_report(replied)["status"], hold["state"], hold["outcome"]) == ("open", "routed", "reporter_replied")
    run_route(replied)
    assert needs_you(replied) == ["member1"]

    seen = client.get(f"/api/issues/{asked}", headers=analyst).json()["answer_hold"]
    assert seen == {
        "state": "solved",
        "can_escalate": True,
        "connector": None,
        "answer_by": None,
        "resolve_after": None,
        "outcome": None,
    }
    staff = client.get(f"/api/issues/{asked}", headers=env["admin"]).json()["answer_hold"]
    assert (staff["can_escalate"], staff["connector"]["name"]) == (False, "Answer bot") and staff["resolve_after"]
    escalated = client.post(f"/api/issues/{asked}/escalate", headers=analyst)
    assert escalated.status_code == 200 and escalated.json()["report"]["status"] == "open", escalated.text
    hold = answer_hold(asked)
    assert (hold["state"], hold["outcome"]) == ("routed", "reporter_asked")
    again = client.post(f"/api/issues/{asked}/escalate", headers=analyst)
    assert again.status_code == 409 and again.json()["detail"]["outcome"] == "reporter_asked", again.text
    assert client.post(f"/api/issues/{asked}/escalate", headers=env["admin"]).status_code == 404


@pytest.mark.parametrize("verdict", ["resolved", "escalate", "none", None])
def test_a_connector_verdict_on_a_reply_decides_a_solved_hold(env, verdict):
    from app.services.support_sender import deliver_report
    from src.issue_answer_hold import REPLY_NOTE

    fake = env["fake"]
    thread = fake.file(ANA, "Export fails")
    issue_id = thread.report_id
    _solved(env, issue_id)
    before = answer_hold(issue_id)["resolve_after"]
    fake.poll()

    body = {"thread_ref": thread.thread_ref, "message_id": "R1", "poster": ANA, "body": "ok"}
    r = fake._call("post", "/comments", json={**body, "verdict": verdict} if verdict else body)
    assert r.status_code == 201, r.text
    hold, report = answer_hold(issue_id), _report(issue_id)
    if verdict == "resolved":
        assert r.json()["verdict_applied"] == "resolved"
        assert (report["status"], hold["state"]) == ("resolved", "resolved")
        [status] = [e for e in fake.poll() if e["type"] == "status.changed"]
        assert status["data"]["note"] == REPLY_NOTE
        assert status["data"]["by"] == {"name": "Ana", "kind": "reporter", "reporter": True}
    elif verdict == "none":
        assert r.json()["verdict_applied"] == "none"
        assert (report["status"], hold["state"], hold["resolve_after"]) == ("awaiting_customer", "solved", before)
        assert deliver_report(issue_id) is False and needs_you(issue_id) == []
        assert "responder.changed" not in [e["type"] for e in fake.poll()]
    else:
        assert r.json()["verdict_applied"] == ("routed" if verdict else None)
        outcome = "reporter_asked" if verdict else "reporter_replied"
        assert (report["status"], hold["state"], hold["outcome"]) == ("open", "routed", outcome)
        assert [e["type"] for e in fake.poll()].count("responder.changed") == 1


def test_a_participants_thanks_names_the_participant_as_the_resolver(env):
    fake, client = env["fake"], env["client"]
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="part1", email="part@test.com", name="Pat")
    issue_id = fake.file(ANA, "Export fails").report_id
    _solved(env, issue_id)
    fake.poll()
    path = f"/api/issues/{issue_id}"
    added = client.post(f"{path}/participants", json={"email": "part@test.com"}, headers=env["admin"])
    assert added.status_code in (200, 201), added.text
    thanked = client.post(
        f"{path}/comments", json={"body": "Thanks!"}, headers=auth(create_access_token("part1", "part@test.com"))
    )
    assert thanked.status_code == 201 and thanked.json()["author_kind"] == "participant", thanked.text
    [status] = [e for e in fake.poll() if e["type"] == "status.changed"]
    assert status["data"]["by"] == {"name": "Pat", "kind": "participant", "reporter": False}


def test_a_participants_escalate_is_recorded_as_theirs_and_routes_like_the_reporters(env):
    from app.auth.jwt import create_access_token
    from src.repositories import issue_triage_repo, users_repo

    fake, client = env["fake"], env["client"]

    def escalate(poster: dict) -> tuple:
        thread = fake.file(ANA, "Export fails")
        _solved(env, thread.report_id)
        fake.poll()
        body = {"thread_ref": thread.thread_ref, "message_id": f"R-{poster['user_id']}", "poster": poster, "body": "ok"}
        r = fake._call("post", "/comments", json={**body, "verdict": "escalate"})
        assert r.status_code == 201 and r.json()["verdict_applied"] == "routed", r.text
        [routed] = [m for m in issue_triage_repo().list_moves(thread.report_id) if m["move"] == "answer_routed"]
        hold = answer_hold(thread.report_id)
        events = [(e["type"], e["data"].get("move"), e["data"].get("to")) for e in fake.poll()]
        return hold["outcome"], (_report(thread.report_id)["status"], hold["state"], routed["to_responder_id"], events)

    reporter, reporter_routing = escalate(ANA)
    participant, participant_routing = escalate({"user_id": "U7", "name": "Lee"})
    assert (reporter, participant) == ("reporter_asked", "participant_asked")
    assert participant_routing == reporter_routing

    users_repo().create(id="part1", email="part@test.com", name="Pat")
    issue_id = file_report(client, env["analyst_token"])["id"]
    _solved(env, issue_id)
    path = f"/api/issues/{issue_id}"
    assert client.post(f"{path}/participants", json={"email": "part@test.com"}, headers=env["admin"]).is_success
    participant_auth = auth(create_access_token("part1", "part@test.com"))
    asked = client.post(f"{path}/escalate", headers=participant_auth)
    assert asked.status_code == 200 and asked.json()["report"]["status"] == "open", asked.text
    again = client.post(f"{path}/escalate", headers=participant_auth)
    assert again.status_code == 409 and again.json()["detail"]["outcome"] == "participant_asked", again.text
    staff = client.get(path, headers=env["admin"]).json()["answer_hold"]
    assert (staff["state"], staff["outcome"]) == ("routed", "participant_asked")


def test_a_verdict_is_refused_from_a_responder_and_without_a_waiting_hold(env):
    client, admin, fake = env["client"], env["admin"], env["fake"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"match_email_domains": ["x.org"]}, headers=admin).status_code == 200
    thread = fake.file(ANA, "Report is slow")
    issue_id = thread.report_id
    run_triage(issue_id)

    def send(poster: dict, message_id: str) -> object:
        body = {"thread_ref": thread.thread_ref, "message_id": message_id, "poster": poster, "body": "thanks"}
        return fake._call("post", "/comments", json={**body, "verdict": "resolved"})

    member = {"user_id": "U9", "name": "Member", "email": "member@x.org"}
    refused = send(member, "R1")
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "verdict_not_allowed", refused.text
    answering = send(ANA, "R2")
    assert answering.status_code == 409 and answering.json()["detail"]["error"] == "verdict_not_expected"
    _time_out(issue_id)
    routed = send(ANA, "R3")
    assert routed.status_code == 409 and routed.json()["detail"]["error"] == "verdict_not_expected", routed.text
    comments = client.get(f"/api/issues/{issue_id}", headers=admin).json()["comments"]
    assert comments == []


def test_silence_resolves_a_solved_hold_and_a_later_reply_reopens_it(env):
    from app.worker.kinds_issue_triage import sweep
    from src.issue_answer_hold import SILENCE_NOTE

    fake = env["fake"]
    thread = fake.file(ANA, "Numbers off")
    issue_id = thread.report_id
    _solved(env, issue_id)
    fake.poll()
    backdate_hold(issue_id, "resolve_after")

    assert sweep({})["resolved"] == 1
    report, hold = _report(issue_id), answer_hold(issue_id)
    assert (report["status"], report["resolution_note"]) == ("resolved", SILENCE_NOTE)
    assert (hold["state"], hold["outcome"]) == ("resolved", "no_reply")
    [status] = [e for e in fake.poll() if e["type"] == "status.changed"]
    assert (status["data"]["note"], status["data"]["by"]) == (SILENCE_NOTE, None)
    assert sweep({})["resolved"] == 0

    body = {"thread_ref": thread.thread_ref, "poster": ANA, "body": "ok"}
    kept = fake._call("post", "/comments", json={**body, "message_id": "R1", "verdict": "none"})
    assert kept.status_code == 201 and kept.json()["verdict_applied"] == "none", kept.text
    assert _report(issue_id)["status"] == "resolved"

    fake.send(thread, ANA, "It broke again")
    report, hold = _report(issue_id), answer_hold(issue_id)
    assert (report["status"], report["resolved_at"], report["resolution_note"]) == ("open", None, None)
    assert (hold["state"], hold["outcome"]) == ("routed", "reopened")
    assert [e["type"] for e in fake.poll()].count("responder.changed") == 1
    run_route(issue_id)
    assert needs_you(issue_id) == ["member1"]


@pytest.mark.parametrize(
    ("answered", "resolves"),
    [
        (datetime(2026, 11, 9, 10, tzinfo=UTC), datetime(2026, 11, 18, 10, tzinfo=UTC)),
        (datetime(2026, 11, 13, 10, tzinfo=UTC), datetime(2026, 11, 24, 10, tzinfo=UTC)),
        (datetime(2026, 11, 14, 10, tzinfo=UTC), datetime(2026, 11, 24, 10, tzinfo=UTC)),
    ],
    ids=["monday", "friday", "saturday"],
)
def test_resolve_after_counts_seven_working_days(answered, resolves):
    from src.issue_answer_hold import resolve_after

    assert resolve_after(answered) == resolves


def _followup(fake: FakeConnector, **body) -> object:
    return fake._call("post", "/followups", json=body)


def test_a_followup_is_stored_like_the_answer_restarts_the_wait_and_is_not_echoed(env):
    client, fake = env["client"], env["fake"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"match_email_domains": ["test.com"]}, headers=env["admin"]).status_code == 200
    thread = fake.file({**ANA, "email": "analyst@test.com"}, "Charts are blank")
    issue_id = thread.report_id
    run_triage(issue_id)
    answer = {"thread_ref": thread.thread_ref, "message_id": "A1", "body": "Refresh the table.", "verdict": "solved"}
    assert _answer(fake, **answer).status_code == 200
    backdate_hold(issue_id, "resolve_after")
    fake.poll()
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_comments SET automated = false WHERE issue_id = :i"), {"i": issue_id})
    notified = _notified("analyst1", "issue_support_reply", issue_id)

    body = {"thread_ref": thread.thread_ref, "message_id": "F1", "body": "Then reopen the chart."}
    r = _followup(fake, **body)
    assert r.status_code == 201, r.text
    added = r.json()
    hold = answer_hold(issue_id)
    assert (hold["state"], repo().get(issue_id)["status"]) == ("solved", "awaiting_customer")
    assert hold["resolve_after"] - datetime.now(UTC) > timedelta(days=8)
    comments = client.get(f"/api/issues/{issue_id}", headers=auth(env["analyst_token"])).json()["comments"]
    assert [(c["automated"], c["author_kind"], c["author_display_name"]) for c in comments] == [
        (True, "admin", "Answer bot")
    ] * 2
    assert comments[1]["id"] == added["comment_id"]
    assert fake.poll() == [] and fake.links()["data"][0]["pending_comments"] == []
    assert _notified("analyst1", "issue_support_reply", issue_id) == notified + 1

    replay = _followup(fake, **body)
    assert replay.status_code == 200 and replay.json() == {**added, "replayed": True}, replay.text
    for taken in ({**body, "body": "Something else."}, {**body, "message_id": "A1", "body": "Refresh the table."}):
        refused = _followup(fake, **taken)
        assert refused.status_code == 409 and refused.json()["detail"]["error"] == "message_id_taken", refused.text
    assert len(client.get(f"/api/issues/{issue_id}", headers=env["admin"]).json()["comments"]) == 2


def test_a_followup_needs_an_answer_from_this_connector_and_changes_no_other_hold(env):
    from src.db_pg import get_engine
    from src.repositories.issue_triage_pg import insert_move

    client, admin, fake = env["client"], env["admin"], env["fake"]
    created = client.post("/api/admin/issue-connectors", json={"name": "Help desk"}, headers=admin)
    desk = FakeConnector(client, created.json()["token"]["token"])
    thread = desk.file(ANA, "Export is empty")
    issue_id = thread.report_id
    run_triage(issue_id)
    body = {"report_id": issue_id, "message_id": "F1", "body": "Also check the filter."}

    assert _followup(fake, **body).json()["detail"]["error"] == "not_answered"
    assert _followup(fake, **{**body, "report_id": "isr_missing"}).status_code == 404
    answered = _answer(fake, report_id=issue_id, message_id="A1", body="Widen the range.", verdict="escalate")
    assert answered.status_code == 200, answered.text
    refused = _followup(desk, thread_ref=thread.thread_ref, message_id="D1", body="Hi")
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "not_answered", refused.text
    before = answer_hold(issue_id)
    added = _followup(fake, **body)
    assert added.status_code == 201, added.text
    assert answer_hold(issue_id) == before and repo().get(issue_id)["status"] == "open"
    comments = [e["data"] for e in desk.poll() if e["type"] == "comment.created"]
    assert [(c["body"], c["automated"]) for c in comments][-1] == ("Also check the filter.", True)

    silent = fake.file(ANA, "No answer coming")
    run_triage(silent.report_id)
    assert _answer(fake, thread_ref=silent.thread_ref, verdict="escalate").status_code == 200
    after_silence = _followup(fake, thread_ref=silent.thread_ref, message_id="F2", body="Hi")
    assert after_silence.status_code == 201, after_silence.text

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET external_replies_closed = true WHERE id = :i"), {"i": issue_id})
    closed = _followup(fake, **{**body, "message_id": "F3"})
    assert closed.status_code == 409 and closed.json()["detail"]["error"] == "replies_closed", closed.text
    with get_engine().begin() as conn:
        move_id = insert_move(
            conn,
            issue_id,
            move="duplicate",
            from_responder_id=None,
            to_id="data",
            to_kind="group",
            confidence=None,
            reason=None,
            actor_id=None,
            related_issue_id=silent.report_id,
        )
        conn.execute(
            sa.text("INSERT INTO issue_duplicates (issue_id, original_id, move_id) VALUES (:i, :o, :m)"),
            {"i": issue_id, "o": silent.report_id, "m": move_id},
        )
    duplicate = _followup(fake, **{**body, "message_id": "F4"})
    assert duplicate.status_code == 409 and duplicate.json()["detail"]["error"] == "marked_duplicate", duplicate.text
    original = duplicate.json()["detail"]["original"]
    assert (original["title"], original["url"].endswith(silent.report_id)) == ("No answer coming", True)
    unseen = desk._call(
        "post", "/comments", json={"thread_ref": thread.thread_ref, "message_id": "D4", "poster": ANA, "body": "Hi"}
    )
    assert unseen.status_code == 409 and "original" not in unseen.json()["detail"], unseen.text


def test_a_duplicates_resolve_names_its_original_to_a_connector_holding_it(env):
    client, admin, fake = env["client"], env["admin"], env["fake"]
    env["picks"].responder_id = "data"
    original = fake.file(ANA, "Export is empty")
    duplicate = fake.file(ANA, "Export shows nothing")
    for thread in (original, duplicate):
        run_triage(thread.report_id)
        assert _answer(fake, thread_ref=thread.thread_ref, verdict="escalate").status_code == 200
        run_route(thread.report_id)
    fake.poll()
    version = client.get(f"/api/issues/{duplicate.report_id}", headers=admin).json()["triage"]["version"]
    body = {"of": original.report_id, "reason": "same export", "version": version}
    marked = client.post(f"/api/issues/{duplicate.report_id}/duplicate", json=body, headers=admin)
    assert marked.status_code == 200, marked.text
    (resolved,) = [e for e in fake.poll() if e["type"] == "status.changed" and e["data"]["to"] == "resolved"]
    assert resolved["data"]["duplicate_of"]["title"] == "Export is empty"
    assert resolved["data"]["duplicate_of"]["number"] == repo().get(original.report_id)["number"]


def test_followups_count_against_the_connectors_comment_cap(env):
    client, fake = env["client"], env["fake"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"comment_cap_per_min": 1}, headers=env["admin"]).status_code == 200
    issue_id = fake.file(ANA, "Login loops").report_id
    run_triage(issue_id)
    assert (
        _answer(fake, report_id=issue_id, message_id="A1", body="Clear cookies.", verdict="solved").status_code == 200
    )
    capped = _followup(fake, report_id=issue_id, message_id="F1", body="Then sign in again.")
    assert capped.status_code == 429 and capped.json()["detail"]["error"] == "rate_limited", capped.text
