"""Delivery: what gets sent, what gets recorded, and what is refused.

``tests/test_support_sender.py`` covers the wire and the failure
classification with no database. This covers the layer that reads a row,
calls that one, and records the outcome — the layer BOTH triggers share, so
its preconditions are what stop the write path and the retry worker from
disagreeing about whether something was already sent.

The re-checks here are not belt-and-braces. The two callers hold
different-aged facts: the write path's background task runs after its own
response and can be beaten to the row by a worker tick, and the worker's queue
read is already a moment old by the time delivery runs. A send decided from
stale state is a duplicate ticket, which the reporter sees as a second email.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._issue_helpers import add_comment as _comment
from tests.db_pg._issue_helpers import file_report as _file
from tests.db_pg._issue_helpers import make_due as _make_due
from tests.db_pg._issue_helpers import repo as _repo

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


@pytest.fixture
def configured(monkeypatch):
    """A fully configured outbound mirror, with the cutover in the past.

    **The wire is severed here, not only in the tests that stub it.** Filing a
    report now schedules a real delivery from the write path, and several
    tests below call `_file(...)` BEFORE installing their own stub — so
    without this the 201's background task would run the real `_post`,
    resolve `intake.example.com` for real, and on a resolver that parks
    NXDOMAIN at an address (`tests/conftest.py` documents that hazard) open a
    TLS connection to a stranger and hand it `Authorization: Bearer ssss…`.
    A test suite must not be able to leak a credential to whoever happens to
    answer DNS.
    """
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    import app.services.support_sender as sender

    def _no_wire(*_a, **_kw):
        raise AssertionError("a test reached the real HTTP layer; stub post_file/post_comment")

    monkeypatch.setattr(sender, "_post", _no_wire)


def _stub(monkeypatch, *, file_result=None, comment_result=None):
    """Replace the HTTP layer; count how many times it was reached."""
    import app.services.support_sender as sender

    calls = {"file": 0, "comment": 0}

    def _f(row):
        calls["file"] += 1
        return file_result if file_result is not None else sender.SendResult(external_id="SUP-7")

    def _c(comment, **_kw):
        calls["comment"] += 1
        return comment_result if comment_result is not None else sender.SendResult(external_id="120388")

    monkeypatch.setattr(sender, "post_file", _f)
    monkeypatch.setattr(sender, "post_comment", _c)
    return calls


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------


def test_a_report_is_filed_and_the_key_recorded(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    _stub(monkeypatch)

    assert sender.deliver_report(row["id"]) is True
    assert _repo().get(row["id"])["external_key"] == "SUP-7"


def test_filing_twice_sends_once(state_backend, seeded_app_both, configured, monkeypatch):
    """Idempotent because both triggers can reach the same row: the write
    path's background task and a worker tick that got there first."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    calls = _stub(monkeypatch)

    assert sender.deliver_report(row["id"]) is True
    assert sender.deliver_report(row["id"]) is True

    assert calls["file"] == 1, "a second delivery must not raise a second ticket"


def test_a_report_before_the_cutover_is_never_sent(state_backend, seeded_app_both, configured, monkeypatch):
    """The write path does not go through `list_pending_reports`, so this
    check is the only thing between a misconfigured instance and mailing
    every historical reporter."""
    _pg_only(state_backend)
    import sqlalchemy as sa

    import app.services.support_sender as sender
    from src.db_pg import get_engine

    # Takes `configured` (which severs the wire) and overrides only the
    # cutover. Setting the three vars inline instead missed that severing —
    # and since the row is backdated only AFTER filing, the write path passed
    # the cutover check and posted for real, which is the one credential-
    # egress path the fixture exists to prevent.
    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", datetime.now(UTC).isoformat())
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET created_at = :t WHERE id = :id"),
            {"t": datetime(2020, 1, 1, tzinfo=UTC), "id": row["id"]},
        )
    calls = _stub(monkeypatch)

    assert sender.deliver_report(row["id"]) is False
    assert calls["file"] == 0, "no request at all for a pre-cutover report"


