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
        checkpoint_system_db()
        remaining = conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
        if remaining != 0:
            print(f"RESULT_FAIL usage_events not empty after reset_all: {remaining} rows remain")
            return 1
        close_system_db()
        print(f"RESULT_OK {result.get('events')}")
        return 0
    except Exception as e:  # noqa: BLE001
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
