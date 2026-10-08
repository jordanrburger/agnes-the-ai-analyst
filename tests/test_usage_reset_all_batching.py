from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

_CHILD = str(Path(__file__).parent / "_usage_reset_all_batching_child.py")

_ROW_COUNT = 200_000


@pytest.mark.slow
@pytest.mark.timeout(180)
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
        pytest.fail(f"reset_all did not finish within {exc.timeout}s")

    assert reset_proc.returncode == 0, (
        f"reset_all crashed the child process (returncode={reset_proc.returncode}); "
        f"stdout={reset_proc.stdout!r} stderr={reset_proc.stderr[-2000:]!r}"
    )
    assert f"RESULT_OK {_ROW_COUNT}" in reset_proc.stdout, reset_proc.stdout


def test_reset_all_spans_multiple_batches_correctly(tmp_path, monkeypatch):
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
