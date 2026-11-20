from __future__ import annotations

import pytest

from app.api.issues import _REPLIES_CLOSED_MESSAGE
from tests.db_pg._issue_helpers import add_comment, auth, file_report, repo

SUPPORT_PUSH_SECRET = "push-secret-for-tests-" + "x" * 16
T0 = "2026-09-10T12:00:00+00:00"
T1 = "2026-09-10T12:05:00+00:00"


pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only feature")
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", SUPPORT_PUSH_SECRET)
    client = seeded_app_both["client"]
    row = file_report(client, seeded_app_both["analyst_token"])
    return seeded_app_both, client, row


def push_changes(client, changes: list[dict]):
    return client.post(
        "/api/support/changes",
        json={"contract_version": 1, "changes": changes},
        headers=auth(SUPPORT_PUSH_SECRET),
    )


def _unlink(app, client, issue_id: str):
    return client.post(
        f"/api/admin/issues/{issue_id}/unlink-external",
        json={"reason": "the ticket was filed against the wrong report"},
        headers=auth(app["admin_token"]),
    )


def _change(issue_id: str, *, updated_at: str = T0, **over) -> dict:
    return {
        "issue_id": issue_id,
        "issue_key": "EXT-9",
        "status": "resolved",
        "category": None,
        "updated_at": updated_at,
        "comments": [],
        **over,
    }


def _push(client, issue_id: str, **over):
    r = push_changes(client, [_change(issue_id, **over)])
    assert r.status_code == 200, r.text
    return r.json()


def _close(client, issue_id: str, *, updated_at: str = T0, **over) -> None:
    assert _push(client, issue_id, updated_at=updated_at, replies_closed=True, **over)["applied"] == 1


def _flag(issue_id: str) -> bool:
    return repo().get(issue_id)["external_replies_closed"]


def _upload(client, issue_id: str, comment_id: str, token: str):
    return client.post(
        f"/api/issues/{issue_id}/comments/{comment_id}/uploads?filename=a.png&media_type=image/png",
        content=b"\x89PNG not really",
        headers={**auth(token), "Content-Type": "application/octet-stream"},
    )


def _assert_replies_closed(r) -> None:
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == {"error": "replies_closed", "message": _REPLIES_CLOSED_MESSAGE}


class TestReceiver:
    def test_true_sets_the_flag_and_status_stays_as_sent(self, env):
        app, c, row = env
        _close(c, row["id"])
        detail = c.get(f"/api/issues/{row['id']}", headers=auth(app["analyst_token"])).json()
        assert detail["external_replies_closed"] is True
        assert detail["status"] == "resolved"

    @pytest.mark.parametrize("over", [{"replies_closed": False}, {}])
    def test_false_or_absent_leaves_it_clear(self, env, over):
        _, c, row = env
        _push(c, row["id"], **over)
        assert _flag(row["id"]) is False

    @pytest.mark.parametrize("over", [{"replies_closed": False}, {}])
    def test_false_or_absent_on_a_later_change_clears_it(self, env, over):
        _, c, row = env
        _close(c, row["id"])
        _push(c, row["id"], updated_at=T1, status="open", **over)
        assert _flag(row["id"]) is False

    @pytest.mark.parametrize("value", ["true", 1, 0, None, [], {}])
    def test_a_non_boolean_refuses_the_whole_batch(self, env, value):
        app, c, good = env
        bad = file_report(c, app["analyst_token"])
        r = push_changes(c, [_change(good["id"], replies_closed=True), _change(bad["id"], replies_closed=value)])
        assert r.status_code == 400 and r.json()["error"] == "invalid_payload"
        assert _flag(good["id"]) is False
        assert repo().get(good["id"])["external_updated_at"] is None


class TestFence:
    def test_a_stale_snapshot_leaves_the_flag_set(self, env):
        _, c, row = env
        _close(c, row["id"], updated_at=T1)
        assert _push(c, row["id"], status="open", replies_closed=False)["stale"] == 1
        assert _flag(row["id"]) is True

    def test_a_stale_snapshot_does_not_set_it(self, env):
        _, c, row = env
        _push(c, row["id"], updated_at=T1)
        assert _push(c, row["id"], replies_closed=True)["stale"] == 1
        assert _flag(row["id"]) is False


