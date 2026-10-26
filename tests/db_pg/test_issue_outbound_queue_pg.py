"""The outbound send queue — what the sender and its retry worker select.

There is no queue table. **The absence of a delivery marker IS the queue**: a
report with no ``external_key`` has not been filed, a reporter comment with no
``external_comment_id`` has not been sent, and the next worker tick picks up
whatever the immediate background send did not finish. That is safe because
the receiving side keys idempotency on the Agnes id, so a re-send of something
that actually landed comes back as a replay rather than a duplicate.

Three rules here guard against damage that cannot be undone once it happens:

* **``cutover_at`` is a floor on `created_at`, and reports before it are never
  selected.** Backfilling a tenant that has run Agnes for months means a
  ticket per historical report and an EMAIL per ticket, to people who filed
  months ago and have long since moved on. A wrong comparison here is not a
  bug you fix forward.
* **``external_error`` removes a row from the queue.** It is set only for
  genuinely non-retryable failures, and it must be clearable, or one transient
  blip strands a report for ever.
* **Comments on one issue go oldest first, and that issue stops at its first
  failure.** A failed first comment and a successful second puts the
  conversation backwards in the tracker, permanently — nothing reorders a
  thread after the fact.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tests.db_pg._issue_helpers import add_comment as _comment
from tests.db_pg._issue_helpers import backdate as _backdate
from tests.db_pg._issue_helpers import file_report as _file
from tests.db_pg._issue_helpers import ids as _ids
from tests.db_pg._issue_helpers import make_due as _make_due
from tests.db_pg._issue_helpers import repo as _repo

pytestmark = pytest.mark.parametrize("state_backend", ["pg"], indirect=True)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_only(state_backend):
    if state_backend != "pg":
        pytest.skip("PG-only feature — the DuckDB contract is the typed 501")


# ---------------------------------------------------------------------------
# Reports — the cutover floor
# ---------------------------------------------------------------------------


def test_a_report_after_the_cutover_is_queued(state_backend, seeded_app_both):
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    pending = _repo().list_pending_reports(cutover_at=datetime.now(UTC) - timedelta(days=1), limit=50)

    assert row["id"] in _ids(pending)


def test_a_report_before_the_cutover_is_never_queued(state_backend, seeded_app_both):
    """The one that mails historical reporters if it regresses."""
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    _backdate(row["id"], datetime(2020, 1, 1, tzinfo=UTC))

    pending = _repo().list_pending_reports(cutover_at=datetime.now(UTC) - timedelta(days=1), limit=50)

    assert row["id"] not in _ids(pending)


def test_a_report_exactly_at_the_cutover_is_queued(state_backend, seeded_app_both):
    """The boundary is inclusive, and it is stated rather than left to a
    reader of the SQL: a report filed in the same instant the operator named
    is on the mirrored side of the line."""
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    exact = _repo().get(row["id"])["created_at"]

    pending = _repo().list_pending_reports(cutover_at=exact, limit=50)

    assert row["id"] in _ids(pending)


def test_no_cutover_means_mirror_nothing(state_backend, seeded_app_both):
    """``cutover_at`` unset is "mirror nothing", never "mirror everything".

    ``support_config.cutover_at()`` returns ``None`` for an unset value AND
    for an unparseable one, so a typo must not become a backfill.
    """
    _pg_only(state_backend)
    _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    assert _repo().list_pending_reports(cutover_at=None, limit=50) == []


# ---------------------------------------------------------------------------
# Reports — what leaves the queue
# ---------------------------------------------------------------------------


def test_a_filed_report_leaves_the_queue(state_backend, seeded_app_both):
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    since = datetime.now(UTC) - timedelta(days=1)
    _repo().mark_external_filed(row["id"], external_key="EXT-1")

    assert row["id"] not in _ids(_repo().list_pending_reports(cutover_at=since, limit=50))


def test_a_report_with_a_recorded_error_leaves_the_queue(state_backend, seeded_app_both):
    """``external_error`` is for non-retryable failures only — a 400-class
    answer nothing will fix by trying again. Leaving such a row in the queue
    re-sends it every tick for ever."""
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    since = datetime.now(UTC) - timedelta(days=1)
    _repo().mark_external_error(row["id"], error="400 invalid_payload")

    assert row["id"] not in _ids(_repo().list_pending_reports(cutover_at=since, limit=50))
    assert _repo().get(row["id"])["external_error"] == "400 invalid_payload"


def test_a_recorded_error_can_be_cleared_back_into_the_queue(state_backend, seeded_app_both):
    """Required, not a nicety: without it one transient failure misclassified
    as permanent strands a report with nothing able to retry it."""
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])
    since = datetime.now(UTC) - timedelta(days=1)
    _repo().mark_external_error(row["id"], error="400 invalid_payload")

    _repo().mark_external_error(row["id"], error=None)

    assert row["id"] in _ids(_repo().list_pending_reports(cutover_at=since, limit=50))


def test_the_queue_is_oldest_first_and_limited(state_backend, seeded_app_both):
    """Oldest first so a backlog drains in the order people filed, and the
    limit is what keeps one tick bounded."""
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    first = _file(c, token, title="first")
    second = _file(c, token, title="second")
    third = _file(c, token, title="third")
    since = datetime.now(UTC) - timedelta(days=1)

    pending = _ids(_repo().list_pending_reports(cutover_at=since, limit=2))

    assert pending == [first["id"], second["id"]], "oldest first, capped at the limit"
    assert third["id"] not in pending


# ---------------------------------------------------------------------------
# The empty-key guard
# ---------------------------------------------------------------------------


def test_filing_with_a_blank_key_is_refused(state_backend, seeded_app_both):
    """``''`` is externally managed to ``resolve()``'s ``external_key IS
    NULL`` guard, so storing it would refuse the local Resolve on a report no
    tracker holds — naming the empty string as where to go and close it.

    The receiver already normalises a blank inbound ``issue_key`` to NULL;
    this is the same guard on the OUTBOUND side, which is the caller that
    could otherwise reintroduce the state. Raised rather than silently
    ignored: a sender handing over a blank key is broken, and a no-op would
    leave it looking delivered.
    """
    _pg_only(state_backend)
    row = _file(seeded_app_both["client"], seeded_app_both["analyst_token"])

    for blank in ("", "   "):
        with pytest.raises(ValueError):
            _repo().mark_external_filed(row["id"], external_key=blank)

    assert _repo().get(row["id"])["external_key"] is None


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------


def test_every_comment_written_here_is_queued(state_backend, seeded_app_both):
    """The reporter's follow-up AND an admin's reply in ``/admin/issues``.

    The admin half was excluded until 2026-09-22, and reversing it was never
    the one `WHERE` clause it looked like: attribution on the outbound comment
    was built from the reporter, so widening the query alone would have posted
    an admin's words under the reporter's name. What it took was an author on
    the contract. The one kind still excluded is `support`, which is the next
    test.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="EXT-1")
    mine = _comment(c, row["id"], seeded_app_both["analyst_token"], "more detail")
    theirs = _comment(c, row["id"], seeded_app_both["admin_token"], "on it")

    queued = _ids(_repo().list_pending_comments(limit=50))

    assert mine["id"] in queued
    assert theirs["id"] in queued, "an admin reply reaches the tracker, attributed to them"


