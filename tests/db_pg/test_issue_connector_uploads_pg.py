from __future__ import annotations

import base64
import io
from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._issue_helpers import add_comment, auth, backdate, backdate_comment, repo

pytestmark = pytest.mark.pg_only

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
POSTER = {"user_id": "U1", "name": "Ana Outside"}
OCTETS = {"Content-Type": "application/octet-stream"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch, tmp_path):
    if state_backend != "pg":
        pytest.skip("Issue Connectors need Postgres app-state")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 0.0)
    import app.services.support_sender as sender

    sent: dict[str, list] = {"reports": [], "files": [], "comments": []}

    def _file(row, before_routing=None):
        sent["reports"].append(row)
        return sender.SendResult(external_id="SUP-7")

    def _attachment(upload):
        sent["files"].append(str(upload["id"]))
        return sender.SendResult(external_id=str(1000 + len(sent["files"])))

    def _comment(comment, attachment_ids=(), link_lines=()):
        sent["comments"].append((str(comment["id"]), list(attachment_ids)))
        return sender.SendResult(external_id=f"C{len(sent['comments'])}")

    monkeypatch.setattr(sender, "post_file", _file)
    monkeypatch.setattr(sender, "post_comment_attachment", _attachment)
    monkeypatch.setattr(sender, "post_comment", _comment)
    client = seeded_app_both["client"]
    return {
        **seeded_app_both,
        "admin": auth(seeded_app_both["admin_token"]),
        "token": _connector(client, auth(seeded_app_both["admin_token"]), "The fake connector"),
        "sent": sent,
    }


def _connector(client, admin, name):
    created = client.post("/api/admin/issue-connectors", json={"name": name}, headers=admin)
    assert created.status_code == 201, created.text
    return auth(created.json()["token"]["token"])


def _file(env, token=None, thread="T1", **extra):
    body = {"thread_ref": thread, "message_id": f"{thread}-0", "poster": POSTER, "body": "The table is empty", **extra}
    r = env["client"].post("/api/issue-connector/v1/reports", json=body, headers=token or env["token"])
    assert r.status_code == 201, r.text
    return r.json()["report"]["id"]


def _say(env, message, token=None, thread="T1", **extra):
    body = {"thread_ref": thread, "message_id": message, "poster": POSTER, "body": "Here it is", **extra}
    r = env["client"].post("/api/issue-connector/v1/comments", json=body, headers=token or env["token"])
    assert r.status_code == 201, r.text
    return r.json()["comment_id"]


def _upload(env, comment_id, data=PNG, headers=None, name="shot.png"):
    return env["client"].post(
        f"/api/issue-connector/v1/comments/{comment_id}/uploads",
        params={"filename": name, "media_type": "image/png"},
        content=data,
        headers=env["token"] | OCTETS if headers is None else headers,
    )


def _screenshot(env, report_id, data=PNG, token=None):
    return env["client"].put(
        f"/api/issue-connector/v1/reports/{report_id}/screenshot",
        content=data,
        headers=(token or env["token"]) | OCTETS,
    )


def test_a_comment_announcing_files_waits_for_them_and_goes_with_them(env):
    issue_id = _file(env)
    repo().mark_external_filed(issue_id, external_key="SUP-7")
    comment_id = _say(env, "M2", body="", attachment_count=2)
    assert env["sent"]["comments"] == []

    first = _upload(env, comment_id, name="a.png")
    assert first.status_code == 201, first.text
    assert first.json() | {"id": "x"} == {
        "id": "x",
        "comment_id": comment_id,
        "filename": "a.png",
        "media_type": "image/png",
        "size_bytes": len(PNG),
    }
    assert env["sent"]["comments"] == [], "one of two is not the set"
    assert _upload(env, comment_id, name="b.png").status_code == 201

    assert env["sent"]["comments"] == [(comment_id, ["1001", "1002"])]
    (comment,) = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"]).json()["comments"]
    assert [u["filename"] for u in comment["uploads"]] == ["a.png", "b.png"]


def test_a_comment_whose_files_never_come_goes_after_the_wait(env):
    issue_id = _file(env)
    repo().mark_external_filed(issue_id, external_key="SUP-7")
    comment_id = _say(env, "M2", attachment_count=1)
    assert env["sent"]["comments"] == []

    backdate_comment(comment_id, datetime.now(UTC) - timedelta(hours=1))
    import app.services.support_sender as sender

    assert sender.deliver_comment(repo().get_comment(comment_id)) is True
    assert env["sent"]["comments"] == [(comment_id, [])]


