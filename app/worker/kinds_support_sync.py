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

**There is no queue table**: a report with no ``external_key`` and a reporter
comment with no ``external_comment_id`` are what this looks for, so abandoning
a batch loses nothing and the next tick resumes.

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
from typing import Any

from app import support_config

logger = logging.getLogger(__name__)

#: How many of each kind one tick will look at. Bounded so a large backlog
#: drains over several ticks rather than one unbounded pass.
_REPORT_BATCH = 50
_COMMENT_BATCH = 100

#: Fraction of the retry interval one tick may spend. Below 1.0 so a tick
#: finishes before the next is due; the remainder absorbs the last send's
#: timeout overrunning the check.
_BUDGET_FRACTION = 0.6


def _tick_budget_seconds() -> float:
    """Wall-clock this tick may spend. A seam for the tests."""
    return max(1.0, support_config.retry_interval_seconds() * _BUDGET_FRACTION)


def run_support_sync(_payload: dict) -> dict[str, Any]:
    """Drain what the immediate sends did not complete.

    Returns a summary for the job row: how many of each kind went, and
    whether the deadline cut the batch short.
    """
    if not support_config.intake_url():
        # Belt to the scheduler's braces: the row is not registered at all on
        # an instance with no tracker, so this only catches a stale or manual
        # enqueue. Same posture as `_run_ducklake_maintenance`'s backend
        # re-check.
        return {"skipped": "not_configured"}

    from app.services.support_sender import deliver_comment, deliver_report
    from src.repositories import issue_reports_repo

    repo = issue_reports_repo()
    deadline = time.monotonic() + _tick_budget_seconds()
    summary: dict[str, Any] = {"reports_sent": 0, "comments_sent": 0, "deadline_reached": False}

    # Reports first: a comment cannot land until its report has filed, so
    # doing comments first would spend the window on sends refused locally.
    for row in repo.list_pending_reports(cutover_at=support_config.cutover_at(), limit=_REPORT_BATCH):
        if time.monotonic() >= deadline:
            summary["deadline_reached"] = True
            break
        if deliver_report(str(row["id"])):
            summary["reports_sent"] += 1

    if not summary["deadline_reached"]:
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
        for comment in repo.list_pending_comments(limit=_COMMENT_BATCH):
            if time.monotonic() >= deadline:
                summary["deadline_reached"] = True
                break
            issue_id = str(comment["issue_id"])
            if issue_id in stalled:
                continue
            if deliver_comment(comment):
                summary["comments_sent"] += 1
            else:
                # Not necessarily an error — it may simply be waiting for its
                # report to file. Either way nothing later on this thread can
                # go ahead of it, so skip the rest of this issue's window.
                stalled.add(issue_id)

    if summary["deadline_reached"]:
        logger.info(
            "support-sync stopped at its deadline after %d report(s) and %d comment(s); "
            "the rest stays queued for the next tick",
            summary["reports_sent"],
            summary["comments_sent"],
        )
    return summary
