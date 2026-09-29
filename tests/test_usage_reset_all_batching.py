"""UsageRepository.reset_all must not crash the DuckDB app-state backend
on a large usage_events table — and must not silently leave rows behind
while doing so.

Two separate bugs, both only visible at real scale:

1. A single DELETE that (nearly) empties a large usage_events table (6
   secondary ART indexes: session, ref, skill, tool, user_id, user_time)
   crashed DuckDB 1.5.2 at the NEXT CHECKPOINT — SIGTRAP, shell exit 133 —
   once the table held a few hundred thousand rows (reproduced 3/3 at
   300,000 and 1,000,000 rows; TRUNCATE crashed identically, ruling it out
   as a fix). Draining usage_events in bounded batches with a CHECKPOINT
   after each avoids it, but ONLY when that CHECKPOINT runs on a
   freshly-taken cursor: checkpointing through the same cursor reused for
   the deletes does not crash, but measured 989s and then 2670s (climbing)
   for one 300,000-row reset instead of ~7s — its own regression for a
   synchronous admin action.
2. Once batching was in place, a batch could come back SHORT of the
   requested size while real rows remained (reproduced: 200,000 rows on
   the table, the batch query returning 22,880, then 0, on the same
   connection, with no crash and no exception — the process just quietly
   stopped short of a full reset). Traced to the batch-selection
   subquery's ``ORDER BY (occurred_at, id)``; an unordered ``SELECT id
   ... LIMIT ?`` did not reproduce it in any trial, and ``reset_all``
   never needed the ordering (it deletes everything, not a cutoff-based
   subset). ``test_reset_all_does_not_crash_a_large_usage_events_table``
   below asserts on the post-reset row count specifically so a regression
   back to either bug shows up as a clean, named test failure rather than
   a silent gap.
3. A CHECKPOINT can be REFUSED, not just crash: DuckDB raises
   ``duckdb.TransactionException`` ("there are other write transactions
   active") when another write transaction is concurrently open —
   ``checkpoint_system_db`` already treats this as expected and non-fatal
   under load. The batch loop's own CHECKPOINT call did not, so a refusal
   on any batch aborted ``reset_all`` entirely, out of the middle of the
   loop — events already deleted stay deleted while
   ``session_processor_state`` and the rollup tables are never reached
   (Devin review on #3042). The loop now treats a refused CHECKPOINT the
   same way ``checkpoint_system_db`` does: log and move on to the next
   batch, never abort the reset over it.

See ``UsageRepository.reset_all``'s docstring for the full mechanism and
``changelog.d/`` for the summary.
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

_CHILD = str(Path(__file__).parent / "_usage_reset_all_batching_child.py")

# Comfortably above the measured 150,000-200,000 crash boundary (see the
# module docstring) and matching the bug's own repro scale, without
# paying for a full 1,000,000-row seed on every CI run.
_ROW_COUNT = 300_000


@pytest.mark.slow
def test_reset_all_does_not_crash_a_large_usage_events_table(tmp_path):
    data_dir = str(tmp_path)

    seed_proc = subprocess.run(
        [sys.executable, _CHILD, "seed", data_dir, str(_ROW_COUNT)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert seed_proc.returncode == 0 and "SEED_OK" in seed_proc.stdout, (
        f"seed failed: stdout={seed_proc.stdout!r} stderr={seed_proc.stderr[-2000:]!r}"
    )

    try:
        reset_proc = subprocess.run(
            [sys.executable, _CHILD, "reset", data_dir],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        pytest.fail(
            f"reset_all did not finish within {exc.timeout}s — historically, checkpointing through "
            "the same cursor used for the deletes (instead of a fresh one) does not crash but degrades "
            "to minutes per call; see this module's docstring"
        )

    assert reset_proc.returncode == 0, (
        f"reset_all crashed the child process (returncode={reset_proc.returncode}; a negative value is "
        f"-signal, e.g. -5 == SIGTRAP); stdout={reset_proc.stdout!r} stderr={reset_proc.stderr[-2000:]!r}"
    )
    assert f"RESULT_OK {_ROW_COUNT}" in reset_proc.stdout, reset_proc.stdout


def test_reset_all_spans_multiple_batches_correctly(tmp_path, monkeypatch):
    """The events-deletion loop's own termination logic — "fewer rows came
    back than the batch size means this was the last one" — is the part
    most likely to regress into an off-by-one: dropping the final
    partial batch, double-counting a batch, or looping forever on an
    exact multiple. A batch size of 50,000 would hide a miscount of a
    handful of rows inside a 300,000-row seed; shrinking it to 3 forces 3
    iterations (3 + 3 + 1) over a small, hand-countable seed instead.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.db import close_system_db, get_system_db
    from src.repositories.usage import UsageRepository

    monkeypatch.setattr(UsageRepository, "_EVENTS_RESET_BATCH_SIZE", 3)

    conn = get_system_db()
    repo = UsageRepository(conn)
    now = datetime.now(UTC)
    for i in range(7):
        repo.upsert_events(
            [
                {
                    "id": f"batch-evt-{i}",
                    "session_id": "s1",
                    "session_file": "batch/s1.jsonl",
                    "username": "batcher",
                    "event_type": "tool",
                    "tool_name": "Read",
                    "is_error": False,
                    "source": "curated",
                    "occurred_at": now,
                    "user_id": "uid-batcher",
                }
            ],
            processor_version=1,
        )
    assert repo.count_events() == 7

    counts = repo.reset_all()

    assert counts["events"] == 7
    assert repo.count_events() == 0
    close_system_db()


