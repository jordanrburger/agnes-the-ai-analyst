from __future__ import annotations

import pytest

SECRET = "push-secret-for-tests-" + "x" * 16
T0 = "2026-09-10T12:00:00+00:00"
T1 = "2026-09-10T12:05:00+00:00"
T2 = "2026-09-10T12:10:00+00:00"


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


def _change(env, *, comments: list[dict], status: str = "open", updated_at: str = T0) -> dict:
    return {
        "issue_id": env["report"]["id"],
        "issue_key": "EXT-1",
        "status": status,
        "category": "Technical issues",
        "updated_at": updated_at,
        "comments": comments,
    }


def _push_changes(env, changes: list[dict]):
    return env["c"].post(
        "/api/support/changes",
        json={"contract_version": 1, "changes": changes},
        headers={"Authorization": f"Bearer {SECRET}"},
    )


def _push(env, **change):
    return _push_changes(env, [_change(env, **change)])


def _inbox(env, who: str = "analyst") -> list[dict]:
    r = env["c"].get("/api/notifications", headers=env[who])
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["kind"] == "issue_support_reply"]


def test_a_support_reply_lands_in_the_reporters_inbox(env):
    assert _push(env, comments=[_comment("100")]).status_code == 200

    [item] = _inbox(env)
    report = env["report"]
    assert item["title"] == "Support replied on EXT-1 “Tables render raw”"
    assert item["url"] == f"/me/issues?report={report['id']}"
    assert item["target_type"] == "issue_report"
    assert item["target_id"] == report["id"]
    assert item["reason"] == "You reported this issue"
    assert item["read_at"] is None
    assert "hidden text" not in (item["title"] + (item["body"] or ""))


def test_waiting_for_the_reporter_says_so(env):
    assert _push(env, comments=[_comment("100")], status="awaiting_customer").status_code == 200

    [item] = _inbox(env)
    assert item["title"] == "Support is waiting for your reply on EXT-1 “Tables render raw”"


def test_the_reporters_own_reply_from_the_tracker_notifies_nobody(env):
    assert _push(env, comments=[_comment("100", author_kind="reporter")]).status_code == 200

    assert _inbox(env) == []


def test_a_status_change_without_a_comment_notifies_nobody(env):
    assert _push(env, comments=[], status="awaiting_customer").status_code == 200

    assert _inbox(env) == []


def test_only_the_reporter_is_told(env):
    assert _push(env, comments=[_comment("100")]).status_code == 200

    assert _inbox(env, "admin") == []


def test_a_re_pushed_snapshot_does_not_notify_twice(env):
    assert _push(env, comments=[_comment("100")], updated_at=T0).status_code == 200
    assert _push(env, comments=[_comment("100")], updated_at=T1).status_code == 200

    assert len(_inbox(env)) == 1


def test_a_stale_snapshot_does_not_notify(env):
    assert _push(env, comments=[], updated_at=T1).status_code == 200
    assert _push(env, comments=[_comment("100")], updated_at=T0).status_code == 200

    assert _inbox(env) == []


def test_several_replies_in_one_push_are_one_item_and_a_later_reply_another(env):
    assert _push(env, comments=[_comment("100"), _comment("101", created_at=T1)], updated_at=T1).status_code == 200
    assert len(_inbox(env)) == 1

    later = [_comment("100"), _comment("101", created_at=T1), _comment("102", created_at=T2)]
    assert _push(env, comments=later, updated_at=T2).status_code == 200
    assert len(_inbox(env)) == 2


def test_a_failing_notification_never_fails_the_push(env, monkeypatch):
    import app.services.issue_reply_notify as notify

    def boom():
        raise RuntimeError("repo down")

    monkeypatch.setattr(notify, "issue_reports_repo", boom)

    r = _push(env, comments=[_comment("100")])
    assert r.status_code == 200 and r.json()["comments_added"] == 1
    assert _inbox(env) == []


def test_one_ticket_twice_in_a_batch_is_one_item_titled_by_the_later_change(env):
    first = _change(env, comments=[_comment("100")], status="open", updated_at=T0)
    second = _change(
        env, comments=[_comment("100"), _comment("101", created_at=T1)], status="awaiting_customer", updated_at=T1
    )
    assert _push_changes(env, [first, second]).status_code == 200

    [item] = _inbox(env)
    assert item["title"].startswith("Support is waiting for your reply on ")


def _report(**over) -> dict:
    return {"id": "iss_1", "number": 7, "title": "Tables render raw", "external_key": "AGNES-8", **over}


def test_the_headline_follows_the_pushed_status_not_the_stored_one():
    from app.services.issue_reply_notify import reply_payload

    payload = reply_payload(_report(status="resolved"), status="awaiting_customer", external_comment_id="100")
    assert payload["title"] == "Support is waiting for your reply on AGNES-8 “Tables render raw”"
    assert payload["event_key"] == "issue_comment:iss_1:100"


def test_a_report_without_a_ticket_key_is_named_by_its_number():
    from app.services.issue_reply_notify import reply_payload

    payload = reply_payload(_report(external_key=None), status="open", external_comment_id="100")
    assert payload["title"] == "Support replied on #7 “Tables render raw”"


def test_a_long_title_is_cut_inside_its_quotes():
    from app.notifications import INBOX_TITLE_MAX
    from app.services.issue_reply_notify import reply_payload

    title = reply_payload(_report(title="word " * 80), status="open", external_comment_id="100")["title"]
    assert len(title) <= INBOX_TITLE_MAX
    assert title.endswith("\u2026”")
