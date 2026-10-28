"""Rebuild ``usage_turn_days``, the per-day rollup of ``usage_turns`` (migrations
``0393_usage_turn_days``, ``0409_usage_turn_days_model``,
``0418_usage_turn_days_long_prompt`` and ``0425_usage_turn_prompts``), on an
instance whose ``usage_turns`` was too large for the migration to populate in
place, and optionally re-project live telemetry sessions so their turns carry
prompt counts.

Postgres only. Run it once, off-peak, from inside the app container::

    python scripts/backfill_usage_turn_days.py [--batch-size 500] [--reproject-telemetry]

Recomputes each session file's long-prompt marks and its rollup one batch of
session files at a time, one short transaction per batch, under the same
per-file lock the writers take, so it is
idempotent and safe to interrupt, re-run, or run while sessions are being
processed. Activity reads stay correct throughout: a session file not yet
rolled up is read from ``usage_turns``.

Prompt counts come from the session itself, not from ``usage_turns``, so the
rollup rebuild alone cannot add them. Uploaded sessions get them when the usage
processor re-reads every file after the upgrade. ``--reproject-telemetry``
queues a full re-projection of every session that arrived through live
telemetry, the requeue ``agnes admin telemetry reprocess`` does, paced by each
session's size and without deleting any usage rows first. Until a session is re-read its prompts count on
the day it started, as before the upgrade.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--batch-size", type=int, default=500, help="session files per transaction")
    parser.add_argument(
        "--reproject-telemetry",
        action="store_true",
        help="also queue a full re-projection of every live telemetry session",
    )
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

    if args.reproject_telemetry:
        from app.worker.kinds_client_session_projection import requeue_all_projections

        queued, failed = requeue_all_projections(paced=True)
        log.info("backfill_usage_turn_days: queued %d telemetry re-projections, %d failed", queued, failed)

    started = time.monotonic()
    rebuilt = repo.rebuild_turn_days(batch_size=args.batch_size)
    log.info("backfill_usage_turn_days: rolled up %d session files in %.0fs", rebuilt, time.monotonic() - started)
    return 0


if __name__ == "__main__":
    sys.exit(main())
