from __future__ import annotations

import pytest

SECRET = "push-secret-for-tests-" + "x" * 16
T0 = "2026-09-10T12:00:00+00:00"
T1 = "2026-09-10T12:05:00+00:00"
T2 = "2026-09-10T12:10:00+00:00"


PG_ONLY = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


@pytest.fixture(autouse=True)
def _push_secret(monkeypatch):
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", SECRET)


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("The notification inbox and issue reports are Postgres-only")
    c = seeded_app_both["client"]
    analyst = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    admin = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    r = c.post("/api/issues", json={"title": "Tables render raw"}, headers=analyst)
    assert r.status_code == 201, r.text
    return {"c": c, "analyst": analyst, "admin": admin, "report": r.json()}


def _comment(comment_id: str, author_kind: str = "admin", created_at: str = T0) -> dict:
    return {"id": comment_id, "body": "hidden text", "author_kind": author_kind, "created_at": created_at}


def _change(
    env, *, comments: list[dict], status: str = "open", updated_at: str = T0, replies_closed: bool = False
) -> dict:
    return {
        "issue_id": env["report"]["id"],
        "issue_key": "EXT-1",
        "status": status,
        "category": "Technical issues",
        "updated_at": updated_at,
        "comments": comments,
        "replies_closed": replies_closed,
    }


def _push_changes(env, changes: list[dict]):
    return env["c"].post(
        "/api/support/changes",
        json={"contract_version": 1, "changes": changes},
        headers={"Authorization": f"Bearer {SECRET}"},
    )


def _push(env, **change):
    return _push_changes(env, [_change(env, **change)])


def _line(transition: str) -> str:
    from app.services.issue_reply_notify import TRANSITION_EVENTS
    from src.notification_wording import row_body

    return row_body(TRANSITION_EVENTS[transition], "EXT-1")


def _inbox(env, who: str = "analyst") -> list[dict]:
    r = env["c"].get("/api/notifications", headers=env[who])
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["kind"] in ("issue_support_reply", "issue_awaiting_reply")]


@PG_ONLY
def test_a_support_reply_lands_in_the_reporters_inbox(env):
    assert _push(env, comments=[_comment("100")]).status_code == 200

    [item] = _inbox(env)
    report = env["report"]
    assert item["title"] == "Tables render raw"
    assert item["body"] == "Support replied · EXT-1"
    assert item["url"] == f"/me/issues?report={report['id']}"
    assert item["target_type"] == "issue_report"
    assert item["target_id"] == report["id"]
    assert item["reason"] == "You reported this issue"
    assert item["read_at"] is None
    assert "hidden text" not in (item["title"] + (item["body"] or ""))


@PG_ONLY
def test_a_participant_gets_what_the_reporter_gets(env, monkeypatch):
    from app import switches
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "issue_participants" or real(name))
    users_repo().create(id="colleague1", email="colleague@test.com", name="Colleague")
    colleague = {"Authorization": f"Bearer {create_access_token('colleague1', 'colleague@test.com')}"}
    report = env["report"]
    r = env["c"].post(
        f"/api/issues/{report['id']}/participants", json={"email": "colleague@test.com"}, headers=env["analyst"]
    )
    assert r.status_code == 200, r.text
    assert _push(env, comments=[_comment("100")], status="resolved").status_code == 200

    items = env["c"].get("/api/notifications", headers=colleague).json()["items"]
    shared = [i for i in items if i["kind"] == "issue_participant"]
    assert {i["body"] for i in shared} == {f"You were added to this report · #{report['number']}", _line("resolved")}
    assert {i["url"] for i in shared} == {f"/me/issues?scope=shared&report={report['id']}"}
    assert {i["reason"] for i in shared} == {"You take part in this report"}
    assert [i["body"] for i in _inbox(env)] == [_line("resolved")]


@PG_ONLY
def test_waiting_for_the_reporter_says_so(env):
    assert _push(env, comments=[_comment("100")], status="awaiting_customer").status_code == 200

    [item] = _inbox(env)
    assert item["title"] == "Tables render raw"
    assert item["body"] == "Waiting for your reply · EXT-1"
    assert (item["kind"], item["needs_you"]) == ("issue_awaiting_reply", True)

    assert _push(env, comments=[], status="open", updated_at=T1).status_code == 200
    [item] = _inbox(env)
    assert (item["needs_you"], item["resolution"]) == (False, "No longer waiting")