def test_a_support_comment_is_never_queued(state_backend, seeded_app_both):
    """The third author kind, and the one that must not go back.

    A `support` comment is one that ARRIVED from the tracker.
    `external_comment_id` already excludes every one of them, so this is the
    second net and the one the queue's partial index holds: the row here is
    written with no delivery marker at all, which is the state the echo guard
    cannot see.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().mark_external_filed(row["id"], external_key="EXT-1")
    mine = _comment(c, row["id"], seeded_app_both["analyst_token"], "more detail")
    # Through the repository, so the row is the row production writes: a real
    # id, the owner resolved, the activity stamps bumped. A hand-written
    # INSERT here would stop matching the table on its next column.
    theirs = _repo().add_comment(
        row["id"], author_id=None, author_email=None, author_kind="support", body="we shipped a fix"
    )

    queued = _ids(_repo().list_pending_comments(limit=50))

    assert mine["id"] in queued
    assert theirs["id"] not in queued
    assert _repo().oldest_pending_comment_id(row["id"]) == mine["id"], (
        "the overtake guard must agree with the queue about which kinds count"
    )


def test_a_comment_that_arrived_from_the_tracker_is_not_sent_back(state_backend, seeded_app_both):
    """The echo guard. A synced comment already carries the tracker's id, so
    it is excluded on that alone — which is also why authorship cannot do this
    job: both reply channels produce reporter-authored comments."""
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    _repo().apply_external_change(
        row["id"],
        status="open",
        external_key="EXT-1",
        external_category=None,
        external_updated_at=datetime(2026, 9, 17, 12, 0, tzinfo=UTC),
        comments=[
            {
                "id": "ext-c-1",
                "body": "Support replied",
                "author_kind": "reporter",
                "author_display_name": "Someone",
                "created_at": datetime(2026, 9, 17, 12, 1, tzinfo=UTC),
            }
        ],
    )

    queued = _repo().list_pending_comments(limit=50)

    assert [q for q in queued if q.get("external_comment_id")] == []
    assert "ext-c-1" not in [q.get("external_comment_id") for q in queued]


def test_a_sent_comment_leaves_the_queue(state_backend, seeded_app_both):
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"], "more detail")
    _repo().mark_comment_external(cm["id"], external_comment_id="120388")

    assert cm["id"] not in _ids(_repo().list_pending_comments(limit=50))


def test_a_comment_with_a_recorded_error_leaves_the_queue(state_backend, seeded_app_both):
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    cm = _comment(c, row["id"], seeded_app_both["analyst_token"], "more detail")
    _repo().mark_comment_external_error(cm["id"], error="404 unknown issue")

    assert cm["id"] not in _ids(_repo().list_pending_comments(limit=50))


def test_comments_come_back_grouped_by_issue_oldest_first(state_backend, seeded_app_both):
    """The ordering the caller depends on to keep a thread in order.

    Grouped by issue so the caller can stop one issue at its first failure
    without abandoning every other issue's comments, and oldest-first within
    an issue because nothing reorders a tracker thread after the fact.
    """
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    a = _file(c, token, title="issue A")
    b = _file(c, token, title="issue B")
    _repo().mark_external_filed(a["id"], external_key="EXT-A")
    _repo().mark_external_filed(b["id"], external_key="EXT-B")
    a1 = _comment(c, a["id"], token, "a first")
    b1 = _comment(c, b["id"], token, "b first")
    a2 = _comment(c, a["id"], token, "a second")

    queued = _repo().list_pending_comments(limit=50)
    by_issue: dict[str, list[str]] = {}
    for q in queued:
        by_issue.setdefault(q["issue_id"], []).append(q["id"])

    assert by_issue[a["id"]] == [a1["id"], a2["id"]], "oldest first within an issue"
    assert by_issue[b["id"]] == [b1["id"]]
    # Grouped: every comment of one issue is contiguous in the result.
    order = [q["issue_id"] for q in queued]
    assert order == sorted(order, key=order.index), "an issue's comments are contiguous"


# ---------------------------------------------------------------------------
# The queue means "sendable now", and the window is time-fair
# ---------------------------------------------------------------------------


def test_comments_on_an_unfiled_report_are_not_queued(state_backend, seeded_app_both):
    """The tracker resolves the ticket from the Agnes issue id, so a comment
    whose report has not filed has nowhere to land. Queuing it would occupy a
    slice of every capped window for ever while other issues are never
    reached."""
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    cm = _comment(c, row["id"], token, "before it filed")

    assert cm["id"] not in _ids(_repo().list_pending_comments(limit=50))


def test_comments_on_a_permanently_failed_report_are_not_queued(state_backend, seeded_app_both):
    """A report stamped with a non-retryable error will never file, so its
    replies will never be sendable."""
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    cm = _comment(c, row["id"], token, "on a doomed report")
    _repo().mark_external_error(row["id"], error="400 invalid_payload")

    assert cm["id"] not in _ids(_repo().list_pending_comments(limit=50))


def test_the_window_is_ordered_by_age_not_by_issue_id(state_backend, seeded_app_both):
    """The starvation guard.

    Ids are ``iss_<random hex>``. Ordering the groups by id would decide which
    issues make a capped window at random, so a report whose id happens to
    sort low would be served every tick and one sorting high never — for ever,
    not merely slowly. Ordering by each issue's oldest pending comment makes
    the window a queue rather than a lottery.

    Written to fail on the id ordering specifically: the OLDER comment belongs
    to whichever issue has the LARGER id, so a window of one returns it only
    if age decided.
    """
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    first, second = _file(c, token, title="one"), _file(c, token, title="two")
    _repo().mark_external_filed(first["id"], external_key="EXT-1")
    _repo().mark_external_filed(second["id"], external_key="EXT-2")
    older_issue, newer_issue = (first, second) if first["id"] > second["id"] else (second, first)
    older = _comment(c, older_issue["id"], token, "filed first")
    _comment(c, newer_issue["id"], token, "filed second")

    assert _ids(_repo().list_pending_comments(limit=1)) == [older["id"]]


def test_a_locally_resolved_report_is_never_filed(state_backend, seeded_app_both):
    """`resolve()` permits closing a report that has no `external_key` — an
    instance with no tracker, or one whose send has not landed, must still be
    able to work its queue.

    So this sequence is ordinary, not exotic: the tracker is down for an
    afternoon, an admin closes #42 locally, the tracker comes back. Filing it
    then would raise a ticket for something already closed, mail the reporter
    about it, and hand the tracker ownership of the status — so its next
    snapshot would reopen a report Agnes shows as resolved.
    """
    _pg_only(state_backend)
    c = seeded_app_both["client"]
    row = _file(c, seeded_app_both["analyst_token"])
    resolved = c.post(
        f"/api/admin/issues/{row['id']}/resolve",
        json={"resolution_note": "fixed while the tracker was down"},
        headers=_auth(seeded_app_both["admin_token"]),
    )
    assert resolved.status_code == 200, resolved.text

    since = datetime.now(UTC) - timedelta(days=1)
    assert row["id"] not in _ids(_repo().list_pending_reports(cutover_at=since, limit=50))


def test_a_report_awaiting_its_screenshot_is_held_out_of_the_queue(state_backend, seeded_app_both, monkeypatch):
    """Pinned at the QUEUE level, on its own.

    `_deliver_report` re-checks this too, so an end-to-end test passes with
    either guard removed — each masks the other and a mutation of one proves
    nothing. This one calls the query directly.
    """
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 0.0)
    waiting = _file(c, token, expect_screenshot=True)
    ordinary = _file(c, token)
    since = datetime.now(UTC) - timedelta(days=7)
    deadline = datetime.now(UTC) - timedelta(seconds=900)

    queued = _ids(_repo().list_pending_reports(cutover_at=since, limit=50, screenshot_deadline=deadline))

    assert ordinary["id"] in queued
    assert waiting["id"] not in queued, "a worker tick would file it without the attachment"


def test_the_hold_lifts_once_the_screenshot_lands(state_backend, seeded_app_both, monkeypatch):
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    monkeypatch.setattr("app.api.issues._SCREENSHOT_WAIT_SEC", 0.0)
    row = _file(c, token, expect_screenshot=True)
    _repo().set_screenshot(row["id"], f"issues/{row['id']}/screenshot.png")
    since = datetime.now(UTC) - timedelta(days=7)

    queued = _ids(_repo().list_pending_reports(cutover_at=since, limit=50, screenshot_deadline=None))

    assert row["id"] in queued


def test_the_filing_grace_holds_a_new_report_and_keeps_a_backoff(state_backend, seeded_app_both):
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    _file(c, token, title="new")
    old = _file(c, token, title="old")
    backed_off = _file(c, token, title="backed off")
    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    _backdate(old["id"], hour_ago)
    _backdate(backed_off["id"], hour_ago)
    _repo().record_failed_send(backed_off["id"], base_seconds=600, max_seconds=3600)
    since = datetime.now(UTC) - timedelta(days=1)

    queued = _ids(_repo().list_pending_reports(cutover_at=since, limit=50, min_age_seconds=120))

    assert queued == [old["id"]], "a report younger than the grace was listed, or the grace overrode a backoff"

    _make_due(backed_off["id"])

    queued = _ids(_repo().list_pending_reports(cutover_at=since, limit=50, min_age_seconds=120))

    assert set(queued) == {old["id"], backed_off["id"]}


def test_the_backoff_grows_but_never_past_its_cap(state_backend, seeded_app_both):
    """The cap is what stops an unreachable tracker pushing a report years out.

    Growth alone is not enough to test: a mutation that drops the cap still
    produces a `next_attempt_at` in the future, so any assertion that only
    checks "later than now" passes with the bound removed.
    """
    _pg_only(state_backend)
    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    row = _file(c, token)
    repo = _repo()

    delays = []
    for expected_attempt in range(1, 9):
        assert repo.record_failed_send(row["id"], base_seconds=60, max_seconds=600) == expected_attempt
        stored = repo.get(row["id"])
        delays.append((stored["next_attempt_at"] - datetime.now(UTC)).total_seconds())

    assert delays[1] > delays[0], "the backoff must grow"
    assert max(delays) <= 601, f"the cap was not applied: {delays}"
    assert delays[-1] > 500, "it should reach the cap, not stay tiny"


def test_a_backed_off_thread_gives_up_its_whole_slice(state_backend, seeded_app_both):
    """Thread eligibility follows the OLDEST pending comment, not each row's.

    Filtering `next_attempt_at` per row looks equivalent and is not: it
    removes only the backed-off oldest comment and leaves its later siblings
    in the window, where the delivery layer refuses every one of them for not
    being the thread's oldest unsent comment. The thread then occupies its
    whole per-issue slice each tick while sending nothing — the starvation the
    schedule exists to prevent, wearing a different hat.
    """
    _pg_only(state_backend)
    from datetime import timedelta

    import sqlalchemy as sa

    from src.db_pg import get_engine

    c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
    stuck = _file(c, token, title="stuck")
    healthy = _file(c, token, title="healthy")
    _repo().mark_external_filed(stuck["id"], external_key="SUP-1")
    _repo().mark_external_filed(healthy["id"], external_key="SUP-2")
    first = _comment(c, stuck["id"], token, "the oldest, now backed off")
    for n in range(5):
        _comment(c, stuck["id"], token, f"sibling {n}")
    theirs = _comment(c, healthy["id"], token, "please help")

    # Only the OLDEST comment backs off, exactly as a transient failure does.
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE issue_comments SET next_attempt_at = :t WHERE id = :id"),
            {"t": datetime.now(UTC) + timedelta(hours=1), "id": first["id"]},
        )

    queued = _ids(_repo().list_pending_comments(limit=100, per_issue_limit=20))

    assert stuck["id"] not in {r["issue_id"] for r in _repo().list_pending_comments()}, (
        "the whole thread must stand down, not just its oldest comment"
    )
    assert queued == [theirs["id"]]
