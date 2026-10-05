from __future__ import annotations

import pytest
from fastapi import HTTPException

from src.source_access import modes
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.test_modes import world  # noqa: F401


def _bq(rid, *, connection_id=None, override=None, dataset="fin", table="ue_src", **extra):
    return {
        "id": rid,
        "name": rid.rsplit(".", 1)[-1],
        "source_type": "bigquery",
        "connection_id": connection_id,
        "enforcement_mode": override,
        "query_mode": "remote",
        "bucket": dataset,
        "source_table": table,
        **extra,
    }


UE = _bq("bq.fin.ue")
TWIN = _bq("bq.ops.twin", connection_id="svc", dataset="fin", table="ue_src")
OTHER = _bq("bq.ops.other", connection_id="svc", dataset="ops", table="other_src")


@pytest.fixture
def twins(world, monkeypatch):  # noqa: F811
    conns, registry = world
    conns.add("pt", "passthrough", default=True)
    conns.add("svc", "service")
    registry.rows.extend([dict(UE), dict(TWIN), dict(OTHER)])
    monkeypatch.setattr(modes, "_default_project", lambda *_a: "test-data-prj")
    monkeypatch.setattr(modes, "ducklake_file_catalog_active", lambda: False)
    return registry


def _widened(exc):
    assert exc.value.status_code == 409, exc.value.detail
    assert exc.value.detail["reason"] == "enforcement_mode_would_widen"
    return exc.value.detail["tables"]


def test_unregistering_the_passthrough_row_widens_its_twin(twins):
    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(UE, None)

    assert _widened(exc) == ["bq.ops.twin"]


def test_a_confirmed_unregistration_reports_what_it_widened(twins):
    change = modes.gate_table_change(UE, None, confirm_widen=True)

    assert change.audit_params() == {"tables_widened": 1, "widened_tables": ["bq.ops.twin"]}


@pytest.mark.parametrize(
    "edit",
    [
        {"source_table": "elsewhere"},
        {"bucket": "elsewhere"},
        {"bq_fqn": "other-prj.fin.ue_src"},
    ],
    ids=["source-table", "bucket", "bq-fqn"],
)
def test_repointing_the_passthrough_row_widens_its_twin(twins, edit):
    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(UE, {**UE, **edit})

    assert _widened(exc) == ["bq.ops.twin"]


@pytest.mark.parametrize(
    "edit", [{"connection_id": "svc"}, {"enforcement_mode": "service"}], ids=["connection", "override"]
)
def test_moving_the_passthrough_row_to_service_widens_both_rows(twins, edit):
    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(UE, {**UE, **edit})

    assert _widened(exc) == ["bq.fin.ue", "bq.ops.twin"]


def test_a_service_override_on_the_twin_widens_nothing(twins):
    change = modes.gate_table_change(TWIN, {**TWIN, "enforcement_mode": "service"})

    assert change.audit_params() == {}


def test_an_edit_that_keeps_every_mode_passes(twins):
    change = modes.gate_table_change(OTHER, {**OTHER, "description": "x"})

    assert change.audit_params() == {}


def test_registering_a_row_never_widens(twins):
    change = modes.gate_table_change(None, _bq("bq.ops.new", connection_id="svc", dataset="ops", table="other_src"))

    assert change.audit_params() == {}


def test_turning_passthrough_on_still_refuses_a_materialized_row(twins):
    mat = {**_bq("bq.ops.mat", connection_id="svc"), "query_mode": "materialized"}

    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(mat, {**mat, "enforcement_mode": "passthrough"})

    assert exc.value.detail["reason"] == "passthrough_blocked_by_materialized"


def test_the_shared_target_names_the_rows_that_make_a_row_passthrough(twins):
    shared = modes.passthrough_siblings()

    assert shared["bq.ops.twin"] == ["bq.fin.ue"]
    assert shared["bq.fin.ue"] == []
    assert shared["bq.ops.other"] == []


def test_switching_a_connection_to_passthrough_needs_the_postgres_app_state(world, monkeypatch):  # noqa: F811
    from src.repositories import RequiresPostgresBackend

    conns, _ = world
    conns.add("d", "service", default=True)
    monkeypatch.setattr(modes, "passthrough_backend_available", lambda: False)

    with pytest.raises(RequiresPostgresBackend):
        modes.gate_connection_write(
            {"id": "d", "source_type": "bigquery", "config": {"enforcement_mode": "passthrough"}}, make_default=None
        )
    modes.gate_connection_write(
        {"id": "d", "source_type": "bigquery", "config": {"enforcement_mode": "service"}}, make_default=None
    )


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _register(table_id, *, name, bucket, source_table, connection_id=None):
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=table_id,
        name=name,
        source_type="bigquery",
        bucket=bucket,
        source_table=source_table,
        query_mode="remote",
        connection_id=connection_id,
    )


@pytest.fixture
def api_twins(seeded_app, monkeypatch):
    monkeypatch.setattr(modes, "_default_project", lambda *_a: "test-data-prj")
    monkeypatch.setattr("app.api.admin._schedule_bq_materialize", lambda background: False)
    monkeypatch.setattr("app.api.admin._validate_bigquery_register_payload", lambda req: None)
    set_bigquery_connection_mode("passthrough")
    set_bigquery_connection_mode("service", connection_id="bq-service", default=False)
    _register("bq.fin.ue", name="ue", bucket="fin", source_table="ue_src")
    _register("bq.ops.twin", name="twin", bucket="fin", source_table="ue_src", connection_id="bq-service")
    return seeded_app["client"], seeded_app["admin_token"]


