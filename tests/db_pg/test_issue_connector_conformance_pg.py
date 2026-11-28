from __future__ import annotations

from datetime import UTC, datetime

import pytest
import yaml

from tests.db_pg._issue_helpers import (
    TRACKER,
    Picks,
    add_comment,
    answer_hold,
    auth,
    backdate_hold,
    file_report,
    needs_you,
    run_route,
    run_triage,
)
from tests.issue_connector.fake_connector import ANSWER, FakeConnector

pytestmark = pytest.mark.pg_only

ANA = {"user_id": "U1", "name": "Ana"}
BOT = {"user_id": "UB", "name": "The fake connector"}
MEMBER = {"user_id": "UM", "name": "Member", "email": "member@test.com"}


def _features(tmp_path, monkeypatch, **flags: bool) -> None:
    from app import instance_config

    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"features": flags}))
    monkeypatch.setattr(instance_config, "_instance_config", None)


@pytest.fixture
def env(seeded_app_both, tmp_path, monkeypatch):
    s = seeded_app_both
    client, admin = s["client"], auth(s["admin_token"])
    body = {"name": "The fake connector", "opens_threads": True, "match_email_domains": ["test.com"]}
    created = client.post("/api/admin/issue-connectors", json=body, headers=admin)
    assert created.status_code == 201, created.text
    return {
        **s,
        "admin": admin,
        "connector": created.json()["connector"],
        "fake": FakeConnector(client, created.json()["token"]["token"]),
        "flags": lambda **f: _features(tmp_path, monkeypatch, **f),
    }


def _comment(env, issue_id: str, body: str, as_: str = "analyst_token") -> None:
    add_comment(env["client"], issue_id, env[as_], body)


def _file_in_agnes(env, title: str) -> str:
    return str(file_report(env["client"], env["analyst_token"], title=title)["id"])


def _tracker_push(issue_id: str, *, status: str = "open", comments: tuple[str, ...] = ()) -> None:
    from src.repositories import issue_reports_repo

    now = datetime.now(UTC)
    issue_reports_repo().apply_external_change(
        issue_id,
        status=status,
        external_key="SUP-1",
        external_category="Bug",
        external_updated_at=now,
        comments=[
            {"id": f"c{i}", "author_kind": "support", "author_display_name": "Sam", "body": b, "created_at": now}
            for i, b in enumerate(comments)
        ],
    )


def _agnes_comments(env, issue_id: str) -> list[str]:
    r = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"])
    assert r.status_code == 200, r.text
    return [c["body"] for c in r.json()["comments"]]


def test_a_thread_files_talks_both_ways_hears_the_tracker_and_drops_its_echo(env):
    fake = env["fake"]
    thread = fake.file(ANA, "The table is empty")
    first = fake.send(thread, ANA, "Since this morning")
    assert first["replayed"] is False and first["comment_id"]
    _comment(env, thread.report_id, "Looking into it", as_="admin_token")
    _tracker_push(thread.report_id, comments=("Fixed upstream",))

    events = fake.poll()
    assert [e["type"] for e in events] == ["comment.created", "comment.created"]
    assert fake.bodies(thread) == ["The table is empty", "Since this morning", "Looking into it", "Fixed upstream"]
    assert [m.author for m in thread.messages[2:]] == ["Admin", "Sam"]

    posted = thread.messages[2]
    assert fake.send(thread, BOT, posted.body, posted.message_id)["echo"] is True
    replay = fake.send(thread, ANA, "Since this morning", thread.messages[1].message_id)
    assert replay["replayed"] is True and replay["comment_id"] == first["comment_id"]
    assert _agnes_comments(env, thread.report_id) == ["Since this morning", "Looking into it", "Fixed upstream"]
    assert fake.poll() == []


