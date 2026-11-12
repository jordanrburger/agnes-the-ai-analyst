"""Rebuild ``usage_turn_days``, the per-day rollup of ``usage_turns`` (migrations
``0393_usage_turn_days``, ``0409_usage_turn_days_model``,
``0418_usage_turn_days_long_prompt`` and ``0428_usage_turn_prompts``), on an
instance whose ``usage_turns`` was too large for the migration to populate in
place, and optionally re-project live telemetry sessions so their turns carry
prompt counts.

Postgres only. Run it once, off-peak, from inside the app container::

    python scripts/backfill_usage_turn_days.py [--batch-size 500] [--reproject-telemetry]
    python scripts/backfill_usage_turn_days.py --reprojection-status
    python scripts/backfill_usage_turn_days.py --stop-reprojection

Recomputes each session file's long-prompt marks and its rollup one batch of
session files at a time, one short transaction per batch, under the same
per-file lock the writers take, so it is
idempotent and safe to interrupt, re-run, or run while sessions are being
processed. Activity reads stay correct throughout: a session file not yet
rolled up is read from ``usage_turns``.

Prompt counts come from the session itself, not from ``usage_turns``, so the
rollup rebuild alone cannot add them. Uploaded sessions get them when the usage
processor re-reads every file after the upgrade. ``--reproject-telemetry``
marks every session that arrived through live telemetry for a full
re-projection, without deleting any usage rows, and queues one
``client-session-reprojection`` job. That job re-projects the marked sessions
in session id order for about 30 seconds, saves its progress in its own row and
queues itself again, so the whole backfill is one job and holds at most one
slot of the worker's light lane, at a priority below every other job there: live projections, webhooks
and every other light-lane job are claimed first, and the backfill only uses a
slot nothing else is waiting for. A session that gets new events meanwhile is
projected by its live job from its latest data, which clears its mark, so the
backfill does not project it again. Until a session is re-read its prompts
count on the day it started, as before the upgrade.

Time: the number of sessions times the instance's time per full projection,
on one slot. Measured locally on Postgres 16 with 20,000 sessions of 28 events
plus five of 2,000 to 10,000 events, nothing else queued: 134 s for the 20,006
sessions (6.7 ms each), 0.04 s to 0.17 s for one of 2,000 to 10,000 events.
A production database with millions of usage rows projects far slower (about
1 s a session has been seen), and a lane busy with live work leaves the
backfill only its idle time: at 1 s a session, 150,000 sessions take about two
days.

Progress: ``--reprojection-status`` prints the job's state and the sessions
re-projected, skipped (already up to date), failed and remaining, and how many
sessions the cursor has passed that are still behind: the failed ones, which
keep their mark until a live projection or the next backfill, and live
sessions waiting for their own projection job. The backfill has drained when
the state is ``done`` with ``remaining 0``. The job and its
progress are also in ``GET /api/v1/jobs?kind=client-session-reprojection``
(admin), and the telemetry health page names a running re-projection as the
reason reports are behind. The counts are saved once a step, so a stop or a
crash can leave them short by one step's sessions; ``remaining`` is counted
fresh each time. Running ``--reproject-telemetry`` again while one is queued or
running queues nothing, and so does a second one started while the first is
still marking sessions. ``--stop-reprojection`` cancels it; a step already
running finishes its 30 seconds and does not queue itself again. The next
``--reproject-telemetry`` resumes where it stopped, and one after a drained
backfill starts a new one.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def _report(job: dict | None) -> None:
    from app.worker.kinds_client_session_projection import REPROJECTION_KIND
    from src.repositories import client_sessions_repo

    if job is None:
        log.info("%s: none has run", REPROJECTION_KIND)
        return
    progress = {**job["payload_json"], **(job["payload_json"].get("result") or {})}
    store = client_sessions_repo()
    remaining = store.count_sessions_behind_after(progress["after"])
    passed = store.projection_backlog()["sessions"] - remaining
    log.info(
        "%s: %s, %d of %d sessions re-projected, %d skipped, %d failed, %d remaining, %d passed but still behind%s",
        REPROJECTION_KIND,
        job["status"],
        progress["projected"],
        progress["total"],
        progress["skipped"],
        progress["failed"],
        remaining,
        passed,
        f" ({job['error']})" if job.get("error") else "",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--batch-size", type=int, default=500, help="session files per transaction")
    parser.add_argument(
        "--reproject-telemetry",
        action="store_true",
        help="also start, or resume, the background re-projection of every live telemetry session",
    )
    parser.add_argument(
        "--reprojection-status", action="store_true", help="print the re-projection's progress and exit"
    )
    parser.add_argument("--stop-reprojection", action="store_true", help="stop the re-projection and exit")
    args = parser.parse_args(argv)
    if args.batch_size <= 0:
        parser.error("--batch-size must be positive")

    from src.repositories import usage_turns_repo
    from src.repository_errors import RequiresPostgresBackend

    try:
        repo = usage_turns_repo()
    except RequiresPostgresBackend as exc:
        log.error("%s: this backfill applies to the Postgres app-state backend only", exc)
        return 2

    from app.worker import kinds_client_session_projection as reprojection

    if args.stop_reprojection:
        log.info("backfill_usage_turn_days: %s", "stopped" if reprojection.stop_reprojection() else "nothing to stop")
    if args.stop_reprojection or args.reprojection_status:
        _report(reprojection.reprojection_job())
        return 0
    if args.reproject_telemetry:
        state, job = reprojection.start_reprojection()
        log.info("backfill_usage_turn_days: telemetry re-projection %s", state)
        _report(job)

    started = time.monotonic()
    rebuilt = repo.rebuild_turn_days(batch_size=args.batch_size)
    log.info("backfill_usage_turn_days: rolled up %d session files in %.0fs", rebuilt, time.monotonic() - started)
    return 0


if __name__ == "__main__":
    sys.exit(main())
