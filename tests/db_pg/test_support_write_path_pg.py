"""The write paths hand new work to the support mirror.

Filing a report and adding a reporter comment each schedule a delivery as a
``BackgroundTasks`` job, so a report reaches support in seconds rather than
waiting up to a retry interval for the worker. The worker remains the safety
net for whatever these did not finish; both call the SAME
``support_sender.deliver_*``, so there is one code path with two triggers.

Three properties here are the reason this file exists:

* **The support send never affects the response.** The record in
  ``issue_reports`` is the source of truth; mirroring is a copy. A tracker
  that is down, slow, or misconfigured must not turn a successful report into
  an error the reporter sees, or delay the 201 they are waiting on.
* **The send happens AFTER the screenshot has had its chance to arrive.** The
  screenshot is uploaded by a SEPARATE request the client cannot start until
  the 201 is in hand, and the contract carries an attachment only on
  ``op: "file"`` — there is no "attach it later" operation. Filing before the
  wait means that report's screenshot never reaches support at all.
* **The operator webhook and the support mirror are independent.** They are
  two different consumers of one report; neither failing may cost the other.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


def _repo():
    from src.repositories import issue_reports_repo

    return issue_reports_repo()


_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())


@pytest.fixture
def sends(monkeypatch):
    """Record every wire send, and what the report looked like at that moment."""
    import app.services.support_sender as sender

    seen: dict[str, list] = {"file": [], "comment": []}

    def _f(row):
        seen["file"].append(dict(row))
        return sender.SendResult(external_id="SUP-7")

    def _c(comment):
        seen["comment"].append(dict(comment))
        return sender.SendResult(external_id="120388")

    monkeypatch.setattr(sender, "post_file", _f)
    monkeypatch.setattr(sender, "post_comment", _c)
    return seen


def _file(client, token: str, **body) -> dict:
    r = client.post("/api/issues", json={"title": "Tables render raw", **body}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


def test_filing_a_report_mirrors_it(state_backend, seeded_app_both, configured, sends):
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    assert [r["id"] for r in sends["file"]] == [row["id"]]
    assert _repo().get(row["id"])["external_key"] == "SUP-7"


def test_the_send_reads_the_row_at_send_time_not_the_creation_snapshot(
    state_backend, seeded_app_both, configured, sends, monkeypatch
):
    """The ordering this background task exists to get right.

    The screenshot arrives on a SEPARATE request the client cannot start
    until it holds the 201, and the outbound contract carries an attachment
    only on the file operation — there is no "attach it later". So a send
    built from the CREATION snapshot files every report without its
    screenshot, permanently.

    Staged rather than raced: `TestClient` drains background tasks before
    returning, so a real concurrent upload cannot be expressed here. Instead
    the screenshot is written from inside the operator webhook that runs just
    before the send — the same window a real upload lands in. A send reading
    the creation snapshot sees nothing; one reading the row at send time sees
    it.

    This does NOT exercise the bounded wait itself (no `expect_screenshot`,
    so the deadline is zero and the loop breaks on its first pass). The
    deadline path has its own test below, which is where the permanent loss
    lived.
    """
    _pg_only(state_backend)

    def _write_screenshot_during_the_wait(row, **kwargs):
        _repo().set_screenshot(row["id"], f"issues/{row['id']}/screenshot.png")
        return True

    monkeypatch.setattr("app.services.issue_notifier.issues_webhook_url", lambda: "https://ops.example.com/hook")
    monkeypatch.setattr("app.services.issue_notifier.notify_issue_filed", _write_screenshot_during_the_wait)

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    assert sends["file"], "the report was never mirrored"
    assert sends["file"][0]["screenshot_path"], "filed from the creation snapshot — the screenshot is lost for good"
    assert sends["file"][0]["id"] == row["id"]


def test_a_report_before_the_cutover_is_not_mirrored(state_backend, seeded_app_both, monkeypatch, sends):
    _pg_only(state_backend)
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setattr("app.support_config.cutover_at", lambda: None)

    _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    assert sends["file"] == []


def test_a_tracker_failure_never_reaches_the_reporter(state_backend, seeded_app_both, configured, monkeypatch):
    """The record is the source of truth; the mirror is a copy. A tracker
    having a bad day must not turn a filed report into an error."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    monkeypatch.setattr(sender, "post_file", lambda row: (_ for _ in ()).throw(RuntimeError("tracker exploded")))

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    assert _repo().get(row["id"]) is not None, "the report is still filed locally"
    assert _repo().get(row["id"])["external_key"] is None, "and still queued for the worker to retry"


