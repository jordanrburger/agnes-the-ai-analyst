import subprocess
import sys
from datetime import date, timedelta

import duckdb
import pytest

from connectors.claude_enterprise import extractor as ex

SETTINGS = {"api_key": "k", "base_url": "https://api.anthropic.com", "backfill_days": 10, "refresh_days": 2}
TABLE = "claude_enterprise_usage_daily"


class FakeClient:
    def __init__(self, empty: bool = False):
        self.empty = empty
        self.starts: list[date] = []

    def close(self):
        pass

    def usage_rows(self, start, end):
        self.starts.append(start)
        if self.empty:
            return []
        rows = []
        day = start
        while day < end:
            rows.append(
                {
                    "starting_at": f"{day}T00:00:00Z",
                    "group": {
                        "actor": {"type": "user_actor", "email_address": "A@x.com", "user_id": "u1"},
                        "product": "chat",
                        "model": "m",
                    },
                    "usage": {"total_tokens": 10},
                }
            )
            day += timedelta(days=1)
        return rows


def run(out, client, today):
    return ex.materialize_query(
        TABLE,
        output_dir=str(out),
        source_table="usage_daily",
        settings=SETTINGS,
        client_factory=lambda s: client,
        today=today,
    )


def stored_days(out):
    conn = duckdb.connect(str(out / "extract.duckdb"), read_only=True)
    try:
        return [r[0] for r in conn.execute(f"SELECT date FROM {TABLE} ORDER BY date").fetchall()]
    finally:
        conn.close()


def test_a_pause_longer_than_the_refresh_window_is_caught_up(tmp_path):
    run(tmp_path, FakeClient(), date(2026, 11, 10))
    client = FakeClient()
    run(tmp_path, client, date(2026, 11, 20))
    days = stored_days(tmp_path)
    assert client.starts == [date(2026, 11, 11)]
    assert days == [date(2026, 10, 31) + timedelta(days=n) for n in range(21)]


def test_an_empty_answer_keeps_the_stored_rows(tmp_path):
    run(tmp_path, FakeClient(), date(2026, 11, 10))
    before = stored_days(tmp_path)
    run(tmp_path, FakeClient(empty=True), date(2026, 11, 11))
    assert stored_days(tmp_path) == before


def test_a_failing_client_does_not_leave_the_table_locked(tmp_path):
    def broken(_settings):
        raise RuntimeError("no client")

    with pytest.raises(RuntimeError):
        ex.materialize_query(
            TABLE,
            output_dir=str(tmp_path),
            source_table="usage_daily",
            settings=SETTINGS,
            client_factory=broken,
            today=date(2026, 11, 10),
        )
    run(tmp_path, FakeClient(), date(2026, 11, 10))


def test_a_reader_holding_the_extract_does_not_block_the_write(tmp_path):
    run(tmp_path, FakeClient(), date(2026, 11, 10))
    extract = tmp_path / "extract.duckdb"
    reader = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import duckdb, sys\n"
            "conn = duckdb.connect(sys.argv[1], read_only=True)\n"
            "conn.execute('SELECT 1').fetchall()\n"
            "print('ready', flush=True)\n"
            "sys.stdin.read()",
            str(extract),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert reader.stdout.readline().strip() == "ready"
        ex.materialize_query(
            "claude_enterprise_usage_daily_copy",
            output_dir=str(tmp_path),
            source_table="usage_daily",
            settings=SETTINGS,
            client_factory=lambda s: FakeClient(),
            today=date(2026, 11, 11),
        )
        assert reader.poll() is None
    finally:
        reader.kill()
        reader.wait()
    conn = duckdb.connect(str(extract), read_only=True)
    try:
        registered = conn.execute("SELECT table_name FROM _meta ORDER BY table_name").fetchall()
        copied = conn.execute("SELECT max(date) FROM claude_enterprise_usage_daily_copy").fetchone()[0]
    finally:
        conn.close()
    assert registered == [(TABLE,), ("claude_enterprise_usage_daily_copy",)]
    assert copied == date(2026, 11, 11)


def test_the_first_week_re_reads_the_whole_previous_month():
    assert ex.refresh_start(date(2026, 6, 7), 2) == date(2026, 5, 1)
    assert ex.refresh_start(date(2026, 6, 20), 2) == date(2026, 6, 18)
