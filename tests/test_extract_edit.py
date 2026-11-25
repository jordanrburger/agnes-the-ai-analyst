import os
import subprocess
import sys
import textwrap
from pathlib import Path

import duckdb
import pytest

from src.extract_edit import edit_extract


def _db_with_uncheckpointed_row(db_file: Path) -> Path:
    script = f"""
        import duckdb, os
        conn = duckdb.connect({str(db_file)!r})
        conn.execute("CREATE TABLE t (id INTEGER)")
        conn.execute("INSERT INTO t VALUES (1)")
        conn.execute("CHECKPOINT")
        conn.execute("SET checkpoint_threshold = '10GB'")
        conn.execute("INSERT INTO t VALUES (2)")
        os._exit(0)
    """
    subprocess.run([sys.executable, "-c", textwrap.dedent(script)], check=True)
    wal = db_file.with_name(f"{db_file.name}.wal")
    assert wal.stat().st_size > 0
    return wal


def _ids(db_file: Path) -> list[int]:
    conn = duckdb.connect(str(db_file), read_only=True)
    try:
        return [row[0] for row in conn.execute("SELECT id FROM t ORDER BY id").fetchall()]
    finally:
        conn.close()


class _PublishFailed(OSError):
    pass


def test_failed_publish_keeps_the_rows_only_the_live_wal_holds(tmp_path, monkeypatch):
    db_file = tmp_path / "extract.duckdb"
    wal = _db_with_uncheckpointed_row(db_file)
    real_replace = os.replace

    def failing_publish(src, dst, *args, **kwargs):
        if Path(dst) == db_file:
            raise _PublishFailed(28, "No space left on device")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", failing_publish)
    with pytest.raises(_PublishFailed), edit_extract(db_file) as conn:
        conn.execute("INSERT INTO t VALUES (3)")
    monkeypatch.setattr(os, "replace", real_replace)

    assert wal.exists()
    assert _ids(db_file) == [1, 2]

    with edit_extract(db_file) as conn:
        conn.execute("INSERT INTO t VALUES (3)")

    assert _ids(db_file) == [1, 2, 3]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["extract.duckdb"]