def test_a_thread_request_brings_its_comments_and_survives_an_expired_cursor(env):
    fake, client = env["fake"], env["client"]
    charts = _file_in_agnes(env, "Charts blank")
    _comment(env, charts, "Still blank")
    (request,) = fake.poll()
    assert request["type"] == "thread.requested" and request["thread_ref"] is None
    mirror = fake.thread_for(charts)
    assert fake.bodies(mirror) == ["Charts blank", "Still blank"]
    assert mirror.messages[0].author == "Analyst"
    _comment(env, charts, "Any news")
    fake.poll()
    assert fake.bodies(mirror) == ["Charts blank", "Still blank", "Any news"]

    resynced = client.post(f"/api/admin/issue-connectors/{env['connector']['id']}/resync", headers=env["admin"])
    assert resynced.status_code == 200, resynced.text
    _comment(env, charts, "Hello?")
    login = _file_in_agnes(env, "Login slow")
    _comment(env, login, "Since noon")
    assert fake.poll() == [] and fake.resyncs == 1
    assert fake.bodies(mirror) == ["Charts blank", "Still blank", "Any news", "Hello?"]
    opened = fake.thread_for(login)
    assert fake.bodies(opened) == ["Login slow", "Since noon"] and opened.status == "open"

    links = fake.links()
    assert links["thread_requests"] == [] and sorted(link["report"]["id"] for link in links["data"]) == sorted(
        [charts, login]
    )
    assert all(link["pending_comments"] == [] for link in links["data"])
    assert fake.poll() == []
    echo = fake.send(opened, BOT, "Since noon", opened.messages[1].message_id)
    assert echo["echo"] is True
    _comment(env, login, "Still slow")
    (event,) = fake.poll()
    assert event["thread_ref"] == opened.thread_ref and fake.bodies(opened)[-1] == "Still slow"
    assert _agnes_comments(env, login) == ["Since noon", "Still slow"]


def _responders_on(env, monkeypatch, *, answer_first: bool = False, sensitive: bool = False) -> Picks:
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    def group(name: str, user_id: str) -> str:
        created = user_groups_repo().create(name=name, description="t", created_by="test")
        user_group_members_repo().add_member(user_id, created["id"], source="admin", added_by="test")
        return str(created["id"])

    users_repo().create(id="member1", email="member@test.com", name="Member")
    users_repo().create(id="coord1", email="coord@x.org", name="Coordinator")
    env["flags"](issue_triage=True)
    picks = Picks()
    monkeypatch.setattr("connectors.llm.create_extractor_from_env_or_config", lambda *_a, **_kw: picks)
    monkeypatch.setattr("src.issue_triage._extractor_cache", None)
    data = {"id": "data", "name": "Data team", "description": "Numbers.", "kind": "group", "sensitive": sensitive}
    rubric = {
        "responders": [{**data, "group_id": group("data-team", "member1")}, TRACKER],
        "coordinators_group_id": group("coordinators", "coord1"),
        "enabled": True,
    }
    client, admin = env["client"], env["admin"]
    r = client.put("/api/admin/issue-triage/rubric", json=rubric, headers=admin)
    assert r.status_code == 200, r.text
    if answer_first:
        path = f"/api/admin/issue-connectors/{env['connector']['id']}"
        r = client.patch(path, json={"answers_first": True}, headers=admin)
        assert r.status_code == 200 and r.json()["answers_first"] is True, r.text
    return picks


def test_a_tracker_held_resolve_is_refused_and_the_tracker_sets_the_status(env, monkeypatch):
    _responders_on(env, monkeypatch)
    fake = env["fake"]
    thread = fake.file(ANA, "The export fails")
    run_triage(thread.report_id)
    assert [e["type"] for e in fake.poll()] == ["responder.changed"]
    assert fake.bodies(thread)[-1] == "Responder: Data team"
    _tracker_push(thread.report_id)

    held = fake.resolve(thread, MEMBER)
    assert held.status_code == 409 and held.json()["detail"]["error"] == "externally_managed", held.text
    assert fake.poll() == [] and thread.status == "open"

    _tracker_push(thread.report_id, status="resolved")
    (event,) = fake.poll()
    assert event["type"] == "status.changed" and event["data"]["from"] == "open"
    assert thread.status == "resolved" and fake.bodies(thread)[-1] == "Status: resolved"


def _types(events: list[dict]) -> list[str]:
    return [e["type"] for e in events]


def _drain(fake) -> list[dict]:
    events: list[dict] = []
    while batch := fake.poll():
        events += batch
    return events


