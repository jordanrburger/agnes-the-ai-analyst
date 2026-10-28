from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg.test_workflows_pg import (  # noqa: F401
    _activate,
    _artifacts_env,
    _running_run,
    _save,
    svc,
)

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]
PREVIOUS = "0422_mcp_source_instructions"


def test_downgrade_keeps_phone_call_reservations_as_model_call_and_upgrade_restores_the_table(
    pg_engine_at_head,
    svc,  # noqa: F811
):
    from alembic import command
    from alembic.config import Config

    from src.repositories import workflow_budget_repo

    run = _running_run(_activate(_save(svc)))
    reservation = workflow_budget_repo().reserve(
        root_run_id=run["root_run_id"], run_id=run["id"], invocation_id="inv", kind="phone_call", bound_usd=Decimal(1)
    )
    assert reservation is not None
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine_at_head.url)
    command.downgrade(cfg, PREVIOUS)
    with pg_engine_at_head.connect() as conn:
        kind = conn.execute(
            sa.text("SELECT kind FROM workflow_budget_reservations WHERE id = :id"), {"id": reservation}
        ).scalar()
        tables = sa.inspect(conn).get_table_names()
    assert kind == "model_call" and "voice_outbound_calls" not in tables
    command.upgrade(cfg, "head")
    assert "voice_outbound_calls" in sa.inspect(pg_engine_at_head).get_table_names()
