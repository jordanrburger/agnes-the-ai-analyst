from __future__ import annotations

import pytest

from tests.db_pg._issue_helpers import add_comment, auth, file_report, repo

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    from app import switches
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    real = switches.switch_value
    flags = {"issue_participants": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    users_repo().create(id="colleague1", email="colleague@test.com", name="Colleague")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    return {
        **seeded_app_both,
        "flags": flags,
        "colleague": create_access_token("colleague1", "colleague@test.com"),
        "stranger": create_access_token("stranger1", "stranger@test.com"),
    }


def _invite(env, issue_id: str, token: str, email: str):
    return env["client"].post(f"/api/issues/{issue_id}/participants", json={"email": email}, headers=auth(token))


def _remove(env, issue_id: str, token: str, who: str):
    return env["client"].delete(f"/api/issues/{issue_id}/participants/{who}", headers=auth(token))


def _get(env, path: str, token: str):
    return env["client"].get(path, headers=auth(token))


def test_a_participant_reads_and_replies_as_the_reporter_does_until_they_leave(env):
    report = file_report(env["client"], env["analyst_token"])
    issue = f"/api/issues/{report['id']}"
    assert _get(env, issue, env["colleague"]).status_code == 404

    env["flags"]["issue_participants"] = False
    assert _invite(env, report["id"], env["analyst_token"], "colleague@test.com").status_code == 404
    env["flags"]["issue_participants"] = True

    added = _invite(env, report["id"], env["analyst_token"], "Colleague@Test.com")
    assert added.status_code == 200, added.text
    assert added.json()["added"] is True
    assert added.json()["participant"]["user_id"] == "colleague1"

    detail = _get(env, issue, env["colleague"])
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["triage"] is None and body["participant_history"] is None
    assert body["participants"]["can_invite"] is False
    assert [(p["user_id"], p["you"]) for p in body["participants"]["people"]] == [("colleague1", True)]
    assert _get(env, issue, env["stranger"]).status_code == 404

    shared = _get(env, "/api/issues/shared", env["colleague"]).json()
    assert [r["id"] for r in shared["data"]] == [report["id"]]
    assert _get(env, "/api/issues/mine", env["colleague"]).json()["data"] == []

    comment = add_comment(env["client"], report["id"], env["colleague"], "same here")
    assert comment["author_kind"] == "participant"
    assert comment["id"] not in {c["id"] for c in repo().list_pending_comments()}
    assert add_comment(env["client"], report["id"], env["admin_token"])["author_kind"] == "admin"

    assert _invite(env, report["id"], env["colleague"], "stranger@test.com").status_code == 403
    assert _invite(env, report["id"], env["stranger"], "stranger@test.com").status_code == 404
    reporter_view = _get(env, issue, env["analyst_token"]).json()
    assert reporter_view["participants"]["can_invite"] is True
    assert reporter_view["participant_history"] is None

    env["flags"]["issue_participants"] = False
    assert _get(env, issue, env["colleague"]).status_code == 404
    env["flags"]["issue_participants"] = True

    assert _remove(env, report["id"], env["colleague"], "me").status_code == 204
    assert _get(env, issue, env["colleague"]).status_code == 404
    assert _remove(env, report["id"], env["colleague"], "me").status_code == 404

    history = _get(env, issue, env["admin_token"]).json()["participant_history"]
    assert [(h["event"], h["user_id"], h["actor_id"]) for h in history] == [
        ("added", "colleague1", "analyst1"),
        ("left", "colleague1", "colleague1"),
    ]


def test_an_invite_refuses_who_cannot_take_part_and_the_twenty_first(env):
    from src.repositories import users_repo

    report = file_report(env["client"], env["analyst_token"])
    rid = report["id"]
    assert _invite(env, rid, env["analyst_token"], "nobody@test.com").json()["detail"]["error"] == (
        "participant_user_not_found"
    )
    assert _invite(env, rid, env["admin_token"], "analyst@test.com").json()["detail"]["error"] == (
        "participant_is_reporter"
    )
    assert _invite(env, rid, env["analyst_token"], "colleague@test.com").json()["added"] is True
    again = _invite(env, rid, env["admin_token"], "colleague@test.com")
    assert again.status_code == 200 and again.json()["added"] is False

    for n in range(19):
        users_repo().create(id=f"crowd{n}", email=f"crowd{n}@test.com", name=f"Crowd {n}")
        assert _invite(env, rid, env["analyst_token"], f"crowd{n}@test.com").status_code == 200
    full = _invite(env, rid, env["analyst_token"], "stranger@test.com")
    assert full.status_code == 409 and full.json()["detail"]["error"] == "participants_full"

    assert _remove(env, rid, env["colleague"], "crowd0").status_code == 403
    assert _remove(env, rid, env["analyst_token"], "crowd0@test.com").status_code == 204
    assert _invite(env, rid, env["analyst_token"], "stranger@test.com").status_code == 200
    events = [h["event"] for h in _get(env, f"/api/issues/{rid}", env["admin_token"]).json()["participant_history"]]
    assert events.count("added") == 21 and events.count("removed") == 1


def test_the_picker_finds_people_with_artifacts_off_for_who_may_add(env, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    report = file_report(env["client"], env["analyst_token"])
    search = f"/api/issues/{report['id']}/participant-search?q=COLL"
    assert _get(env, "/api/artifacts/people?q=coll", env["analyst_token"]).status_code == 404

    found = _get(env, search, env["analyst_token"])
    assert found.status_code == 200, found.text
    assert found.json()["data"] == [{"user_id": "colleague1", "email": "colleague@test.com", "name": "Colleague"}]
    assert _get(env, f"/api/issues/{report['id']}/participant-search?q=c", env["analyst_token"]).status_code == 422
    by_admin = _get(env, f"/api/issues/{report['id']}/participant-search?q=test.com", env["admin_token"]).json()
    assert {p["user_id"] for p in by_admin["data"]} == {"colleague1", "stranger1"}

    assert _invite(env, report["id"], env["analyst_token"], "colleague@test.com").status_code == 200
    denied = _get(env, search, env["colleague"])
    assert denied.status_code == 403 and denied.json()["detail"]["error"] == "cannot_add_participants"
    assert _get(env, search, env["stranger"]).status_code == 404

    env["flags"]["issue_participants"] = False
    off = _get(env, search, env["analyst_token"])
    assert off.status_code == 404 and off.json()["detail"]["error"] == "not_found"


SECRET = "push-secret-for-tests-" + "x" * 16


@pytest.fixture
def wired(env, monkeypatch):
    from datetime import UTC, datetime, timedelta

    import app.services.support_sender as sender

    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", SECRET)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    sent: list[dict] = []

    def _post(payload, *, op):
        if op == "file":
            return sender.SendResult(attempted=False)
        sent.append(payload)
        if op == "participant":
            person = payload["participant"]
            outcome = "added" if payload["action"] == "add" else "removed"
            return {"ok": True, "outcome": outcome, "external_participant_id": "acc-" + person["email"].split("@")[0]}
        if op == "comment":
            return {"ok": True, "external_comment_id": str(len(sent))}
        raise AssertionError(op)

    monkeypatch.setattr(sender, "_post", _post)
    return {**env, "sent": sent}


def _push(env, issue_id: str, at: str, **change):
    body = {"issue_id": issue_id, "issue_key": "EXT-1", "status": "open", "updated_at": at, "comments": [], **change}
    r = env["client"].post(
        "/api/support/changes", json={"contract_version": 1, "changes": [body]}, headers=auth(SECRET)
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_participant_changes_and_replies_reach_the_ticket_once_it_exists(wired):
    from app.services.support_sender import send_pending_participants

    report = file_report(wired["client"], wired["analyst_token"])
    rid = report["id"]
    assert _invite(wired, rid, wired["analyst_token"], "stranger@test.com").status_code == 200
    assert _remove(wired, rid, wired["analyst_token"], "stranger1").status_code == 204
    assert _invite(wired, rid, wired["analyst_token"], "colleague@test.com").status_code == 200
    assert wired["sent"] == []

    _push(wired, rid, "2026-10-31T09:00:00Z")
    assert send_pending_participants() == 1
    reply = add_comment(wired["client"], rid, wired["colleague"], "same here")
    assert _remove(wired, rid, wired["analyst_token"], "colleague1").status_code == 204

    people = [(p["action"], p["participant"]) for p in wired["sent"] if p["op"] == "participant"]
    assert people == [
        ("add", {"email": "colleague@test.com", "display_name": "Colleague"}),
        (
            "remove",
            {"email": "colleague@test.com", "display_name": "Colleague", "external_participant_id": "acc-colleague"},
        ),
    ]
    [comment] = [p["comment"] for p in wired["sent"] if p["op"] == "comment"]
    assert (comment["id"], comment["author_kind"], comment["author_display_name"]) == (
        reply["id"],
        "participant",
        "Colleague",
    )
    assert repo().list_pending_participant_sends() == []


def test_a_removal_while_the_ticket_is_released_waits_for_the_relink(wired):
    import sqlalchemy as sa

    from app.services.support_sender import send_pending_participants
    from src.db_pg import get_engine

    rid = file_report(wired["client"], wired["analyst_token"])["id"]
    _push(wired, rid, "2026-10-31T09:00:00Z")
    assert _invite(wired, rid, wired["analyst_token"], "colleague@test.com").status_code == 200
    assert send_pending_participants() == 0 and len(wired["sent"]) == 1
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_reports SET external_key = NULL WHERE id = :id"), {"id": rid})
    assert _remove(wired, rid, wired["analyst_token"], "colleague1").status_code == 204
    assert len(wired["sent"]) == 1
    _push(wired, rid, "2026-10-31T10:00:00Z")
    assert send_pending_participants() == 1
    assert [p["action"] for p in wired["sent"] if p["op"] == "participant"] == ["add", "remove"]

    assert _invite(wired, rid, wired["analyst_token"], "stranger@test.com").status_code == 200
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE issue_participant_sends SET outcome = 'no_account' WHERE user_id = 'stranger1'"))
        conn.execute(
            sa.text("UPDATE issue_participants SET external_participant_id = NULL WHERE user_id = 'stranger1'")
        )
        conn.execute(sa.text("UPDATE issue_reports SET external_key = NULL WHERE id = :id"), {"id": rid})
    assert _remove(wired, rid, wired["analyst_token"], "stranger1").status_code == 204
    with get_engine().connect() as conn:
        removes = conn.execute(
            sa.text("SELECT count(*) FROM issue_participant_sends WHERE user_id = 'stranger1' AND action = 'remove'")
        ).scalar()
    assert removes == 0


def test_the_tickets_participants_join_and_leave_and_strangers_are_named_back(wired):
    report = file_report(wired["client"], wired["analyst_token"])
    rid = report["id"]
    wired["flags"]["issue_participants"] = False
    off = _push(wired, rid, "2026-10-31T08:30:00Z", participants=[{"id": "acc-c", "email": "colleague@test.com"}])
    assert "skipped_participants" not in off and repo().list_participants(rid) == []
    wired["flags"]["issue_participants"] = True
    listed = [
        {"id": "acc-x", "email": "x@elsewhere.com", "display_name": "X"},
        {"id": "acc-c", "email": "Colleague@test.com", "display_name": "C"},
    ]
    synced = {
        "id": "900",
        "body": "me too",
        "author_kind": "participant",
        "author_display_name": "Dana Elsewhere",
        "created_at": "2026-10-31T09:00:00Z",
    }
    answer = _push(
        wired, rid, "2026-10-31T09:00:00Z", status="awaiting_customer", participants=listed, comments=[synced]
    )
    assert answer["skipped_participants"] == [{"index": 0, "email": "x@elsewhere.com", "reason": "not_a_user"}]
    assert [(p["user_id"], p["source"]) for p in repo().list_participants(rid)] == [("colleague1", "support_tracker")]
    staff_view = _get(wired, f"/api/issues/{rid}", wired["admin_token"])
    assert staff_view.status_code == 200, staff_view.text
    assert [h["event"] for h in staff_view.json()["participant_history"]] == ["skipped", "added"]
    inbox = wired["client"].get("/api/notifications", headers=auth(wired["colleague"])).json()["items"]
    assert sorted(i["kind"] for i in inbox) == ["issue_awaiting_reply", "issue_participant"]
    assert repo().list_pending_participant_sends() == []
    thread = _get(wired, f"/api/issues/{rid}", wired["colleague"]).json()["comments"]
    assert [(c["author_kind"], c["author_display_name"]) for c in thread] == [("participant", "Dana Elsewhere")]

    from app.services.issue_reply_notify import notify_participants_joined

    notify_participants_joined([(rid, "stranger1")])
    stranger_inbox = wired["client"].get("/api/notifications", headers=auth(wired["stranger"])).json()["items"]
    assert stranger_inbox == []
    stale = _push(wired, rid, "2026-10-31T08:00:00Z", participants=listed[:1])
    assert stale["stale"] == 1 and stale["skipped_participants"][0]["reason"] == "not_a_user"
    _push(wired, rid, "2026-10-31T10:00:00Z", participants=listed[:1])
    assert repo().list_participants(rid) == []
    history = [(h["event"], h["email"], h["source"]) for h in repo().participant_history(rid)]
    assert history == [
        ("skipped", "x@elsewhere.com", "support_tracker"),
        ("added", "colleague@test.com", "support_tracker"),
        ("removed", "colleague@test.com", "support_tracker"),
    ]