def _answered_solved(env, monkeypatch, *titles: str, by_report: bool = False, restarted: bool = False):
    _responders_on(env, monkeypatch, answer_first=True)
    fake = env["fake"]
    fake.verdict, fake.by_report = "solved", by_report
    threads = [fake.file(ANA, title) for title in titles]
    for thread in threads:
        assert run_triage(thread.report_id)["held"] is True
    if restarted:
        fake.threads.clear()
        path = f"/api/admin/issue-connectors/{env['connector']['id']}/resync"
        assert env["client"].post(path, headers=env["admin"]).status_code == 200
        assert fake.poll() == [] and fake.resyncs == 1
        threads = [fake.thread_for(thread.report_id) for thread in threads]
        assert _types(_drain(fake)) == ["status.changed"] * len(threads)
    else:
        expected = ["answer.requested"] * len(threads) + ["status.changed"] * len(threads)
        assert sorted(_types(_drain(fake))) == expected
    for thread in threads:
        assert fake.answers[thread.report_id]["report"]["status"] == "awaiting_customer"
        assert thread.status == "awaiting_customer" and answer_hold(thread.report_id)["state"] == "solved"
        assert fake.bodies(thread)[-2:] == [ANSWER, "Status: awaiting_customer"]
    return threads


def test_connector_verdicts_keep_resolve_and_reopen_an_answered_report(env, monkeypatch):
    from src.issue_answer_hold import REPLY_NOTE

    fake = env["fake"]
    (thread,) = _answered_solved(env, monkeypatch, "The export fails")
    issue_id = thread.report_id
    before = answer_hold(issue_id)["resolve_after"]

    assert fake.send(thread, ANA, "Let me try", verdict="none")["verdict_applied"] == "none"
    hold = answer_hold(issue_id)
    assert (hold["state"], hold["resolve_after"]) == ("solved", before)
    assert fake.poll() == [] and not [b for b in fake.bodies(thread) if b.startswith("Responder:")]

    assert fake.send(thread, ANA, "That fixed it", verdict="resolved")["verdict_applied"] == "resolved"
    assert _types(fake.poll()) == ["status.changed"]
    assert thread.status == "resolved" and fake.bodies(thread)[-1] == f"Status: resolved ({REPLY_NOTE})"

    assert fake.send(thread, ANA, "It broke again")["verdict_applied"] is None
    assert _types(fake.poll()).count("responder.changed") == 1 and thread.status == "open"
    hold = answer_hold(issue_id)
    assert (hold["state"], hold["outcome"]) == ("routed", "reopened")
    run_route(issue_id)
    assert needs_you(issue_id) == ["member1"]


def test_a_reply_without_a_verdict_follows_the_thanks_list(env, monkeypatch):
    from src.issue_answer_hold import REPLY_NOTE

    fake = env["fake"]
    thanked, replied = _answered_solved(env, monkeypatch, "Charts blank", "Login slow")

    fake.send(thanked, ANA, "Thanks!")
    fake.send(replied, ANA, "Still blank after a refresh")
    events = fake.poll()

    assert thanked.status == "resolved" and fake.bodies(thanked)[-1] == f"Status: resolved ({REPLY_NOTE})"
    assert [e["thread_ref"] for e in events if e["type"] == "responder.changed"] == [replied.thread_ref]
    assert replied.status == "open" and answer_hold(replied.report_id)["outcome"] == "reporter_replied"
    run_route(replied.report_id)
    assert needs_you(thanked.report_id) == [] and needs_you(replied.report_id) == ["member1"]


def test_an_agnes_report_held_for_a_connector_that_is_down_times_out_to_the_tracker(env, monkeypatch):
    import json

    import httpx

    import app.services.support_sender as sender
    from app.worker.kinds_issue_triage import time_out

    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-01-01T00:00:00+00:00")
    filed: list[str] = []

    def tracker(request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content)
        assert sent["op"] == "file", sent["op"]
        filed.append(sent["issue"]["id"])
        return httpx.Response(200, json={"issue_key": "SUP-1"})

    monkeypatch.setattr(sender, "_client", lambda: httpx.Client(transport=httpx.MockTransport(tracker)))
    _responders_on(env, monkeypatch, answer_first=True).responder_id = "support"
    issue_id = _file_in_agnes(env, "Agnes shows a 500")
    assert run_triage(issue_id) == {"state": "decided", "responder_id": "support", "held": True}

    backdate_hold(issue_id, "answer_by")
    assert time_out({"issue_id": issue_id}) == {"timed_out": True}
    run_route(issue_id)
    assert filed == [issue_id]
    hold = answer_hold(issue_id)
    assert (hold["state"], hold["outcome"]) == ("routed", "timed_out")

    fake = env["fake"]
    fake.verdict = "solved"
    assert _types(fake.poll()) == ["thread.requested"]
    assert fake.answers == {} and fake.links()["answer_requests"] == []
    assert fake.thread_for(issue_id).responder == "Support"