@pytest.fixture
def audit(monkeypatch):
    calls: list[dict] = []

    class _Audit:
        def log(self, **kw):
            calls.append(kw)

    monkeypatch.setattr("app.api.admin.audit_repo", lambda: _Audit())
    return calls


def _audit_params(audit, action, resource):
    entries = [a for a in audit if a.get("action") == action and a.get("resource") == resource]
    assert entries, f"no {action} audit row for {resource}"
    return entries[-1]["params"]


def test_unregistering_the_passthrough_row_needs_confirmation(api_twins, audit):
    from src.repositories import table_registry_repo

    client, token = api_twins

    r = client.delete("/api/admin/registry/bq.fin.ue", headers=_auth(token))

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "enforcement_mode_would_widen"
    assert r.json()["detail"]["tables"] == ["bq.ops.twin"]
    assert table_registry_repo().get("bq.fin.ue") is not None

    r = client.delete("/api/admin/registry/bq.fin.ue?confirm_widen=true", headers=_auth(token))

    assert r.status_code == 204, r.text
    assert table_registry_repo().get("bq.fin.ue") is None
    assert _audit_params(audit, "unregister_table", "bq.fin.ue")["widened_tables"] == ["bq.ops.twin"]


def test_repointing_the_passthrough_row_needs_confirmation(api_twins, audit):
    from src.repositories import table_registry_repo

    client, token = api_twins

    r = client.put("/api/admin/registry/bq.fin.ue", json={"source_table": "elsewhere"}, headers=_auth(token))

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["tables"] == ["bq.ops.twin"]
    assert table_registry_repo().get("bq.fin.ue")["source_table"] == "ue_src"

    r = client.put(
        "/api/admin/registry/bq.fin.ue",
        json={"source_table": "elsewhere", "confirm_widen": True},
        headers=_auth(token),
    )

    assert r.status_code == 200, r.text
    assert r.json()["updated"] == ["source_table"]
    assert table_registry_repo().get("bq.fin.ue")["source_table"] == "elsewhere"
    params = _audit_params(audit, "update_table", "bq.fin.ue")
    assert params["widened_tables"] == ["bq.ops.twin"]
    assert "confirm_widen" not in params


def test_the_registry_names_the_row_a_twin_shares_its_source_with(api_twins):
    client, token = api_twins

    rows = {t["id"]: t for t in client.get("/api/admin/registry", headers=_auth(token)).json()["tables"]}

    assert rows["bq.ops.twin"]["effective_enforcement_mode"] == "passthrough"
    assert rows["bq.ops.twin"]["enforcement_shared_with"] == ["ue"]
    assert rows["bq.fin.ue"]["enforcement_shared_with"] == []


def test_a_passthrough_connection_on_the_duckdb_app_state_is_refused(seeded_app, monkeypatch):
    from tests.source_access.conftest import REAL_PASSTHROUGH_BACKEND_CHECK

    monkeypatch.setattr(modes, "passthrough_backend_available", REAL_PASSTHROUGH_BACKEND_CHECK)
    client, token = seeded_app["client"], seeded_app["admin_token"]

    r = client.post(
        "/api/admin/source-connections",
        json={
            "name": "bq",
            "source_type": "bigquery",
            "is_default": True,
            "config": {"project": "my-test-project", "enforcement_mode": "passthrough"},
        },
        headers=_auth(token),
    )

    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"


def test_a_connection_change_lists_the_twin_it_widens_too(twins):
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(
            {"id": "pt", "source_type": "bigquery", "config": {"enforcement_mode": "service"}}, make_default=None
        )

    assert _widened(exc) == ["bq.fin.ue", "bq.ops.twin"]


FQN_TWIN = _bq("bq.ops.fqn_twin", connection_id="svc", dataset="ops", table="fqn_src", bq_fqn="proj-one.fin.ue_src")


@pytest.fixture
def fqn_twin(world, monkeypatch):  # noqa: F811
    conns, registry = world
    conns.add("pt", "passthrough", default=True)
    conns.add("svc", "service")
    conns.add("other", "passthrough")
    conns.rows["pt"]["config"]["project"] = "proj-one"
    conns.rows["other"]["config"]["project"] = "proj-two"
    registry.rows.extend([dict(UE), dict(FQN_TWIN)])
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    monkeypatch.setattr(modes, "_default_project", lambda *_a: "proj-one")
    monkeypatch.setattr(modes, "ducklake_file_catalog_active", lambda: False)
    return conns


def test_the_twin_reads_as_passthrough_through_the_default_project(fqn_twin):
    assert (
        modes.gate_connection_write(
            {
                "id": "pt",
                "source_type": "bigquery",
                "config": {"project": "proj-one", "enforcement_mode": "passthrough"},
            },
            make_default=None,
        ).audit_params()
        == {}
    )


def test_changing_the_default_data_project_widens_a_twin_it_no_longer_shares(fqn_twin):
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(
            {
                "id": "pt",
                "source_type": "bigquery",
                "config": {"project": "proj-two", "enforcement_mode": "passthrough"},
            },
            make_default=None,
        )

    assert _widened(exc) == ["bq.ops.fqn_twin"]


def test_a_confirmed_project_change_reports_what_it_widened(fqn_twin):
    change = modes.gate_connection_write(
        {"id": "pt", "source_type": "bigquery", "config": {"project": "proj-two", "enforcement_mode": "passthrough"}},
        make_default=None,
        confirm_widen=True,
    )

    assert change.tables_widened == 1


def test_promoting_a_connection_with_another_project_widens_the_twin(fqn_twin):
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(dict(fqn_twin.rows["other"]), make_default=True)

    assert _widened(exc) == ["bq.ops.fqn_twin"]