def test_nothing_is_sent_with_no_cutover_configured(state_backend, seeded_app_both, configured, monkeypatch):
    """Unset means mirror nothing, and an unparseable value reads as unset —
    so a typo in the operator's config is silence, not a backfill."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    monkeypatch.delenv("AGNES_SUPPORT_CUTOVER_AT", raising=False)
    monkeypatch.setattr("app.support_config.cutover_at", lambda: None)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    calls = _stub(monkeypatch)

    assert sender.deliver_report(row["id"]) is False
    assert calls["file"] == 0


def test_a_permanent_failure_is_recorded_and_stops_retrying(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    _stub(monkeypatch, file_result=sender.SendResult(permanent_error="400 from support intake"))

    assert sender.deliver_report(row["id"]) is False

    stored = _repo().get(row["id"])
    assert stored["external_error"] == "400 from support intake"
    assert stored["external_key"] is None
    since = datetime.now(UTC) - timedelta(days=7)
    assert row["id"] not in [r["id"] for r in _repo().list_pending_reports(cutover_at=since, limit=50)]


def test_a_transient_failure_writes_no_marker_and_backs_off(state_backend, seeded_app_both, configured, monkeypatch):
    """The other half of the asymmetry: an auth failure or a 503 must not
    stamp the row, or the queue drains itself into errors on one bad
    afternoon.

    It does record the ATTEMPT, which is a different thing from a delivery
    marker. Neither `external_key` nor `external_error` is written, so the
    report is still queued and still deliverable — it just stops being first
    in an ordered, LIMITed window, which is what keeps a report nobody can
    deliver from occupying every future batch and starving the newer ones.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    _stub(monkeypatch, file_result=sender.SendResult())

    assert sender.deliver_report(row["id"]) is False

    stored = _repo().get(row["id"])
    assert stored["external_error"] is None and stored["external_key"] is None, "a transient failure must not stamp"
    assert stored["external_attempts"] == 1
    assert stored["next_attempt_at"] > datetime.now(UTC), "it must yield its place in the window"

    since = datetime.now(UTC) - timedelta(days=7)
    pending = [r["id"] for r in _repo().list_pending_reports(cutover_at=since, limit=50)]
    assert row["id"] not in pending, "not due yet"

    # Still queued, not stranded: once the backoff elapses it comes straight
    # back. This is the assertion that tells a deferral from a silent drop.
    _make_due(row["id"])
    assert row["id"] in [r["id"] for r in _repo().list_pending_reports(cutover_at=since, limit=50)]