def test_a_sensitive_responder_gets_its_report_without_an_answer_request(env, monkeypatch):
    _responders_on(env, monkeypatch, answer_first=True, sensitive=True)
    fake = env["fake"]
    fake.verdict = "solved"
    thread = fake.file(ANA, "Salary numbers are wrong")

    assert run_triage(thread.report_id) == {"state": "decided", "responder_id": "data"}
    assert _types(fake.poll()) == ["responder.changed"] and fake.answers == {}
    assert fake.bodies(thread)[-1] == "Responder: Data team" and needs_you(thread.report_id) == ["member1"]


def test_silence_resolves_an_answered_report_and_an_escalate_verdict_reopens_it(env, monkeypatch):
    from app.worker.kinds_issue_triage import sweep
    from src.issue_answer_hold import SILENCE_NOTE

    fake = env["fake"]
    (thread,) = _answered_solved(env, monkeypatch, "Numbers off", restarted=True)
    issue_id = thread.report_id
    backdate_hold(issue_id, "resolve_after")

    assert sweep({})["resolved"] == 1
    assert _types(fake.poll()) == ["status.changed"]
    assert fake.bodies(thread)[-1] == f"Status: resolved ({SILENCE_NOTE})"

    assert fake.send(thread, ANA, "ok", verdict="none")["verdict_applied"] == "none"
    assert fake.poll() == [] and thread.status == "resolved"

    assert fake.send(thread, ANA, "I need a person", verdict="escalate")["verdict_applied"] == "reopened"
    assert _types(fake.poll()).count("responder.changed") == 1 and thread.status == "open"
    run_route(issue_id)
    assert needs_you(issue_id) == ["member1"]


def _people(responder: dict) -> list[str]:
    assert responder["people_more"] is False, responder
    return [person["email"] for person in responder["people"]]


def test_a_connector_that_shares_people_is_told_each_group_responders_people(env, monkeypatch):
    from app.worker.kinds_issue_triage import time_out
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    _responders_on(env, monkeypatch, answer_first=True)
    data_team = str(user_groups_repo().get_by_name("data-team")["id"])
    users_repo().create(id="gone1", email="gone@test.com", name="Gone")
    users_repo().update("gone1", active=False)
    users_repo().create_service_account(id="bot1", email="bot@agents.test", name="Bot")
    for user_id in ("analyst1", "gone1", "bot1"):
        user_group_members_repo().add_member(user_id, data_team, source="admin", added_by="test")
    client, fake = env["client"], env["fake"]
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    shared = client.patch(path, json={"shares_people": True}, headers=env["admin"])
    assert shared.status_code == 200 and shared.json()["shares_people"] is True, shared.text

    issue_id = _file_in_agnes(env, "Charts blank")
    assert run_triage(issue_id)["held"] is True
    links = fake.links()
    (answer,) = links["answer_requests"]
    assert _people(answer["data"]["responder"]) == ["member@test.com"]
    (request,) = links["thread_requests"]
    ack = {"event_id": request["event_id"], "message_id": "R1", "thread_ref": "T9"}
    acked = fake._call("post", "/acks", json={"acks": [ack]})
    assert acked.status_code == 200, acked.text
    (link,) = acked.json()["links"]
    assert link["responder"] is None and _people(link["answer"]["responder"]) == ["member@test.com"]
    assert _people(fake.links()["data"][0]["answer"]["responder"]) == ["member@test.com"]

    users_repo().create(id="late1", email="late@test.com", name="Late")
    user_group_members_repo().add_member("late1", data_team, source="admin", added_by="test")
    backdate_hold(issue_id, "answer_by")
    assert time_out({"issue_id": issue_id}) == {"timed_out": True}
    events = fake._call("get", "/feed", params={"cursor": fake.cursor}).json()["events"]
    (changed,) = [e for e in events if e["type"] == "responder.changed"]
    assert changed["data"]["responder"]["people"] == [
        {"name": "Late", "email": "late@test.com"},
        {"name": "Member", "email": "member@test.com"},
    ]
    assert _people(fake.links()["data"][0]["responder"]) == ["late@test.com", "member@test.com"]


