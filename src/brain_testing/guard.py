from __future__ import annotations

import sqlalchemy as sa

from src.brain_testing.context import current_test_run

SETTING = "agnes.test_run"


def _carry_run(conn: sa.Connection) -> None:
    run_id = current_test_run()
    if run_id is None:
        return
    cursor = conn.connection.cursor()
    try:
        cursor.execute(f"SELECT set_config('{SETTING}', %s, true)", (run_id,))
    finally:
        cursor.close()


def install(engine: sa.Engine) -> None:
    if not sa.event.contains(engine, "begin", _carry_run):
        sa.event.listen(engine, "begin", _carry_run)
