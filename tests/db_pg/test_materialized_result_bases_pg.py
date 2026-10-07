from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO table_registry (id, name, source_type, query_mode) "
                "VALUES ('bq.ops.mat', 'mat', 'bigquery', 'materialized')"
            )
        )

    from src.repositories.materialized_result_bases_pg import MaterializedResultBasesPgRepository

    return MaterializedResultBasesPgRepository(pg_engine)


def test_a_record_round_trips_and_is_replaced(repo):
    repo.put("bq.ops.mat", [["p", "ops", "a"]])
    assert repo.get("bq.ops.mat")["source_bases"] == [["p", "ops", "a"]]

    repo.put("bq.ops.mat", None)
    found = repo.get("bq.ops.mat")
    assert found is not None
    assert found["source_bases"] is None


def test_a_forgotten_record_is_absent(repo):
    repo.put("bq.ops.mat", [["p", "ops", "a"]])
    repo.delete("bq.ops.mat")

    assert repo.get("bq.ops.mat") is None


def test_the_record_goes_with_its_registry_row(repo, pg_engine):
    repo.put("bq.ops.mat", [["p", "ops", "a"]])
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM table_registry WHERE id = 'bq.ops.mat'"))

    assert repo.get("bq.ops.mat") is None

