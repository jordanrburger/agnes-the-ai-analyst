from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg_only

SERVICE_BASE = ["data-prj", "ops", "svc_src"]
PASSTHROUGH_BASE = ["data-prj", "fin", "ue_src"]
MAT = "bq.ops.mat"


@pytest.fixture
def lineage_pg(state_backend, tmp_path, monkeypatch, pg_engine):
    if state_backend != "pg":
        pytest.skip("the stored-result record is Postgres-only")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    from src.repositories import source_connections_repo, table_registry_repo
    from src.source_access import modes

    modes.reset_enforcement_cache()
    source_connections_repo().create(
        id="bq",
        name="bq",
        source_type="bigquery",
        config={"project": "data-prj", "enforcement_mode": "service"},
        token_env=None,
        is_default=True,
    )
    registry = table_registry_repo()
    registry.register(
        id="bq.fin.ue",
        name="ue",
        source_type="bigquery",
        bucket="fin",
        source_table="ue_src",
        query_mode="remote",
    )
    registry.set_enforcement_mode("bq.fin.ue", "passthrough")
    registry.register(
        id=MAT,
        name="mat",
        source_type="bigquery",
        bucket="ops",
        source_table="mat",
        query_mode="materialized",
        source_query="SELECT * FROM `data-prj.ops.svc_src`",
        sync_schedule="every 1m",
    )
    yield
    modes.reset_enforcement_cache()


def _withheld() -> bool:
    from src.repositories import table_registry_repo
    from src.source_access import modes, stored_results

    modes.forget_request_snapshot()
    return stored_results.materialized_withheld(table_registry_repo().get(MAT))


def _record(bases) -> None:
    from src.repositories import materialized_result_bases_repo

    materialized_result_bases_repo().put(MAT, bases)


def _stored():
    from src.repositories import materialized_result_bases_repo

    return (materialized_result_bases_repo().get(MAT) or {}).get("source_bases")


def _run_pass(monkeypatch, materialize) -> dict:
    from app.api import sync as sync_module

    monkeypatch.setattr(sync_module, "_materialize_table", materialize)
    return sync_module._run_materialized_pass(None, object(), source_type="bigquery")


def test_a_service_only_table_stays_served_throughout_its_own_run(lineage_pg, monkeypatch):
    _record([SERVICE_BASE])
    seen: list[tuple[str, bool]] = []

    def _materialize(**kwargs):
        seen.append(("running", _withheld()))
        if kwargs.get("lineage") is not None:
            kwargs["lineage"].before_publish([SERVICE_BASE])
        seen.append(("recorded before publish", _withheld()))
        if kwargs.get("lineage") is not None:
            kwargs["lineage"].after_publish([SERVICE_BASE])
        return {
            "rows": 1,
            "size_bytes": 1,
            "hash": "h",
            "query_mode": "materialized",
            "source_bases": [SERVICE_BASE],
        }

    summary = _run_pass(monkeypatch, _materialize)

    assert summary["errors"] == []
    assert seen == [("running", False), ("recorded before publish", False)]
    assert _withheld() is False
    assert _stored() == [SERVICE_BASE]


def test_a_failed_run_keeps_the_previous_record(lineage_pg, monkeypatch):
    _record([SERVICE_BASE])

    def _materialize(**kwargs):
        raise RuntimeError("BigQuery dry run unavailable")

    summary = _run_pass(monkeypatch, _materialize)

    assert summary["errors"]
    assert _stored() == [SERVICE_BASE]
    assert _withheld() is False


def test_new_sql_over_a_passthrough_table_is_withheld_from_the_pre_publish_write(
    lineage_pg,
):
    from src.source_access.stored_results import MaterializedLineage

    _record([SERVICE_BASE])
    lineage = MaterializedLineage(MAT)

    lineage.before_publish([PASSTHROUGH_BASE])

    assert _stored() == [PASSTHROUGH_BASE, SERVICE_BASE]
    assert _withheld() is True

    lineage.after_publish([PASSTHROUGH_BASE])

    assert _stored() == [PASSTHROUGH_BASE]
    assert _withheld() is True


def test_a_failed_narrowing_write_over_withholds_never_under(lineage_pg, monkeypatch):
    from src.repositories import materialized_result_bases_pg
    from src.source_access.stored_results import MaterializedLineage

    _record([PASSTHROUGH_BASE])
    lineage = MaterializedLineage(MAT)
    lineage.before_publish([SERVICE_BASE])

    def _down(self, table_id, source_bases):
        raise RuntimeError("database gone")

    with monkeypatch.context() as m:
        m.setattr(materialized_result_bases_pg.MaterializedResultBasesPgRepository, "put", _down)
        lineage.after_publish([SERVICE_BASE])

    assert PASSTHROUGH_BASE in _stored()
    assert _withheld() is True


def test_a_failed_pre_publish_write_aborts_the_publish(lineage_pg, monkeypatch):
    from src.repositories import materialized_result_bases_pg
    from src.source_access.stored_results import MaterializedLineage

    _record([SERVICE_BASE])

    def _down(self, table_id, source_bases):
        raise RuntimeError("database gone")

    with monkeypatch.context() as m, pytest.raises(RuntimeError):
        m.setattr(materialized_result_bases_pg.MaterializedResultBasesPgRepository, "put", _down)
        MaterializedLineage(MAT).before_publish([PASSTHROUGH_BASE])

    assert _stored() == [SERVICE_BASE]