def test_reset_all_survives_a_refused_checkpoint(tmp_path, monkeypatch):
    """Devin review on #3042: a CHECKPOINT can be REFUSED (DuckDB raises
    ``duckdb.TransactionException``, not a crash) while another write
    transaction is concurrently open on the shared connection — an
    ordinary, expected condition under load that ``checkpoint_system_db``
    already tolerates (its own docstring: "refusal is expected... simply
    means the next tick retries"). ``reset_all`` must tolerate it the same
    way: a refused CHECKPOINT on one batch must not abort the reset with
    events already deleted and session_processor_state/rollups untouched.

    A single-row write held open does not reliably reproduce the refusal
    (verified separately); this holds an uncommitted UPDATE over several
    existing rows in a table ``reset_all`` never touches, so the busy
    transaction cannot also block reset_all's own deletes and confound
    what this test is isolating.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src.db import close_system_db, get_system_db
    from src.repositories.usage import UsageRepository

    monkeypatch.setattr(UsageRepository, "_EVENTS_RESET_BATCH_SIZE", 3)

    conn = get_system_db()
    repo = UsageRepository(conn)
    now = datetime.now(UTC)
    for i in range(7):
        repo.upsert_events(
            [
                {
                    "id": f"busy-evt-{i}",
                    "session_id": "s1",
                    "session_file": "busy/s1.jsonl",
                    "username": "busy",
                    "event_type": "tool",
                    "tool_name": "Read",
                    "is_error": False,
                    "source": "curated",
                    "occurred_at": now,
                    "user_id": "uid-busy",
                }
            ],
            processor_version=1,
        )
    assert repo.count_events() == 7

    busy = conn.cursor()
    busy.execute("CREATE TABLE _busy_txn_marker (id INTEGER)")
    busy.execute("INSERT INTO _busy_txn_marker SELECT * FROM range(0, 5)")
    busy.execute("BEGIN TRANSACTION")
    busy.execute("UPDATE _busy_txn_marker SET id = id + 1")
    try:
        counts = repo.reset_all()
    finally:
        busy.execute("ROLLBACK")

    assert counts["events"] == 7
    assert repo.count_events() == 0
    close_system_db()