def test_the_operator_webhook_still_fires_when_the_mirror_fails(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """Two independent consumers of one report; neither may cost the other."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    posted: list = []
    monkeypatch.setattr("app.services.issue_notifier.issues_webhook_url", lambda: "https://ops.example.com/hook")
    monkeypatch.setattr(
        "app.services.issue_notifier.notify_issue_filed", lambda row, **kw: posted.append(row["id"]) or True
    )
    monkeypatch.setattr(sender, "post_file", lambda row: (_ for _ in ()).throw(RuntimeError("tracker exploded")))

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    assert posted == [row["id"]]


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------


def _comment(client, issue_id: str, token: str, body: str = "more detail") -> dict:
    r = client.post(f"/api/issues/{issue_id}/comments", json={"body": body}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def test_a_reporters_comment_is_mirrored(state_backend, seeded_app_both, configured, sends):
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    cm = _comment(c, row["id"], token)

    assert [x["id"] for x in sends["comment"]] == [cm["id"]]
    assert _repo().list_comments(row["id"])[0]["external_comment_id"] == "120388"


def test_an_admins_reply_is_not_mirrored(state_backend, seeded_app_both, configured, sends):
    """Outbound attribution is built from the reporter, so an admin's words
    would go out under the reporter's name."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _comment(c, row["id"], seeded_app_both["admin_token"], "on it")

    assert sends["comment"] == []


def test_a_comment_on_an_unfiled_report_is_left_for_the_worker(state_backend, seeded_app_both, configured, monkeypatch):
    """The comment cannot land before its ticket exists, and refusing here is
    not a failure — the worker sends it once the report has filed."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    comments: list = []
    monkeypatch.setattr(sender, "post_file", lambda row: sender.SendResult())  # filing keeps failing
    monkeypatch.setattr(sender, "post_comment", lambda c: comments.append(c) or sender.SendResult(external_id="x"))

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"])

    assert comments == [], "nothing to attach it to yet"
    stored = _repo().list_comments(row["id"])[0]
    assert stored["external_comment_id"] is None and stored["external_error"] is None, "still queued"
    assert cm["id"] == stored["id"]


def test_a_comment_failure_never_reaches_the_reporter(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    monkeypatch.setattr(sender, "post_file", lambda row: sender.SendResult(external_id="SUP-7"))
    monkeypatch.setattr(sender, "post_comment", lambda c: (_ for _ in ()).throw(RuntimeError("boom")))

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    cm = _comment(c, row["id"], token)

    assert cm["id"], "the comment is stored and the reporter saw a 201"
    assert _repo().list_comments(row["id"])[0]["external_comment_id"] is None


def test_a_still_pending_screenshot_defers_the_send_instead_of_losing_it(
    state_backend, seeded_app_both, configured, sends
):
    """The bounded wait's own failure mode.

    The wait gives up after 20s so a failed capture never blocks the operator
    webhook — but filing on expiry records `external_key`, which takes the row
    out of the send queue for good, and the attachment rides the file
    operation with no "attach it later". So a reporter on a slow link would
    get a ticket with no screenshot and no way to add one.

    Deferring costs at most one retry interval; filing costs the screenshot
    permanently.
    """
    _pg_only(state_backend)
    import app.api.issues as issues_api

    # Expire the wait immediately rather than sleeping through it.
    issues_api._SCREENSHOT_WAIT_SEC = 0.0
    try:
        row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"], expect_screenshot=True)
    finally:
        issues_api._SCREENSHOT_WAIT_SEC = 20.0

    assert sends["file"] == [], "filed without the screenshot that was still coming"
    assert _repo().get(row["id"])["external_key"] is None, "must stay queued for the worker"


def test_the_support_send_survives_a_failing_operator_mirror(
    state_backend, seeded_app_both, configured, sends, monkeypatch
):
    """The direction the other test does not cover: the webhook half raising
    must not abort the task before the support send."""
    _pg_only(state_backend)

    def _boom(row, **kwargs):
        raise RuntimeError("webhook bookkeeping exploded")

    monkeypatch.setattr("app.services.issue_notifier.issues_webhook_url", lambda: "https://ops.example.com/hook")
    monkeypatch.setattr("app.services.issue_notifier.notify_issue_filed", _boom)

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    assert [r["id"] for r in sends["file"]] == [row["id"]]


def test_a_second_comment_does_not_overtake_an_unsent_first(state_backend, seeded_app_both, configured, monkeypatch):
    """Nothing reorders a tracker thread after the fact, and each immediate
    send is its own background task — so without a guard, two follow-ups
    posted seconds apart race and support reads them backwards."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    sent: list = []
    monkeypatch.setattr(sender, "post_file", lambda row: sender.SendResult(external_id="SUP-7"))
    # The first comment's send fails transiently, so it stays unsent.
    monkeypatch.setattr(sender, "post_comment", lambda c: sender.SendResult())

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    first = _comment(c, row["id"], token, "first")

    monkeypatch.setattr(sender, "post_comment", lambda cm: sent.append(cm["id"]) or sender.SendResult(external_id="x"))
    _comment(c, row["id"], token, "second")

    assert sent == [], "the second must not reach support before the first"
    assert _repo().list_comments(row["id"])[0]["id"] == first["id"]