class TestUnlink:
    def test_unlinking_resets_the_flag_and_reopens_replies(self, env):
        app, c, row = env
        _close(c, row["id"])
        r = _unlink(app, c, row["id"])
        assert r.status_code == 200, r.text
        assert r.json()["external_replies_closed"] is False
        assert r.json()["external_key"] is None
        add_comment(c, row["id"], app["analyst_token"], "still broken")

    def test_a_flag_on_a_report_with_no_key_can_still_be_cleared(self, env):
        app, c, row = env
        _close(c, row["id"])
        repo().clear_external_link(row["id"])
        assert repo().get(row["id"])["external_key"] is None
        assert _push(c, row["id"], issue_key=None, updated_at=T1, replies_closed=True)["applied"] == 1
        r = _unlink(app, c, row["id"])
        assert r.status_code == 200, r.text
        assert _flag(row["id"]) is False


class TestRefusals:
    @pytest.mark.parametrize("who", ["analyst_token", "admin_token"])
    def test_a_comment_is_refused(self, env, who):
        app, c, row = env
        _close(c, row["id"], issue_key=None)
        r = c.post(f"/api/issues/{row['id']}/comments", json={"body": "hello?"}, headers=auth(app[who]))
        _assert_replies_closed(r)
        assert repo().list_comments(row["id"]) == []

    @pytest.mark.parametrize("who", ["analyst_token", "admin_token"])
    def test_an_upload_is_refused(self, env, who):
        app, c, row = env
        comment = add_comment(c, row["id"], app[who], "a file follows")
        _close(c, row["id"], issue_key=None)
        _assert_replies_closed(_upload(c, row["id"], comment["id"], app[who]))
        assert repo().list_comment_uploads(comment["id"]) == []

    def test_an_open_report_still_takes_both(self, env):
        app, c, row = env
        _push(c, row["id"], replies_closed=False)
        comment = add_comment(c, row["id"], app["analyst_token"], "a file follows")
        assert _upload(c, row["id"], comment["id"], app["analyst_token"]).status_code == 201

    def test_a_stranger_still_gets_404_not_409(self, env):
        app, c, _ = env
        theirs = file_report(c, app["admin_token"])
        _close(c, theirs["id"])
        r = c.post(f"/api/issues/{theirs['id']}/comments", json={"body": "hi"}, headers=auth(app["analyst_token"]))
        assert r.status_code == 404


class TestModelField:
    @pytest.mark.parametrize(
        ("path", "who"), [("/api/issues/mine", "analyst_token"), ("/api/admin/issues", "admin_token")]
    )
    def test_the_lists_carry_the_flag(self, env, path, who):
        app, c, row = env
        _close(c, row["id"])
        r = c.get(path, params={"status": "all"}, headers=auth(app[who]))
        assert r.status_code == 200, r.text
        listed = next(item for item in r.json()["data"] if item["id"] == row["id"])
        assert listed["external_replies_closed"] is True

    def test_a_new_report_carries_false(self, env):
        app, c, row = env
        detail = c.get(f"/api/issues/{row['id']}", headers=auth(app["analyst_token"])).json()
        assert detail["external_replies_closed"] is False


class TestTheRepositoryIsTheGuard:
    def test_a_comment_racing_the_close_is_refused_at_the_insert(self, env):
        from src.repositories.issue_reports_pg import IssueRepliesClosed

        _, c, row = env
        _close(c, row["id"])
        with pytest.raises(IssueRepliesClosed):
            repo().add_comment(row["id"], author_id="u", author_email=None, author_kind="reporter", body="late")
        assert repo().list_comments(row["id"]) == []

    def test_an_upload_racing_the_close_is_refused_at_the_insert(self, env):
        from src.repositories.issue_reports_pg import IssueRepliesClosed

        app, c, row = env
        comment = add_comment(c, row["id"], app["analyst_token"], "a file follows")
        _close(c, row["id"], issue_key=None)
        with pytest.raises(IssueRepliesClosed):
            repo().create_upload(
                upload_id="a" * 32,
                comment_id=comment["id"],
                issue_id=row["id"],
                filename="a.png",
                media_type="image/png",
                size_bytes=1,
                stored_path="x",
                max_uploads=5,
            )
        assert repo().list_comment_uploads(comment["id"]) == []
