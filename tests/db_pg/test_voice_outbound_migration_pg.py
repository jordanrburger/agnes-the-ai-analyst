from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]
PREVIOUS = "0425_cant_answer_reports"


def test_downgrade_keeps_phone_call_reservations_as_model_call_and_upgrade_restores_the_table(pg_engine):
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "heads")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            sa.text(
                "INSERT INTO workflow_budget_reservations (id, root_run_id, run_id, invocation_id, kind, reserved_usd) "
                "VALUES ('wfb-phone', 'run-x', 'run-x', 'inv-x', 'phone_call', 1)"
            )
        )
    command.downgrade(cfg, PREVIOUS)
    with pg_engine.connect() as conn:
        kind = conn.execute(sa.text("SELECT kind FROM workflow_budget_reservations WHERE id = 'wfb-phone'")).scalar()
        tables = sa.inspect(conn).get_table_names()
    assert kind == "model_call" and "voice_outbound_calls" not in tables
    command.upgrade(cfg, "heads")
    assert "voice_outbound_calls" in sa.inspect(pg_engine).get_table_names()