def test_a_connector_that_shares_people_is_told_the_reporters_email(env, monkeypatch):
    from src.repositories import users_repo

    _responders_on(env, monkeypatch, answer_first=True)
    client, fake = env["client"], env["fake"]
    in_agnes = _file_in_agnes(env, "Charts blank")
    external = fake.file(ANA, "Login slow").report_id
    for issue_id in (in_agnes, external):
        assert run_triage(issue_id)["held"] is True

    def served(shares_people: bool) -> list[tuple[str, str, str | None]]:
        path = f"/api/admin/issue-connectors/{env['connector']['id']}"
        assert client.patch(path, json={"shares_people": shares_people}, headers=env["admin"]).status_code == 200
        events = fake._call("get", "/feed", params={"cursor": fake.cursor}).json()["events"]
        links = fake.links()
        listed = [("thread.requested", r) for r in links["thread_requests"]]
        listed += [("answer.requested", r) for r in links["answer_requests"]]
        listed += [(e["type"], e) for e in events if e["type"] in ("thread.requested", "answer.requested")]
        return sorted((kind, r["report"]["id"], r["data"]["reporter"].get("email")) for kind, r in listed)

    def expected(email: str | None) -> list[tuple[str, str, str | None]]:
        return sorted(
            [("thread.requested", in_agnes, email), ("answer.requested", in_agnes, email)] * 2
            + [("answer.requested", external, None)] * 2
        )

    assert served(False) == expected(None)
    assert served(True) == expected("analyst@test.com")
    users_repo().update("analyst1", email="analyst.new@test.com")
    assert served(True) == expected("analyst.new@test.com")


def test_shared_people_keep_the_reporter_only_when_alone_and_stop_at_twenty(env, monkeypatch):
    from src.repositories import issue_connectors_repo, user_group_members_repo, user_groups_repo, users_repo
    from src.repositories.issue_triage_pg import insert_move

    _responders_on(env, monkeypatch)
    groups, members = user_groups_repo(), user_group_members_repo()
    data_team = str(groups.get_by_name("data-team")["id"])
    solo = str(groups.create(name="solo", description="t", created_by="test")["id"])
    members.add_member("analyst1", solo, source="admin", added_by="test")
    members.add_member("analyst1", data_team, source="admin", added_by="test")
    for n in range(20):
        users_repo().create(id=f"p{n:02}", email=f"p{n:02}@test.com", name=f"Person {n:02}")
        members.add_member(f"p{n:02}", data_team, source="admin", added_by="test")
    rubric = {
        "responders": [
            {"id": "data", "name": "Data team", "description": "Numbers.", "kind": "group", "group_id": data_team},
            {"id": "solo", "name": "Solo", "description": "Alone.", "kind": "group", "group_id": solo},
            TRACKER,
        ],
        "coordinators_group_id": str(groups.get_by_name("coordinators")["id"]),
        "enabled": True,
    }
    client, admin, fake = env["client"], env["admin"], env["fake"]
    assert client.put("/api/admin/issue-triage/rubric", json=rubric, headers=admin).status_code == 200
    path = f"/api/admin/issue-connectors/{env['connector']['id']}"
    assert client.patch(path, json={"shares_people": True}, headers=admin).status_code == 200
    issue_id = _file_in_agnes(env, "Charts blank")
    (request,) = fake.links()["thread_requests"]
    ack = {"event_id": request["event_id"], "message_id": "R1", "thread_ref": "T9"}
    assert fake._call("post", "/acks", json={"acks": [ack]}).status_code == 200
    with issue_connectors_repo().engine.begin() as conn:
        for to_id, to_kind in (("data", "group"), ("solo", "group"), ("support", "support_tracker")):
            insert_move(
                conn,
                issue_id,
                move="reassign",
                from_responder_id=None,
                to_id=to_id,
                to_kind=to_kind,
                confidence=None,
                reason="moved",
                actor_id="admin1",
            )
    events = fake._call("get", "/feed", params={"cursor": fake.cursor}).json()["events"]
    data, alone, tracker = [e["data"]["responder"] for e in events if e["type"] == "responder.changed"]
    assert data["people_more"] is True and len(data["people"]) == 20
    assert [p["name"] for p in data["people"][:2]] == ["Member", "Person 00"]
    assert data["people"][-1]["name"] == "Person 18"
    assert _people(alone) == ["analyst@test.com"]
    assert tracker == {"id": "support", "name": "Support", "kind": "support_tracker"}