def test_a_transient_failure_schedules_one_early_retry(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import sqlalchemy as sa

    import app.services.support_sender as sender
    from src.db_pg import get_engine
    from src.repositories import jobs_repo

    with get_engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM jobs WHERE idempotency_key = :k"), {"k": sender.RETRY_SOON_KEY})

    def _soon():
        return jobs_repo().list_by_idempotency_prefix(sender.RETRY_SOON_KEY, statuses=["queued"])

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    refused = _file(c, token)
    _stub(monkeypatch, file_result=sender.SendResult(permanent_error="400 invalid_payload from support intake"))
    sender.deliver_report(refused["id"])
    unsent = _file(c, token)
    _stub(monkeypatch, file_result=sender.SendResult(attempted=False))
    sender.deliver_report(unsent["id"])
    assert _soon() == [], "only a send that reached the tracker and failed transiently schedules a retry"

    row = _file(c, token)
    _stub(monkeypatch, file_result=sender.SendResult())
    sender.deliver_report(row["id"])
    created = _repo().get(row["id"])["created_at"]
    [job] = _soon()
    grace_end = created + timedelta(seconds=sender._IMMEDIATE_SEND_GRACE_SECONDS)
    assert grace_end <= job["run_after"] < grace_end + timedelta(seconds=5), (
        "the tick skips a report younger than the grace"
    )

    other = _file(c, token)
    _repo().mark_external_filed(other["id"], external_key="SUP-8")
    cm = _comment(c, other["id"], token)
    _stub(monkeypatch, comment_result=sender.SendResult())
    sender.deliver_comment(cm)
    assert [j["id"] for j in _soon()] == [job["id"]], "a burst of failures queues one retry"


def test_a_report_with_a_recorded_error_is_not_retried(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    _repo().mark_external_error(row["id"], error="400 from support intake")
    calls = _stub(monkeypatch)

    assert sender.deliver_report(row["id"]) is False
    assert calls["file"] == 0


def test_a_missing_report_is_not_an_error(state_backend, seeded_app_both, configured, monkeypatch):
    """A report deleted between the queue read and delivery is ordinary."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    calls = _stub(monkeypatch)

    assert sender.deliver_report("iss_gone") is False
    assert calls["file"] == 0


def test_filing_is_on_the_audit_trail(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender
    from src.repositories import audit_repo

    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    _stub(monkeypatch)
    sender.deliver_report(row["id"])

    rows, _cursor = audit_repo().query(action="issue.external_filed", limit=50)
    assert [r for r in rows if r.get("resource") == row["id"]], "handing a report over is a recorded event"


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------


def test_a_reporter_comment_is_sent_once_its_issue_is_filed(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"])
    _stub(monkeypatch)

    assert sender.deliver_comment(cm) is True
    assert _repo().list_comments(row["id"])[0]["external_comment_id"] == "120388"


def test_an_admin_comment_is_sent(state_backend, seeded_app_both, configured, monkeypatch):
    """Held back until 2026-09-22, because the ticket line was built from the
    reporter and an admin's words would have gone out under their name. The
    author is on the contract now, so it goes. What the payload then says is
    `tests/test_support_sender.py`; this is that it is offered at all."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], seeded_app_both["admin_token"])
    assert cm["author_kind"] == "admin", "sanity: the admin token writes an admin comment"
    calls = _stub(monkeypatch)

    assert sender.deliver_comment(cm) is True
    assert calls["comment"] == 1
    assert _repo().list_comments(row["id"])[0]["external_comment_id"] == "120388"


def test_a_comment_that_came_from_the_tracker_is_never_sent_back(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """`support` is the third author kind and the one direction that must not
    happen: the tracker's own words returning to its own ticket. The row here
    carries no delivery marker, so the echo guard cannot see it and the kind
    is what refuses."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"])
    calls = _stub(monkeypatch)

    assert sender.deliver_comment({**cm, "author_kind": "support"}) is False
    assert calls["comment"] == 0
    assert _repo().list_comments(row["id"])[0]["external_comment_id"] is None


def test_a_comment_is_not_sent_before_its_issue_is_filed(state_backend, seeded_app_both, configured, monkeypatch):
    """Arriving early is the one failure that would otherwise be recorded as
    permanent: the tracker resolves the ticket from the Agnes issue id, so a
    comment with no filed issue comes back 404 and would strand a comment
    whose only problem was ordering."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"])
    calls = _stub(monkeypatch)

    assert sender.deliver_comment(cm) is False
    assert calls["comment"] == 0
    assert _repo().list_comments(row["id"])[0]["external_error"] is None, "still queued, not stranded"


def test_a_comment_already_sent_is_not_sent_again(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"])
    _repo().mark_comment_external(cm["id"], external_comment_id="120388")
    calls = _stub(monkeypatch)

    assert sender.deliver_comment({**cm, "external_comment_id": "120388"}) is True
    assert calls["comment"] == 0


def test_a_permanent_comment_failure_is_recorded(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"])
    _stub(monkeypatch, comment_result=sender.SendResult(permanent_error="422 from support intake"))

    assert sender.deliver_comment(cm) is False
    assert _repo().list_comments(row["id"])[0]["external_error"] == "422 from support intake"


def test_a_transient_comment_failure_records_nothing(state_backend, seeded_app_both, configured, monkeypatch):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"])
    _stub(monkeypatch, comment_result=sender.SendResult())

    assert sender.deliver_comment(cm) is False
    stored = _repo().list_comments(row["id"])[0]
    assert stored["external_error"] is None and stored["external_comment_id"] is None


def test_a_locally_resolved_report_is_not_filed_by_the_delivery_layer(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """The queue excludes resolved reports, but `deliver_report` is what BOTH
    triggers call, and the write path never goes through that query.

    Reachable today, not hypothetically: the screenshot wait holds the
    background task for up to 20 seconds, which is room enough for an admin
    to resolve the report in `/admin/issues`. Filing it then raises a ticket
    for something already closed, mails the reporter about it, and hands the
    tracker ownership — so the next snapshot reopens it.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    done = c.post(
        f"/api/admin/issues/{row['id']}/resolve",
        json={"resolution_note": "fixed"},
        headers=_auth(seeded_app_both["admin_token"]),
    )
    assert done.status_code == 200, done.text
    calls = _stub(monkeypatch)

    assert sender.deliver_report(row["id"]) is False
    assert calls["file"] == 0, "no ticket for a report already closed"


def test_a_stranded_comment_does_not_freeze_the_rest_of_its_thread(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """`external_error` takes a comment OUT of the ordering queue, and that is
    what stops one stranded reply from freezing a thread for ever.

    The two guards meet here. `deliver_comment` refuses to overtake an older
    unsent comment, so nothing reorders a tracker thread — but a comment
    stamped permanently is never going to be sent by anything, so if the
    "older unsent" query still counted it, every later reply on that issue
    would defer to it on every tick, indefinitely, with the reporter's
    follow-ups silently never arriving. `oldest_pending_comment_id` excludes
    the stamped row for exactly that reason.

    The ordering property itself is unharmed: what is skipped is a comment
    that has left the queue, not one still waiting its turn.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    stranded = _comment(c, row["id"], token, "the one that can never go")
    later = _comment(c, row["id"], token, "the one behind it")
    _repo().mark_comment_external_error(stranded["id"], error="422 from support intake")
    calls = _stub(monkeypatch)

    assert sender.deliver_comment(later) is True, "held up by a comment nothing will ever send"
    assert calls["comment"] == 1
    assert _repo().list_comments(row["id"])[1]["external_comment_id"] == "120388"


def test_the_delivery_layer_refuses_a_report_still_awaiting_its_screenshot(
    state_backend, seeded_app_both, configured, monkeypatch
):
    """Pinned at the DELIVERY level, on its own.

    The queue holds these rows back too, so an end-to-end test passes with
    either guard removed — each masks the other. This one calls
    `deliver_report` directly, which is the path the WRITE side takes and
    which never goes through the queue at all.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 0.0)
    row = _file(c, token, expect_screenshot=True)
    calls = _stub(monkeypatch)

    assert sender.deliver_report(row["id"]) is False
    assert calls["file"] == 0, "filed while the attachment was still coming"

    # Once it lands, the same call goes through.
    _repo().set_screenshot(row["id"], f"issues/{row['id']}/screenshot.png")
    assert sender.deliver_report(row["id"]) is True
    assert calls["file"] == 1


def _resolved_while_being_filed(seeded: dict, monkeypatch) -> dict:
    import app.services.support_sender as sender

    c = seeded["client"]
    row = _file(c, seeded["analyst_token"])

    def _resolve_mid_flight(_row):
        done = c.post(
            f"/api/admin/issues/{row['id']}/resolve",
            json={"resolution_note": "fixed while it was being filed"},
            headers=_auth(seeded["admin_token"]),
        )
        assert done.status_code == 200, done.text
        return sender.SendResult(external_id="SUP-42")

    monkeypatch.setattr(sender, "post_file", _resolve_mid_flight)
    assert sender.deliver_report(row["id"]) is False
    return row


def test_a_resolve_that_wins_the_race_is_not_overwritten(state_backend, seeded_app_both, configured, monkeypatch):
    """`resolve()` and the filing UPDATE now guard on each other.

    The sender checks `status` before a request that can take 30 seconds, and
    `resolve()` only refuses while `external_key` is set — which it is not
    during that window. So an admin closing the report mid-flight won, and the
    link was then recorded anyway: the tracker owned the status of a report
    Agnes had closed, and its next snapshot reopened it, stranding the note.

    The tracker ticket still exists; that request was made before either
    write. A pre-send claim could prevent it, at the cost of a claim that
    leaks on a crash and blocks the report for ever — a worse failure than an
    orphan ticket a human can close.
    """
    _pg_only(state_backend)
    row = _resolved_while_being_filed(seeded_app_both, monkeypatch)

    stored = _repo().get(row["id"])
    assert stored["status"] == "resolved", "the local resolve must stand"
    assert stored["external_key"] is None, "the tracker must not take over a report Agnes closed"
    assert stored["resolution_note"] == "fixed while it was being filed"


def test_a_resolve_that_wins_the_race_is_not_reopened_by_the_orphan_tickets_push(
    state_backend, seeded_app_both, configured, monkeypatch
):
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _resolved_while_being_filed(seeded_app_both, monkeypatch)
    before = _repo().get(row["id"])
    assert before["status"] == "resolved" and before["external_key"] is None

    secret = "p" * 40
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", secret)
    change = {
        "issue_id": row["id"],
        "issue_key": "SUP-42",
        "status": "open",
        "category": None,
        "updated_at": datetime.now(UTC).isoformat(),
        "comments": [{"id": "10001", "author_kind": "admin", "body": "on it", "created_at": "2026-09-10T12:00:00Z"}],
    }
    pushed = c.post("/api/support/changes", json={"contract_version": 1, "changes": [change]}, headers=_auth(secret))

    assert pushed.status_code == 200, pushed.text
    assert (pushed.json()["applied"], pushed.json()["stale"]) == (0, 1)
    stored = _repo().get(row["id"])
    assert (stored["status"], stored["external_key"]) == ("resolved", None)
    assert stored["resolution_note"] == "fixed while it was being filed"
    assert _repo().list_comments(row["id"]) == []


def test_a_filing_answered_after_the_trackers_push_linked_it_is_recorded_once(
    state_backend, seeded_app_both, configured, monkeypatch
):
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    secret = "p" * 40
    monkeypatch.setenv("AGNES_SUPPORT_PUSH_SECRET", secret)
    change = {
        "issue_id": row["id"],
        "issue_key": "SUP-42",
        "status": "open",
        "category": None,
        "updated_at": datetime.now(UTC).isoformat(),
        "comments": [],
    }

    def _pushed_before_the_answer(_row):
        pushed = c.post(
            "/api/support/changes", json={"contract_version": 1, "changes": [change]}, headers=_auth(secret)
        )
        assert pushed.json()["applied"] == 1, pushed.text
        return sender.SendResult(external_id="SUP-42")

    monkeypatch.setattr(sender, "post_file", _pushed_before_the_answer)
    assert sender.deliver_report(row["id"]) is True
    assert sender.deliver_report(row["id"]) is True

    stored = _repo().get(row["id"])
    assert stored["external_key"] == "SUP-42" and stored["external_filed_at"] is not None


def test_an_unconfigured_instance_records_no_attempt(state_backend, seeded_app_both, monkeypatch):
    """Declining to send is not a failed send.

    `_post` returns early when no tracker is configured. If that counted as an
    attempt, every instance that never turned this on would accumulate retry
    backoff on reports it is never going to send, and a mistyped URL would
    push the whole backlog hours into the future while the operator fixed it.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", (datetime.now(UTC) - timedelta(days=7)).isoformat())
    monkeypatch.setattr("app.support_config.intake_url", lambda: "")
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])

    assert sender.deliver_report(row["id"]) is False

    stored = _repo().get(row["id"])
    assert stored["external_attempts"] == 0, "nothing was sent, so nothing failed"
    assert stored["next_attempt_at"] <= datetime.now(UTC), "it must stay immediately eligible"


def test_a_transient_comment_failure_backs_the_thread_off(state_backend, seeded_app_both, configured, monkeypatch):
    """The mirror of the report backoff, for the half 0126 did not cover.

    `list_pending_comments` orders threads by their oldest pending comment and
    caps the window, so threads whose oldest reply the tracker keeps refusing
    filled every tick and a newer thread's reply was never attempted. The
    per-issue cap does not cover it — that bounds one issue's share, not how
    many issues.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], token)
    _stub(monkeypatch, comment_result=sender.SendResult())

    assert sender.deliver_comment(cm) is False

    stored = _repo().list_comments(row["id"])[0]
    assert stored["external_error"] is None and stored["external_comment_id"] is None, "must not stamp"
    assert stored["external_attempts"] == 1
    assert stored["next_attempt_at"] > datetime.now(UTC)
    assert _repo().list_pending_comments() == [], "a backed-off thread is not offered"


def test_the_backoff_never_lets_a_comment_jump_its_thread(state_backend, seeded_app_both, configured, monkeypatch):
    """The deliberate difference from the report side, and the reason the
    review's recommended fix was not taken as written.

    Devin proposed excluding backed-off comments from
    `oldest_pending_comment_id` too. That would let a later reply overtake an
    older one that is merely waiting out its backoff — and a reordered thread
    is wrong permanently, not late. The schedule governs which THREADS the
    queue offers; the ordering guard ignores it entirely.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    first = _comment(c, row["id"], token, "first")
    second = _comment(c, row["id"], token, "second")

    _stub(monkeypatch, comment_result=sender.SendResult())
    assert sender.deliver_comment(first) is False  # first is now backed off

    # The ordering guard must still see `first`, schedule or no schedule.
    assert _repo().oldest_pending_comment_id(row["id"]) == first["id"]

    sent: list[str] = []
    monkeypatch.setattr(
        sender, "post_comment", lambda cm, **_kw: sent.append(cm["id"]) or sender.SendResult(external_id="120388")
    )
    assert sender.deliver_comment(second) is False, "the second overtook a backed-off first"
    assert sent == []


def test_an_unconfigured_instance_records_no_comment_attempt(state_backend, seeded_app_both, monkeypatch):
    """The comment half of the same rule.

    Covered separately because the two paths guard it independently, and a
    test of only the report side passes with the comment side's check removed
    — which is exactly what a mutation of it showed.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-7")
    cm = _comment(c, row["id"], token)
    monkeypatch.setattr("app.support_config.intake_url", lambda: "")

    assert sender.deliver_comment(cm) is False

    stored = _repo().list_comments(row["id"])[0]
    assert stored["external_attempts"] == 0, "nothing was sent, so nothing failed"
    assert stored["next_attempt_at"] <= datetime.now(UTC), "the thread must stay immediately eligible"


def test_a_report_never_ends_up_filed_and_errored_at_once(state_backend, seeded_app_both, configured, monkeypatch):
    """The two outcomes are mutually exclusive, and the database enforces it.

    Two senders can be in flight at once — the write path's background task
    and a worker tick. If one is handed a key while the other is refused
    permanently, unguarded writes leave a row holding BOTH: filed, so the
    local Resolve is refused; errored, so `list_pending_comments` drops its
    thread. Every later reply from that reporter would then sit unsent for
    ever, with the report looking perfectly healthy.
    """
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    repo = _repo()

    # The winner records a key; the loser's permanent refusal arrives after.
    assert repo.mark_external_filed(row["id"], external_key="SUP-42") is True
    assert repo.mark_external_error(row["id"], error="422 unprocessable") is False

    stored = repo.get(row["id"])
    assert stored["external_key"] == "SUP-42"
    assert stored["external_error"] is None, "the refusal must not strand the filed report's thread"

    # And the thread is still deliverable, which is the damage being prevented.
    cm = _comment(c, row["id"], token)
    assert cm["id"] in [x["id"] for x in repo.list_pending_comments()]


def test_the_losing_order_is_refused_too(state_backend, seeded_app_both, configured, monkeypatch):
    """The mirror: an error recorded first must block a later filing."""
    _pg_only(state_backend)

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    repo = _repo()

    assert repo.mark_external_error(row["id"], error="422 unprocessable") is True
    assert repo.mark_external_filed(row["id"], external_key="SUP-42") is False

    stored = repo.get(row["id"])
    assert stored["external_error"] == "422 unprocessable"
    assert stored["external_key"] is None


def test_clearing_an_error_is_never_blocked(state_backend, seeded_app_both, configured):
    """Recovery must work on any row, including one the guards should have
    made impossible — a restored backup or a future writer can still produce
    it, and the unlink is the only route back."""
    _pg_only(state_backend)
    import sqlalchemy as sa

    from src.db_pg import get_engine

    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_reports SET external_key = 'SUP-1', external_error = 'stale' WHERE id = :id"),
            {"id": row["id"]},
        )

    assert _repo().mark_external_error(row["id"], error=None) is True
    assert _repo().get(row["id"])["external_error"] is None


def test_a_permanent_refusal_arriving_after_a_filing_is_discarded_loudly(
    state_backend, seeded_app_both, configured, monkeypatch, caplog
):
    """The sender's half of the mutual exclusion, through `deliver_report`.

    The repository refuses the write; this pins that the sender reads that
    answer rather than assuming it landed, and says so. The log line is the
    only signal an operator gets that a permanent refusal was discarded —
    without it the discarding is correct and completely invisible.
    """
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    _repo().mark_external_filed(row["id"], external_key="SUP-42")

    # A second sender, still in flight, is refused permanently.
    _stub(monkeypatch, file_result=sender.SendResult(permanent_error="422 unprocessable"))

    with caplog.at_level("WARNING"):
        # It re-reads the row first, so it stops at "already filed" — the
        # ordering that matters is a refusal reaching `mark_external_error`
        # after a key landed, which the repo-level tests above cover. Here the
        # point is that the sender never writes a conflicting marker.
        assert sender.deliver_report(row["id"]) is True

    stored = _repo().get(row["id"])
    assert stored["external_key"] == "SUP-42"
    assert stored["external_error"] is None


def test_the_sender_says_so_when_its_refusal_is_discarded(state_backend, seeded_app_both, configured, monkeypatch):
    """Drive the exact interleaving: the key lands DURING the send, so the
    sender reaches its permanent-error branch and is refused there."""
    _pg_only(state_backend)
    import app.services.support_sender as sender

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)

    def _refused_after_someone_else_filed(_row):
        # The concurrent winner commits while this request is in flight.
        _repo().mark_external_filed(row["id"], external_key="SUP-42")
        return sender.SendResult(permanent_error="422 unprocessable")

    monkeypatch.setattr(sender, "post_file", _refused_after_someone_else_filed)
    warnings: list[str] = []
    monkeypatch.setattr(sender.logger, "warning", lambda msg, *a, **kw: warnings.append(msg % a if a else msg))

    assert sender.deliver_report(row["id"]) is False

    stored = _repo().get(row["id"])
    assert stored["external_key"] == "SUP-42", "the filing must stand"
    assert stored["external_error"] is None, "the refusal must not strand the thread"
    assert any("already been filed" in w for w in warnings), "discarding a refusal must not be silent"
