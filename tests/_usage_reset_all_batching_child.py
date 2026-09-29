"""Child process for tests/test_usage_reset_all_batching.py.

Not a test module itself (no `test_*` prefix, not collected by pytest).

Two subcommands, run as two SEPARATE processes by the parent test — a
fresh process for `reset` means the CHECKPOINT that crashed in
production runs against a WAL/on-disk state rebuilt from what `seed`
checkpointed to disk, not against any in-memory state left over from the
insert, matching how the real bug surfaced (a scheduled write, then the
app's own periodic checkpoint tick, in different process lifetimes):

- `seed <data_dir> <n_rows>`: bulk-inserts n_rows into usage_events (not
  through the real ingestion path — this only needs a table with the
  real schema and its 6 secondary indexes), checkpoints, closes.
- `reset <data_dir>`: opens data_dir, calls
  UsageRepository.reset_all(), checkpoints again (the historically
  crashing step), and verifies usage_events is empty. Prints
  `RESULT_OK <events_deleted>` or `RESULT_FAIL <reason>`.

Run as a subprocess deliberately: a regression here brings the PROCESS
down (SIGTRAP), and pytest must survive to report that rather than dying
with it.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _cmd_seed(data_dir: str, n_rows: int) -> int:
    os.environ["DATA_DIR"] = data_dir
    from src.db import close_system_db, get_system_db

    conn = get_system_db()
    conn.execute(
        f"""
        INSERT INTO usage_events
          (id, session_id, session_file, username, event_type, tool_name, is_error,
           source, occurred_at, processor_version, user_id)
        SELECT
          'e' || i::VARCHAR,
          's' || (i // 40)::VARCHAR,
          'sess/s' || (i // 40)::VARCHAR || '.jsonl',
          'user' || (i % 50)::VARCHAR,
          'tool', 'Read', FALSE, 'curated',
          TIMESTAMP '2020-01-01' + INTERVAL (i) MINUTE,
          1, 'uid' || (i % 50)::VARCHAR
        FROM range(0, {n_rows}) AS t(i)
        """
    )
    close_system_db()
    print(f"SEED_OK {n_rows}")
    return 0


def _cmd_reset(data_dir: str) -> int:
    os.environ["DATA_DIR"] = data_dir
    from src.db import checkpoint_system_db, close_system_db, get_system_db
    from src.repositories.usage import UsageRepository

    conn = get_system_db()
    repo = UsageRepository(conn)
    try:
        result = repo.reset_all(clear_processors=["usage"])
        checkpoint_system_db()  # the historically-crashing step
        remaining = conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
        if remaining != 0:
            print(f"RESULT_FAIL usage_events not empty after reset_all: {remaining} rows remain")
            return 1
        close_system_db()
        print(f"RESULT_OK {result.get('events')}")
        return 0
    except Exception as e:  # noqa: BLE001 - reporting to parent, not re-raising
        print(f"RESULT_FAIL {type(e).__name__}: {e}")
        return 1


def main() -> int:
    mode = sys.argv[1]
    if mode == "seed":
        return _cmd_seed(sys.argv[2], int(sys.argv[3]))
    if mode == "reset":
        return _cmd_reset(sys.argv[2])
    print(f"RESULT_FAIL unknown mode {mode!r}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
