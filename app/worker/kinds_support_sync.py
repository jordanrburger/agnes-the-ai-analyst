"""``support-sync``: the retry half of the outbound support mirror.

The write paths (``app/api/issues.py``) are the delivery path — a report and a
reporter's follow-up each schedule an immediate send, so support sees them in
seconds. This is the safety net for whatever that did not finish: a tracker
that was down, a comment posted before its report had filed, a screenshot that
landed after the wait gave up, a process that died between a successful call
and recording its result.

**It calls the same ``deliver_*`` the write paths call.** A worker that
re-implemented the send would drift from them — on the cutover, on which
comments may go, on what counts as a permanent failure — and the drift would
show up as reports mirrored one way by one trigger and another way by the
other. One code path, two triggers.

**There is no queue table**: a report with no ``external_key``, a comment
with no ``external_comment_id`` and an uploaded file with no
``external_attachment_id`` are what this looks for, so abandoning a batch
loses nothing and the next tick resumes.

Two rules shape the loop, and both are about damage rather than throughput:

* **An issue stops at its first failed comment; other issues continue.**
  Nothing reorders a tracker thread after the fact, so a failed first comment
  and a delivered second reads backwards for ever. But one stuck thread must
  not hold up every other reporter's replies, which is why the queue comes
  back grouped by issue.
* **A tick has a deadline.** Sends are sequential and each can take up to
  ``support_sender._TIMEOUT_SECONDS``, so against an unreachable tracker a
  full drain would run many times the retry interval and ticks would pile up
  several deep — the overload the per-send timeout exists to prevent,
  arriving by another route.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from app import support_config
from app.worker.registry import Deferred
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

#: How many of each kind one tick will look at. Bounded so a large backlog
#: drains over several ticks rather than one unbounded pass.
_REPORT_BATCH = 50
_WITHDRAW_BATCH = 20
_WITHDRAW_SHARE = 0.15
_RELINK_BATCH = 20
_RELINK_SHARE = 0.1
_COMMENT_BATCH = 100
_PARTICIPANT_BATCH = 20

#: The most of one tick's comment window a SINGLE issue may occupy. Groups are
#: ordered by their oldest pending comment, so a thread whose oldest comment
#: keeps failing sorts first for ever — without a cap a chatty one fills the
#: window and every tick becomes one failed send, N skips, and nothing for
#: anybody else. Owned here rather than left to the repository's default so
#: the two numbers are visibly a ratio.
_COMMENT_PER_ISSUE = 20

#: Fraction of the retry interval one tick may spend. Below 1.0 so a tick
#: finishes before the next is due; the remainder absorbs the last send's
#: timeout overrunning the check.
_BUDGET_FRACTION = 0.6

#: How much of a tick's budget the report phase may take before comments get
#: their turn. Reports go first because a comment cannot land until its report
#: has filed — but "first" must not mean "instead of", so the rest of the
#: budget is reserved for comments whatever reports did with theirs.
_REPORT_SHARE = 0.5

#: How far into the tick the upload phase may run, as a fraction of the
#: budget, measured from the START (so it takes whatever reports left of the
#: first half, plus a quarter). Files go before comments because a comment
#: names the files it carries at the moment it is written — but, as with
#: reports, "before" must not mean "instead of": at least the last quarter
#: of every tick belongs to comments, so a backlog of large files cannot
#: starve the replies that carry none.
_UPLOAD_PHASE_END = 0.75


def _tick_budget_seconds() -> float:
    """Wall-clock this tick may spend. A seam for the tests."""
    return max(1.0, support_config.retry_interval_seconds() * _BUDGET_FRACTION)


def run_support_sync(payload: dict) -> dict[str, Any] | Deferred:
    """Drain what the immediate sends did not complete.

    Returns a summary for the job row: how many of each kind went, and
    whether the deadline cut the batch short.
    """
    # BOTH credentials, not just the URL: `_post` needs the secret too and
    # returns a silent no-result without it, so a URL-only instance would
    # register the row, run every tick, read up to 150 rows and send nothing,
    # with no log line after the boot warning. A configuration that cannot
    # send is not configured.
    #
    # The CUTOVER is deliberately not part of this gate, and the comment
    # phase below is why: it never consults one, so an instance that lost
    # its cutover still has deliverable reporter follow-ups on reports that
    # already filed. Gating the whole tick on the cutover would leave a
    # transiently-failed comment unretried for ever. The report phase gates
    # on it instead, where it belongs. `outbound_can_reach_tracker` is the
    # one place that condition is written, shared with the scheduler row so
    # the two cannot drift apart (#2669).
    if not support_config.outbound_can_reach_tracker():
        # Belt to the scheduler's braces: the row is not registered at all on
        # an instance with no tracker, so this only catches a stale or manual
        # enqueue. Same posture as `_run_ducklake_maintenance`'s backend
        # re-check.
        return {"skipped": "not_configured"}

    from src.repositories import issue_reports_repo

    try:
        repo = issue_reports_repo()
    except RequiresPostgresBackend:
        # `issue_reports` is Postgres-only (A3). Without this the handler
        # raises, the worker records a failure, and the scheduler enqueues a
        # fresh one every interval — a permanently red job on an instance
        # whose only mistake was inheriting AGNES_SUPPORT_INTAKE_URL from a
        # fleet-wide env template. Skipping says the same thing without the
        # alarm. Same shape as `app/worker/kinds_session_facets.py`, which
        # gates its scheduler row on `use_pg()` AND catches this here.
        logger.info("support-sync needs the Postgres app-state backend; skipping on this instance")
        return {"skipped": "requires_postgres_backend"}
    from app.services.support_sender import RETRY_SOON_DEFER_SECONDS, collecting_retries, enqueue_retry

    with repo.exclusive_sync_run() as acquired:
        if acquired:
            with collecting_retries() as wanted:
                summary = _drain(repo)
            if not wanted:
                return summary
            if payload.get("retry"):
                return Deferred(run_after=min(wanted))
            enqueue_retry(min(wanted))
            return summary
    if payload.get("retry"):
        return Deferred(run_after=datetime.now(UTC) + timedelta(seconds=RETRY_SOON_DEFER_SECONDS))
    return {"skipped": "another_run"}


def _drain(repo: Any) -> dict[str, Any]:
    from app.services.support_sender import deliver_comment, deliver_report

    budget = _tick_budget_seconds()
    started = time.monotonic()
    # **Each phase gets its own slice, rather than comments inheriting
    # whatever reports left.** The two are independent against a partial
    # outage: a tracker can refuse new tickets while still accepting comments
    # on existing ones, and with one shared deadline the report loop would
    # burn the whole budget on refusals every tick and the comment block
    # would never run at all — starving replies on reports that were already
    # filed and perfectly deliverable.
    report_deadline = started + budget * _REPORT_SHARE
    upload_deadline = started + budget * _UPLOAD_PHASE_END
    overall_deadline = started + budget
    summary: dict[str, Any] = {
        "withdrawals_answered": 0,
        "relinks_answered": 0,
        "reports_sent": 0,
        "uploads_sent": 0,
        "comments_sent": 0,
        "participants_sent": 0,
        "attachments_fetched": 0,
        "deadline_reached": False,
    }

    from app.services.support_sender import deliver_relink, deliver_withdraw
    from src.repositories import issue_triage_repo

    withdraw_deadline = started + budget * _WITHDRAW_SHARE
    for pending in issue_triage_repo().list_pending_withdrawals(limit=_WITHDRAW_BATCH):
        if time.monotonic() >= withdraw_deadline:
            summary["withdrawals_deferred"] = True
            break
        if deliver_withdraw(str(pending["issue_id"]), pending):
            summary["withdrawals_answered"] += 1
    relink_deadline = started + budget * (_WITHDRAW_SHARE + _RELINK_SHARE)
    for pending in issue_triage_repo().list_pending_relinks(limit=_RELINK_BATCH):
        if time.monotonic() >= relink_deadline:
            summary["relinks_deferred"] = True
            break
        if deliver_relink(str(pending["issue_id"]), pending):
            summary["relinks_answered"] += 1

    # Reports first: a comment cannot land until its report has filed, so
    # doing comments first would spend the window on sends refused locally.
    # The deadline is computed ONCE per tick rather than per row: every row in
    # this window is judged against the same instant, so a long tick cannot
    # let a report qualify part-way through the scan it would have failed at
    # the start.
    from app.services.support_sender import _IMMEDIATE_SEND_GRACE_SECONDS, _SCREENSHOT_GIVE_UP_SECONDS

    screenshot_deadline = datetime.now(UTC) - timedelta(seconds=_SCREENSHOT_GIVE_UP_SECONDS)
    # An absent cutover means "mirror no report" (`support_config.cutover_at`,
    # and `list_pending_reports` selects NOTHING for None), so this query
    # could only ever come back empty. Say so once in the summary — which
    # lands on the job row an operator can read — instead of asking Postgres
    # every tick for rows the configuration forbids (#2669). The comment
    # phase below is untouched: it has no cutover to be switched off by.
    cutover = support_config.cutover_at()
    if cutover is None:
        summary["reports_skipped"] = "no_cutover"
    pending_reports = (
        []
        if cutover is None
        else repo.list_pending_reports(
            cutover_at=cutover,
            limit=_REPORT_BATCH,
            screenshot_deadline=screenshot_deadline,
            min_age_seconds=_IMMEDIATE_SEND_GRACE_SECONDS,
        )
    )
    for row in pending_reports:
        if time.monotonic() >= report_deadline:
            summary["deadline_reached"] = True
            break
        if deliver_report(str(row["id"])):
            summary["reports_sent"] += 1

    # **Files next, ahead of the comments that name them** — see
    # `support_sender._send_comment_files` for why a comment cannot go before
    # its files, and `send_pending_uploads` for why they are drained here too.
    #
    # **No clock gate out here, unlike the phases around it.** The deadline
    # goes IN, and the drain checks it before EVERY file here, the first
    # included (`first_row_always=False`): at a short interval a report
    # overrun plus one forced upload would otherwise leave the comment phase
    # nothing, every tick. Skipping strands nothing — a comment's own delivery
    # sends the files it is owed. An empty queue costs one query and no clock
    # read. It does not set
    # `deadline_reached` either: the only signal it could use is the margin
    # test the attachment phase below applies, and on a short budget that
    # test is true on entry, which would report every tick as cut short.
    from app.services.support_sender import send_pending_uploads

    summary["uploads_sent"] = send_pending_uploads(deadline=upload_deadline, first_row_always=False)

    # Comments run even when reports used their whole slice — see above.
    if time.monotonic() < overall_deadline:
        # Grouped by issue, oldest first within each.
        #
        # **`stalled` is an optimization, NOT the ordering guarantee.** That
        # lives one layer down: `deliver_comment` refuses any comment that is
        # not its issue's oldest unsent one, so a later comment could not
        # overtake a failed earlier one even without this set. What the set
        # buys is the query: on a thread with fifty stuck replies, skipping
        # them here costs nothing, while letting each reach `deliver_comment`
        # costs fifty `oldest_pending_comment_id` round trips to be told the
        # same thing. Removing it is safe; removing the guard below is not.
        stalled: set[str] = set()
        for comment in repo.list_pending_comments(limit=_COMMENT_BATCH, per_issue_limit=_COMMENT_PER_ISSUE):
            if time.monotonic() >= overall_deadline:
                summary["deadline_reached"] = True
                break
            issue_id = str(comment["issue_id"])
            if issue_id in stalled:
                continue
            # The deadline goes in because a comment still owed files sends
            # them before itself, and five of them is five timeouts.
            if deliver_comment(comment, deadline=overall_deadline):
                summary["comments_sent"] += 1
            else:
                # Not necessarily an error — it may simply be waiting for its
                # report to file. Either way nothing later on this thread can
                # go ahead of it, so skip the rest of this issue's window.
                stalled.add(issue_id)

    if time.monotonic() < overall_deadline:
        from app.services.support_sender import send_pending_participants

        summary["participants_sent"] = send_pending_participants(limit=_PARTICIPANT_BATCH, deadline=overall_deadline)

    # Attachments last, and only with time left. They are the one phase
    # nobody is blocked on: the comment that named the file is already in the
    # reporter's thread, so a picture arriving a tick later is a slower page
    # rather than a missing reply. Reports and replies keep their slices and
    # this takes whatever remains — which also means a tracker that is
    # refusing everything spends its budget on the two phases that carry a
    # reporter's own words, not on re-downloading screenshots.
    if time.monotonic() < overall_deadline:
        from app.services.support_sender import (
            _ATTACHMENT_BATCH,
            _TIMEOUT_SECONDS,
            fetch_pending_attachments,
        )

        # The deadline goes IN rather than being tested once here: each fetch
        # is a whole file against a 30 s timeout, so a batch entered just
        # before the deadline would run minutes past it and overlap the next
        # tick -- which is the one thing the budget fraction exists to prevent.
        # A bigger batch than the request path takes: the per-row deadline is
        # what protects a tick, not the count, and at ten per 15-minute tick a
        # backlog after an outage would clear at forty files an hour.
        summary["attachments_fetched"] = fetch_pending_attachments(limit=_ATTACHMENT_BATCH, deadline=overall_deadline)
        # **Against the same margin the drain stops at**, not against the
        # deadline itself. The drain leaves room for one whole fetch
        # (`_TIMEOUT_SECONDS`) before it breaks, so a plain `>= overall_deadline`
        # test is false in exactly the case that matters and a tick cut short
        # would report itself as having finished.
        if time.monotonic() >= overall_deadline - _TIMEOUT_SECONDS:
            summary["deadline_reached"] = True

    if summary["deadline_reached"]:
        logger.info(
            "support-sync stopped at its deadline after %d report(s), %d upload(s), %d comment(s) and "
            "%d attachment(s); the rest stays queued for the next tick",
            summary["reports_sent"],
            summary["uploads_sent"],
            summary["comments_sent"],
            summary["attachments_fetched"],
        )
    return summary
