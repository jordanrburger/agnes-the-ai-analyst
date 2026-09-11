"""Reconstruct ``agent_runs`` history from the ``jobs`` table.

``agent_runs`` (migration ``0121_agent_runs``, wave 1 of
``docs/superpowers/specs/2026-09-09-agent-operations-surface-design.md``) is
written going forward by the dispatch and worker paths. This script fills in
what happened BEFORE it existed, so an instance's runs page does not open
empty on an agent that has been running nightly for months.

Postgres only. Run it once, from inside the app container, where the
database URL resolves exactly as the app resolves it
(``instance.yaml::database.url``, else ``DATABASE_URL``, else the legacy
``AGNES_DB_URL`` — ``src.db_pg._resolve_url``)::

    python scripts/backfill_agent_runs.py [--batch-size 500] [--sleep 0.0] [--dry-run]

**What it can and cannot recover.** Every ``agent_response`` job row carries
the prompt, the owner, the agent, and — once complete — the handler's
``payload_json['result']`` (``{answer, session_id, usage}``); a
schedule-triggered job additionally carries
``payload_json['metadata']['schedule_id']``. That is enough for a faithful
row. What is NOT recoverable is anything the job never stored: a reconstructed
run has no per-run ``cost_usd`` (the model at the time is not recorded on the
job, and pricing a run against today's pinned model would invent a number),
and its ``started_at`` is the job's ``created_at`` rather than the moment the
turn actually began. Reconstructed rows are therefore marked
``outcome_json.backfilled = true`` so a surface can say so rather than
implying Agnes always knew.

Idempotent: only jobs with no ``agent_runs`` row are touched, so it is safe
to interrupt and re-run, and a no-op once everything is populated. One short
transaction per batch — never a long lock.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import uuid

import sqlalchemy as sa
from sqlalchemy.engine import Engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 500
_PROGRESS_EVERY_BATCHES = 10

#: `jobs.status` -> `agent_runs.status`. The success value is `done`: that
#: is what `JobsRepository.complete()` writes, while `completed` exists only
#: in the public job serialization — filtering on the API's word here meant
#: every successful historical run was silently skipped and only failures
#: were ever reconstructed.
#:
#: A job still queued/running when the backfill runs is deliberately skipped
#: rather than guessed at: the live worker path will close it if it is
#: genuinely in flight, and inventing a terminal status would be a lie that
#: outlives the run.
_STATUS_MAP = {"done": "succeeded", "failed": "failed"}

_NEXT_BATCH_SQL = sa.text(
    """
    SELECT j.id, j.status, j.payload_json, j.created_at, j.updated_at, j.error
      FROM jobs j
     WHERE j.kind = 'agent_response'
       AND j.id > :after
       AND j.status IN ('done', 'failed')
       AND NOT EXISTS (SELECT 1 FROM agent_runs r WHERE r.job_id = j.id)
     ORDER BY j.id
     LIMIT :batch_size
    """
)

_INSERT_SQL = sa.text(
    """
    INSERT INTO agent_runs
      (id, agent_id, owner_user_id, trigger_kind, trigger_ref, prompt, job_id,
       session_id, status, summary, outcome_json, error_code, error_message,
       tokens_input, tokens_output, tokens_cache_read, tokens_cache_creation,
       started_at, finished_at, duration_ms)
    VALUES
      (:id, :agent_id, :owner_user_id, :trigger_kind, :trigger_ref, :prompt, :job_id,
       :session_id, :status, :summary, CAST(:outcome_json AS JSON), :error_code, :error_message,
       :tokens_input, :tokens_output, :tokens_cache_read, :tokens_cache_creation,
       :started_at, :finished_at, :duration_ms)
    """
)


def _row_params(job: sa.Row) -> dict | None:
    """Map one ``agent_response`` job row to ``agent_runs`` insert params.

    ``None`` when the job cannot honestly become a run — a payload with no
    agent or no owner is not a run we can attribute, and inventing an owner
    would put someone else's history on a stranger's page.
    """
    from src.agent_runs import summarize_answer

    payload = job.payload_json or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            return None
    agent_id = payload.get("agent_id")
    owner_user_id = payload.get("owner_user_id")
    if not agent_id or not owner_user_id:
        return None

    status = _STATUS_MAP.get(job.status)
    if status is None:
        return None

    metadata = payload.get("metadata") or {}
    schedule_id = metadata.get("schedule_id")
    result = payload.get("result") or {}
    usage = result.get("usage") or {}

    started_at = job.created_at
    finished_at = job.updated_at
    duration_ms = None
    if started_at is not None and finished_at is not None:
        duration_ms = int((finished_at - started_at).total_seconds() * 1000)

    return {
        "id": f"run_{uuid.uuid4().hex[:16]}",
        "agent_id": agent_id,
        "owner_user_id": owner_user_id,
        # `metadata.trigger == 'agent_schedule'` is what the schedules sweep
        # has always stamped; anything else came in through the public
        # endpoint, which we cannot tell apart from a manual run after the
        # fact, so it takes the honest broader label.
        "trigger_kind": "schedule" if schedule_id else "api",
        "trigger_ref": schedule_id,
        # Historic jobs only ever stored the MODEL-EFFECTIVE prompt, so a
        # backfilled structured-output run carries the schema directive that
        # a live run (which records the caller's own input) does not. The
        # caller's text is the head of it either way; there is nothing to
        # reconstruct it from here, and dropping the row would be worse.
        "prompt": payload.get("prompt") or "",
        "job_id": job.id,
        "session_id": result.get("session_id") or payload.get("chat_id"),
        "status": status,
        "summary": summarize_answer(result.get("answer")),
        "outcome_json": json.dumps({"backfilled": True}),
        "error_code": "job_failed" if status == "failed" else None,
        "error_message": job.error if status == "failed" else None,
        "tokens_input": usage.get("input"),
        "tokens_output": usage.get("output"),
        "tokens_cache_read": usage.get("cache_read"),
        "tokens_cache_creation": usage.get("cache_creation"),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": duration_ms,
    }


def backfill(
    engine: Engine, *, batch_size: int = DEFAULT_BATCH_SIZE, sleep_seconds: float = 0.0, dry_run: bool = False
) -> int:
    """Insert an ``agent_runs`` row for every terminal ``agent_response`` job
    that has none; return how many were written (or would be, under
    ``dry_run``). Keyset-paginated by ``jobs.id`` so each batch is an
    index-ordered slice."""
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if sleep_seconds < 0:
        raise ValueError("sleep_seconds must not be negative")

    after = ""
    total = 0
    skipped = 0
    batches = 0
    started = time.monotonic()
    while True:
        with engine.connect() as conn:
            jobs = conn.execute(_NEXT_BATCH_SQL, {"after": after, "batch_size": batch_size}).all()
        if not jobs:
            break
        params = []
        for job in jobs:
            mapped = _row_params(job)
            if mapped is None:
                skipped += 1
                continue
            params.append(mapped)
        if params and not dry_run:
            with engine.begin() as conn:
                conn.execute(_INSERT_SQL, params)
        total += len(params)
        after = jobs[-1].id
        batches += 1
        if batches % _PROGRESS_EVERY_BATCHES == 0:
            log.info(
                "backfill_agent_runs: %d run(s) written, %d skipped, %d batches (%.0fs), last job %s",
                total,
                skipped,
                batches,
                time.monotonic() - started,
                after,
            )
        if sleep_seconds > 0:
            time.sleep(sleep_seconds)

    log.info(
        "backfill_agent_runs: %s — %d run(s) %s, %d job(s) skipped as unattributable, %d batches (%.0fs)",
        "dry run" if dry_run else "done",
        total,
        "would be written" if dry_run else "written",
        skipped,
        batches,
        time.monotonic() - started,
    )
    return total


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="jobs per transaction")
    parser.add_argument("--sleep", type=float, default=0.0, help="seconds to pause between batches")
    parser.add_argument("--dry-run", action="store_true", help="report what would be written, write nothing")
    args = parser.parse_args(argv)

    if args.batch_size <= 0 or args.sleep < 0:
        parser.error("--batch-size must be positive and --sleep must not be negative")

    from src.db_pg import get_engine

    try:
        engine = get_engine()
    except RuntimeError as exc:
        log.error("%s — agent_runs is a Postgres-only table, so this backfill needs the PG backend", exc)
        return 2

    backfill(engine, batch_size=args.batch_size, sleep_seconds=args.sleep, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
