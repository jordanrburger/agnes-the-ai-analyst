from __future__ import annotations

import logging
import time

import sqlalchemy as sa

from src.repositories import usage_turns_repo, use_pg

SLICE = 5000
BUDGET_SECONDS = 20.0
PROCESSOR = "usage_turn_days_complete"
logger = logging.getLogger(__name__)


def _cursor(engine) -> tuple[str, bool]:
    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT file_hash, items_extracted FROM session_processor_state "
                "WHERE processor_name = :p AND session_file = '__rollup__'"
            ),
            {"p": PROCESSOR},
        ).fetchone()
    if row is None:
        return "", False
    return row[0] or "", bool(row[1])


def _save_cursor(engine, after: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                INSERT INTO session_processor_state
                    (processor_name, session_file, username, processed_at, items_extracted, file_hash)
                VALUES (:p, '__rollup__', 'system', now(), 0, :after)
                ON CONFLICT (processor_name, session_file) DO UPDATE SET
                    processed_at = EXCLUDED.processed_at,
                    file_hash = EXCLUDED.file_hash
                WHERE session_processor_state.items_extracted = 0
                """
            ),
            {"p": PROCESSOR, "after": after},
        )


def run_usage_turn_days_check(payload: dict) -> dict:
    if not use_pg():
        return {"skipped": "not_postgres"}
    repo = usage_turns_repo()
    engine = repo._engine
    after, complete = _cursor(engine)
    if complete:
        return {"complete": True}
    deadline = time.monotonic() + BUDGET_SECONDS
    rolled_up = 0
    while True:
        missing, last = repo.turn_files_without_rollup(after, SLICE)
        if missing:
            rolled_up += repo.roll_up_files(missing)
            logger.info("usage_turn_days: rolled up %d session files that had no per-day rows", len(missing))
        if last is None:
            repo.mark_turn_rollup_complete()
            return {"complete": True, "rolled_up": rolled_up}
        after = last
        _save_cursor(engine, after)
        if time.monotonic() >= deadline:
            return {"complete": False, "cursor": after, "rolled_up": rolled_up}