def test_only_the_connectors_own_comments_announcing_files_take_them(env, monkeypatch):
    import app.services.support_sender as sender

    monkeypatch.setattr(sender, "post_file", lambda row, before_routing=None: sender.SendResult())
    client = env["client"]
    issue_id = _file(env)
    own = _say(env, "M2", attachment_count=5)
    unannounced = _upload(env, _say(env, "M3"))
    assert unannounced.status_code == 409 and unannounced.json()["detail"]["error"] == "uploads_not_expected"
    by_admin = add_comment(client, issue_id, env["admin_token"])["id"]
    other = _connector(client, env["admin"], "Another connector")
    _file(env, token=other, thread="T9")
    by_other = _say(env, "M9", token=other, thread="T9")
    analyst_issue = client.post("/api/issues", json={"title": "Mine"}, headers=auth(env["analyst_token"])).json()
    by_analyst = add_comment(client, analyst_issue["id"], env["analyst_token"])["id"]

    for comment_id in (by_admin, by_other, by_analyst, "missing"):
        r = _upload(env, comment_id)
        assert r.status_code == 404 and r.json()["detail"]["error"] == "comment_not_found", r.text
    assert _upload(env, own, headers=OCTETS).status_code == 401
    assert _upload(env, own, headers=env["admin"] | OCTETS).status_code == 403
    typed = _upload(env, own, headers=env["token"] | {"Content-Type": "text/plain"})
    assert typed.status_code == 415 and typed.json()["detail"]["error"] == "unsupported_media_type", typed.text

    with monkeypatch.context() as patched:
        patched.setattr("app.api.issues._upload_cap", lambda: 10)
        big = _upload(env, own, data=b"x" * 11)
    assert big.status_code == 413 and big.json()["detail"]["error"] == "upload_too_large", big.text

    for n in range(5):
        assert _upload(env, own, name=f"{n}.png").status_code == 201
    full = _upload(env, own)
    assert full.status_code == 400 and full.json()["detail"]["error"] == "too_many_uploads", full.text
    comments = env["client"].get(f"/api/issues/{issue_id}", headers=env["admin"]).json()["comments"]
    assert [len(c["uploads"]) for c in comments if c["id"] == own] == [5]


def test_a_file_its_comments_delivery_could_not_carry_is_refused(env, monkeypatch):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    monkeypatch.setattr("app.api.issues._FENCE_PAUSE_SECONDS", 0.0)
    _file(env)
    comment_id = _say(env, "M2", attachment_count=2)
    marks = (
        ("delivery_claimed_until = current_timestamp + interval '1 minute'", "comment_sending"),
        ("delivery_claimed_until = NULL, external_error = 'refused'", "comment_refused"),
    )
    for set_clause, error in marks:
        with get_engine().begin() as conn:
            conn.execute(sa.text(f"UPDATE issue_comments SET {set_clause} WHERE id = :id"), {"id": comment_id})
        refused = _upload(env, comment_id)
        assert refused.status_code == 409 and refused.json()["detail"]["error"] == error, refused.text
    assert repo().count_uploads(comment_id) == 0


def test_the_filing_screenshot_rides_the_filing_and_the_filing_goes_on_without_it(env):
    from PIL import Image

    import app.services.support_sender as sender

    jpeg = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(jpeg, format="JPEG")
    issue_id = _file(env, expect_screenshot=True)
    assert env["sent"]["reports"] == [], "filed while the screenshot was still coming"

    other = _connector(env["client"], env["admin"], "Another connector")
    refused = _screenshot(env, issue_id, token=other)
    assert refused.status_code == 404 and refused.json()["detail"]["error"] == "unknown_report", refused.text
    not_image = _screenshot(env, issue_id, data=b"not an image")
    assert not_image.status_code == 400, not_image.text
    assert _screenshot(env, issue_id, data=jpeg.getvalue()).status_code == 204
    again = _screenshot(env, issue_id, data=b"")
    assert again.status_code == 409 and again.json()["detail"]["error"] == "screenshot_taken", again.text
    unannounced = _screenshot(env, _file(env, thread="T3"))
    assert unannounced.status_code == 409 and unannounced.json()["detail"]["error"] == "screenshot_not_expected"

    assert sender.deliver_report(issue_id) is True
    (filed,) = [r for r in env["sent"]["reports"] if r["id"] == issue_id]
    assert filed["screenshot_path"] == f"issues/{issue_id}/screenshot.png"
    stored = env["client"].get(f"/api/issues/{issue_id}/screenshot", headers=env["admin"])
    assert stored.status_code == 200 and stored.content.startswith(b"\x89PNG"), stored.status_code

    waiting = _file(env, thread="T2", expect_screenshot=True)
    assert sender.deliver_report(waiting) is False
    backdate(waiting, datetime.now(UTC) - timedelta(hours=1))
    too_late = _screenshot(env, waiting)
    assert too_late.status_code == 409 and too_late.json()["detail"]["error"] == "screenshot_too_late", too_late.text
    assert sender.deliver_report(waiting) is True
    assert env["sent"]["reports"][-1]["id"] == waiting and not env["sent"]["reports"][-1]["screenshot_path"]
    late = _screenshot(env, waiting)
    assert late.status_code == 409 and late.json()["detail"]["error"] == "already_sent", late.text
