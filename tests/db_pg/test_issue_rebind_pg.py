from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._issue_helpers import add_comment, auth, file_report, repo

SUPPORT_PUSH_SECRET = "push-secret-for-tests-" + "x" * 16
T0 = "2026-09-10T12:00:00+00:00"

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", SUPPORT_PUSH_SECRET)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    import app.services.support_sender as sender

    def _no_wire(*_a, **_kw):
        raise AssertionError("a test reached the real HTTP layer")

    monkeypatch.setattr(sender, "_post", _no_wire)
    from app import switches

    real = switches.switch_value
    flags = {"issue_reply_follow_up": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
    client = seeded_app_both["client"]
    seeded_app_both = {**seeded_app_both, "flags": flags}
    row = file_report(client, seeded_app_both["analyst_token"])
    return seeded_app_both, client, row


def _close(client, issue_id: str) -> None:
    r = client.post(
        "/api/support/changes",
        json={
            "contract_version": 1,
            "changes": [
                {
                    "issue_id": issue_id,
                    "issue_key": "EXT-9",
                    "status": "resolved",
                    "category": None,
                    "updated_at": T0,
                    "comments": [],
                    "replies_closed": True,
                }
            ],
        },
        headers=auth(SUPPORT_PUSH_SECRET),
    )
    assert r.status_code == 200, r.text
    assert r.json()["applied"] == 1


def _wire(monkeypatch, *, rebind, comment_id: str = "120388"):
    import app.services.support_sender as sender

    calls: list[tuple[str, dict]] = []

    def _post(payload, *, op):
        calls.append((op, {**payload, "key_at_send": repo().get(payload["issue_id"])["external_key"]}))
        if op == "rebind":
            return rebind if isinstance(rebind, sender.SendResult) else {"ok": True, "issue_key": rebind}
        if op == "comment":
            return {"ok": True, "external_comment_id": comment_id}
        if op == "comment_attachment":
            return {"ok": True, "external_attachment_id": "10001"}
        raise AssertionError(op)

    monkeypatch.setattr(sender, "_post", _post)
    return calls


class TestTheGuardedWrite:
    def test_it_moves_the_key_keeps_the_old_one_and_reopens(self, env):
        _, c, row = env
        _close(c, row["id"])
        assert repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-42") is True
        stored = repo().get(row["id"])
        assert stored["external_key"] == "EXT-42"
        assert stored["external_key_history"] == ["EXT-9"]
        assert stored["external_replies_closed"] is False
        assert stored["status"] == "open"
        assert stored["resolved_at"] is None

    def test_the_second_sender_is_a_no_op(self, env):
        _, c, row = env
        _close(c, row["id"])
        assert repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-42") is True
        assert repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-42") is False
        assert repo().get(row["id"])["external_key_history"] == ["EXT-9"]

    def test_a_key_that_already_moved_is_left_alone(self, env):
        _, c, row = env
        _close(c, row["id"])
        assert repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-42") is True
        assert repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-77") is False
        stored = repo().get(row["id"])
        assert stored["external_key"] == "EXT-42"
        assert stored["external_key_history"] == ["EXT-9"]

    def test_the_same_key_back_only_clears_the_flag(self, env):
        _, c, row = env
        _close(c, row["id"])
        assert repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-9") is True
        stored = repo().get(row["id"])
        assert stored["external_key"] == "EXT-9"
        assert stored["external_key_history"] == []
        assert stored["external_replies_closed"] is False
        assert stored["status"] == "resolved"


class TestRepliesAreTaken:
    @pytest.mark.parametrize("who", ["analyst_token", "admin_token"])
    def test_a_comment_and_an_upload_are_stored(self, env, who):
        app, c, row = env
        _close(c, row["id"])
        comment = add_comment(c, row["id"], app[who], "still broken")
        r = c.post(
            f"/api/issues/{row['id']}/comments/{comment['id']}/uploads?filename=a.png&media_type=image/png",
            content=b"\x89PNG not really",
            headers={**auth(app[who]), "Content-Type": "application/octet-stream"},
        )
        assert r.status_code == 201, r.text
        assert [cm["id"] for cm in repo().list_comments(row["id"])] == [comment["id"]]

    def test_a_system_writer_is_still_refused_at_the_insert(self, env):
        from src.repositories.issue_reports_pg import IssueRepliesClosed

        _, c, row = env
        _close(c, row["id"])
        with pytest.raises(IssueRepliesClosed):
            repo().add_comment(row["id"], author_id="u", author_email=None, author_kind="reporter", body="evidence")
        assert repo().list_comments(row["id"]) == []

    def test_a_report_closed_without_a_key_still_refuses(self, env):
        app, c, row = env
        _close(c, row["id"])
        repo().clear_external_link(row["id"])
        r = c.post(
            "/api/support/changes",
            json={
                "contract_version": 1,
                "changes": [
                    {
                        "issue_id": row["id"],
                        "issue_key": None,
                        "status": "resolved",
                        "category": None,
                        "updated_at": "2026-09-10T12:05:00+00:00",
                        "comments": [],
                        "replies_closed": True,
                    }
                ],
            },
            headers=auth(SUPPORT_PUSH_SECRET),
        )
        assert r.status_code == 200, r.text
        r = c.post(f"/api/issues/{row['id']}/comments", json={"body": "hi"}, headers=auth(app["analyst_token"]))
        assert r.status_code == 409, r.text
        detail = c.get(f"/api/issues/{row['id']}", headers=auth(app["analyst_token"])).json()
        assert detail["replies_open"] is False

    def test_with_the_switch_off_a_closed_report_refuses(self, env):
        app, c, row = env
        app["flags"]["issue_reply_follow_up"] = False
        _close(c, row["id"])
        r = c.post(f"/api/issues/{row['id']}/comments", json={"body": "hi"}, headers=auth(app["analyst_token"]))
        assert r.status_code == 409, r.text
        detail = c.get(f"/api/issues/{row['id']}", headers=auth(app["analyst_token"])).json()
        assert detail["replies_open"] is False


class TestTheSender:
    def test_a_reply_is_delivered_to_the_new_ticket_after_the_rebind(self, env, monkeypatch):
        import app.services.support_sender as sender

        app, c, row = env
        _close(c, row["id"])
        comment = add_comment(c, row["id"], app["analyst_token"], "still broken")
        calls = _wire(monkeypatch, rebind="EXT-42")

        assert sender.deliver_comment(repo().get_comment(comment["id"])) is True

        assert [op for op, _ in calls] == ["rebind", "comment"]
        assert {k: calls[0][1][k] for k in ("contract_version", "op", "issue_id", "from_key", "issue_number")} == {
            "contract_version": 1,
            "op": "rebind",
            "issue_id": row["id"],
            "from_key": "EXT-9",
            "issue_number": row["number"],
        }
        assert calls[1][1]["key_at_send"] == "EXT-42"
        assert repo().list_comments(row["id"])[0]["external_comment_id"] == "120388"
        stored = repo().get(row["id"])
        assert (stored["external_key"], stored["external_key_history"]) == ("EXT-42", ["EXT-9"])

    def test_a_retryable_refusal_leaves_the_reply_queued(self, env, monkeypatch):
        import app.services.support_sender as sender

        app, c, row = env
        _close(c, row["id"])
        comment = add_comment(c, row["id"], app["admin_token"], "anyone?")
        calls = _wire(monkeypatch, rebind=sender.SendResult())

        assert sender.deliver_comment(repo().get_comment(comment["id"])) is False

        assert [op for op, _ in calls] == ["rebind"]
        stored = repo().list_comments(row["id"])[0]
        assert stored["external_comment_id"] is None and stored["external_error"] is None
        assert stored["external_attempts"] == 1
        report = repo().get(row["id"])
        assert (report["external_key"], report["external_replies_closed"]) == ("EXT-9", True)

    def test_a_permanent_refusal_is_stamped_on_the_reply(self, env, monkeypatch):
        import app.services.support_sender as sender

        app, c, row = env
        _close(c, row["id"])
        comment = add_comment(c, row["id"], app["analyst_token"], "anyone?")
        _wire(monkeypatch, rebind=sender.SendResult(permanent_error="400 invalid_payload from support intake"))

        assert sender.deliver_comment(repo().get_comment(comment["id"])) is False

        stored = repo().list_comments(row["id"])[0]
        assert stored["external_comment_id"] is None
        assert "invalid_payload" in stored["external_error"]
        assert repo().get(row["id"])["external_key"] == "EXT-9"

    def test_an_answer_naming_the_same_ticket_clears_the_flag_and_delivers_there(self, env, monkeypatch):
        import app.services.support_sender as sender

        app, c, row = env
        _close(c, row["id"])
        comment = add_comment(c, row["id"], app["analyst_token"], "still broken")
        calls = _wire(monkeypatch, rebind="EXT-9")

        assert sender.deliver_comment(repo().get_comment(comment["id"])) is True

        assert calls[1][1]["key_at_send"] == "EXT-9"
        stored = repo().get(row["id"])
        assert (stored["external_key"], stored["external_replies_closed"]) == ("EXT-9", False)
        assert stored["external_key_history"] == []

    def test_the_upload_queue_waits_for_the_rebind(self, env, monkeypatch):
        import app.services.support_sender as sender

        app, c, row = env
        _close(c, row["id"])
        comment = add_comment(c, row["id"], app["analyst_token"], "see file")
        r = c.post(
            f"/api/issues/{row['id']}/comments/{comment['id']}/uploads?filename=a.png&media_type=image/png",
            content=b"\x89PNG not really",
            headers={**auth(app["analyst_token"]), "Content-Type": "application/octet-stream"},
        )
        assert r.status_code == 201, r.text
        assert repo().list_pending_uploads(replies_on_closed=True) == []
        calls = _wire(monkeypatch, rebind="EXT-42")

        assert sender.deliver_comment(repo().get_comment(comment["id"])) is True

        assert [op for op, _ in calls] == ["rebind", "comment_attachment", "comment"]
        assert calls[1][1]["key_at_send"] == "EXT-42"

    def test_with_the_switch_off_a_queued_reply_goes_to_the_closed_ticket(self, env, monkeypatch):
        import app.services.support_sender as sender

        app, c, row = env
        comment = add_comment(c, row["id"], app["analyst_token"], "sent before the close")
        _close(c, row["id"])
        app["flags"]["issue_reply_follow_up"] = False
        calls = _wire(monkeypatch, rebind="EXT-42")

        assert sender.deliver_comment(repo().get_comment(comment["id"])) is True

        assert [op for op, _ in calls] == ["comment"]
        assert calls[0][1]["key_at_send"] == "EXT-9"


class TestTheHistoryIsShown:
    @pytest.mark.parametrize(
        ("path", "who"),
        [
            ("/api/issues/{id}", "analyst_token"),
            ("/api/admin/issues", "admin_token"),
            ("/api/issues/mine", "analyst_token"),
        ],
    )
    def test_it_rides_the_detail_and_the_lists(self, env, path, who):
        app, c, row = env
        _close(c, row["id"])
        repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-42")
        r = c.get(path.format(id=row["id"]), params={"status": "all"}, headers=auth(app[who]))
        assert r.status_code == 200, r.text
        body = r.json()
        item = body if "data" not in body else next(i for i in body["data"] if i["id"] == row["id"])
        assert item["external_key"] == "EXT-42"
        assert item["external_key_history"] == ["EXT-9"]

    def test_unlinking_clears_it(self, env):
        _, c, row = env
        _close(c, row["id"])
        repo().rebind_external_key(row["id"], from_key="EXT-9", to_key="EXT-42")
        repo().clear_external_link(row["id"])
        assert repo().get(row["id"])["external_key_history"] == []