@PG_ONLY
def test_the_reporters_own_reply_from_the_tracker_notifies_nobody(env):
    assert _push(env, comments=[_comment("100", author_kind="reporter")]).status_code == 200

    assert _inbox(env) == []


@PG_ONLY
def test_a_status_change_without_a_comment_tells_the_reporter(env):
    assert _push(env, comments=[], status="awaiting_customer").status_code == 200

    [item] = _inbox(env)
    assert item["body"] == _line("awaiting_customer")
    assert item["url"] == f"/me/issues?report={env['report']['id']}"


@PG_ONLY
def test_a_silent_resolution_tells_the_reporter_once_and_a_reopen_tells_nobody(env):
    assert _push(env, comments=[], status="resolved", updated_at=T0).status_code == 200
    assert _push(env, comments=[], status="resolved", updated_at=T1).status_code == 200
    assert [i["body"] for i in _inbox(env)] == [_line("resolved")]

    assert _push(env, comments=[], status="open", updated_at=T2).status_code == 200
    assert len(_inbox(env)) == 1

    assert _push(env, comments=[], status="resolved", updated_at="2026-09-10T12:15:00+00:00").status_code == 200
    assert [i["body"] for i in _inbox(env)] == [_line("resolved")] * 2


@PG_ONLY
@pytest.mark.parametrize("follow_up", [False, True])
def test_a_reply_that_resolves_and_closes_the_report_is_one_replies_closed_item(env, monkeypatch, follow_up):
    from app import switches
    from app.services.issue_reply_notify import FOLLOW_UP_EVENT
    from src.notification_wording import row_body

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: follow_up if name == "issue_reply_follow_up" else real(name)
    )
    assert _push(env, comments=[_comment("100")], status="resolved", replies_closed=True).status_code == 200

    closed = row_body(FOLLOW_UP_EVENT, "EXT-1") if follow_up else _line("replies_closed")
    assert [i["body"] for i in _inbox(env)] == [closed]


@PG_ONLY
def test_only_the_reporter_is_told(env):
    assert _push(env, comments=[_comment("100")]).status_code == 200

    assert _inbox(env, "admin") == []


@PG_ONLY
def test_a_re_pushed_snapshot_does_not_notify_twice(env):
    assert _push(env, comments=[_comment("100")], updated_at=T0).status_code == 200
    assert _push(env, comments=[_comment("100")], updated_at=T1).status_code == 200

    assert len(_inbox(env)) == 1


@PG_ONLY
def test_a_stale_snapshot_does_not_notify(env):
    assert _push(env, comments=[], updated_at=T1).status_code == 200
    assert _push(env, comments=[_comment("100")], updated_at=T0).status_code == 200

    assert _inbox(env) == []


@PG_ONLY
def test_several_replies_in_one_push_are_one_item_and_a_later_reply_another(env):
    assert _push(env, comments=[_comment("100"), _comment("101", created_at=T1)], updated_at=T1).status_code == 200
    assert len(_inbox(env)) == 1

    later = [_comment("100"), _comment("101", created_at=T1), _comment("102", created_at=T2)]
    assert _push(env, comments=later, updated_at=T2).status_code == 200
    assert len(_inbox(env)) == 2


@PG_ONLY
def test_a_failing_notification_never_fails_the_push(env, monkeypatch):
    import app.services.issue_reply_notify as notify

    def boom():
        raise RuntimeError("repo down")

    monkeypatch.setattr(notify, "issue_reports_repo", boom)

    r = _push(env, comments=[_comment("100")])
    assert r.status_code == 200 and r.json()["comments_added"] == 1
    assert _inbox(env) == []


@PG_ONLY
def test_one_ticket_twice_in_a_batch_is_one_item_titled_by_the_stored_status(env):
    first = _change(env, comments=[_comment("100")], status="open", updated_at=T0)
    second = _change(
        env, comments=[_comment("100"), _comment("101", created_at=T1)], status="awaiting_customer", updated_at=T1
    )
    assert _push_changes(env, [first, second]).status_code == 200

    [item] = _inbox(env)
    assert item["body"].startswith("Waiting for your reply")


def _report(**over) -> dict:
    return {"id": "iss_1", "number": 7, "title": "Tables render raw", "external_key": "AGNES-8", **over}


def test_a_long_title_is_cut_to_the_title_limit():
    from app.notifications import INBOX_TITLE_MAX
    from app.services.issue_reply_notify import reply_payload

    title = reply_payload(_report(title="word " * 80), external_comment_id="100")["title"]
    assert len(title) <= INBOX_TITLE_MAX
    assert title.endswith("\u2026")
