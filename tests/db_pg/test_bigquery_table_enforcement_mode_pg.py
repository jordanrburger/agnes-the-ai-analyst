from __future__ import annotations

import pytest


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def bq(seeded_app_both, monkeypatch, state_backend):
    from app.instance_config import reset_cache

    fake_cfg = {"data_source": {"type": "bigquery", "bigquery": {"project": "my-test-project", "location": "us"}}}
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda: fake_cfg, raising=False)
    reset_cache()
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id="bq-default",
        name="bq-default",
        source_type="bigquery",
        config={"project": "my-test-project", "enforcement_mode": "service"},
        token_env=None,
        is_default=True,
        created_by="admin1",
    )
    yield {
        "client": seeded_app_both["client"],
        "token": seeded_app_both["admin_token"],
        "pg": state_backend == "pg",
    }
    reset_cache()


def _seed(row_id, *, query_mode="remote", connection_id=None, source_table="invoices"):
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=row_id,
        name=row_id,
        source_type="bigquery",
        bucket="fin",
        source_table=source_table,
        query_mode=query_mode,
        connection_id=connection_id,
        **({"source_query": "SELECT 1"} if query_mode == "materialized" else {}),
    )


def _set_connection_mode(mode):
    from src.repositories import source_connections_repo

    source_connections_repo().update("bq-default", config={"project": "my-test-project", "enforcement_mode": mode})


def _registry_row(bq, table_id):
    r = bq["client"].get("/api/admin/registry", headers=_auth(bq["token"]))
    assert r.status_code == 200, r.text
    return next(t for t in r.json()["tables"] if t["id"] == table_id)


def _put(bq, table_id, body):
    return bq["client"].put(f"/api/admin/registry/{table_id}", json=body, headers=_auth(bq["token"]))


def test_registry_rows_expose_override_and_effective_mode(bq):
    _seed("bq_t")
    row = _registry_row(bq, "bq_t")
    assert row["enforcement_mode"] is None
    assert row["effective_enforcement_mode"] == "service"
    _set_connection_mode("passthrough")
    row = _registry_row(bq, "bq_t")
    assert row["enforcement_mode"] is None
    assert row["effective_enforcement_mode"] == "passthrough"


def test_setting_an_override_on_a_table(bq):
    _seed("bq_t")
    r = _put(bq, "bq_t", {"enforcement_mode": "passthrough"})
    if not bq["pg"]:
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"
        assert _registry_row(bq, "bq_t")["enforcement_mode"] is None
        return
    assert r.status_code == 200, r.text
    assert r.json()["enforcement_mode"] == "passthrough"
    assert r.json()["effective_enforcement_mode"] == "passthrough"
    row = _registry_row(bq, "bq_t")
    assert row["enforcement_mode"] == "passthrough"
    assert row["effective_enforcement_mode"] == "passthrough"


def test_inherit_clears_on_both_backends(bq):
    _seed("bq_t")
    if bq["pg"]:
        assert _put(bq, "bq_t", {"enforcement_mode": "service"}).status_code == 200
    r = _put(bq, "bq_t", {"enforcement_mode": "inherit"})
    assert r.status_code == 200, r.text
    assert r.json()["enforcement_mode"] is None
    assert _registry_row(bq, "bq_t")["enforcement_mode"] is None


def test_an_unrelated_edit_keeps_the_override(bq):
    if not bq["pg"]:
        pytest.skip("the override is Postgres-only")
    _seed("bq_t")
    assert _put(bq, "bq_t", {"enforcement_mode": "passthrough"}).status_code == 200
    r = _put(bq, "bq_t", {"description": "edited"})
    assert r.status_code == 200, r.text
    assert _registry_row(bq, "bq_t")["enforcement_mode"] == "passthrough"


def test_unknown_value_is_422(bq):
    _seed("bq_t")
    assert _put(bq, "bq_t", {"enforcement_mode": "mirror"}).status_code == 422


def test_override_on_a_non_bigquery_row_is_422(bq):
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="kb_t", name="kb_t", source_type="keboola", bucket="in.c", source_table="t")
    assert _put(bq, "kb_t", {"enforcement_mode": "passthrough"}).status_code == 422


def test_passthrough_override_on_a_materialized_row_is_409(bq):
    if not bq["pg"]:
        pytest.skip("the override is Postgres-only")
    _seed("bq_mat", query_mode="materialized")
    r = _put(bq, "bq_mat", {"enforcement_mode": "passthrough"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_materialized"
    assert r.json()["detail"]["tables"] == ["bq_mat"]


def test_passthrough_override_refused_on_a_ducklake_file_catalog(bq, monkeypatch):
    if not bq["pg"]:
        pytest.skip("the override is Postgres-only")
    from src.source_access import modes

    monkeypatch.setattr(modes, "ducklake_file_catalog_active", lambda: True)
    _seed("bq_t")
    r = _put(bq, "bq_t", {"enforcement_mode": "passthrough"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_ducklake_file_catalog"


def test_editing_a_materialized_row_under_a_passthrough_connection_is_refused(bq):
    _seed("bq_mat", query_mode="materialized")
    _set_connection_mode("passthrough")
    r = _put(bq, "bq_mat", {"description": "edited"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "local_copy_forbidden"


def test_a_service_override_lets_a_materialized_row_live_under_a_passthrough_connection(bq):
    if not bq["pg"]:
        pytest.skip("the override is Postgres-only")
    _seed("bq_mat", query_mode="materialized")
    assert _put(bq, "bq_mat", {"enforcement_mode": "service"}).status_code == 200
    _set_connection_mode("passthrough")
    r = _put(bq, "bq_mat", {"description": "edited"})
    assert r.status_code == 200, r.text


def _register(bq, **extra):
    body = {
        "name": "bq_new",
        "source_type": "bigquery",
        "bucket": "fin",
        "source_table": "invoices",
        "defer_rebuild": True,
        **extra,
    }
    return bq["client"].post("/api/admin/register-table", json=body, headers=_auth(bq["token"]))


def test_register_materialized_under_a_passthrough_connection_is_refused(bq):
    _set_connection_mode("passthrough")
    r = _register(bq, query_mode="materialized", source_query="SELECT 1")
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "local_copy_forbidden"


def test_register_materialized_with_a_passthrough_override_is_refused(bq):
    r = _register(bq, query_mode="materialized", source_query="SELECT 1", enforcement_mode="passthrough")
    if not bq["pg"]:
        assert r.status_code == 501, r.text
        return
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "local_copy_forbidden"


def test_register_with_an_override(bq):
    from src.repositories import table_registry_repo

    r = _register(bq, enforcement_mode="passthrough")
    if not bq["pg"]:
        assert r.status_code == 501, r.text
        assert table_registry_repo().get("bq_new") is None
        return
    assert r.status_code in (200, 201, 202), r.text
    assert r.json()["enforcement_mode"] == "passthrough"
    assert r.json()["effective_enforcement_mode"] == "passthrough"
    assert table_registry_repo().get("bq_new")["enforcement_mode"] == "passthrough"


def test_register_precheck_applies_the_same_refusal(bq):
    _set_connection_mode("passthrough")
    r = bq["client"].post(
        "/api/admin/register-table/precheck",
        json={"name": "bq_new", "source_type": "bigquery", "query_mode": "materialized", "source_query": "SELECT 1"},
        headers=_auth(bq["token"]),
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "local_copy_forbidden"


def test_widening_names_only_tables_whose_effective_mode_changes(bq):
    from src.repositories import table_registry_repo

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    _set_connection_mode("passthrough")
    _seed("bq_inherits", source_table="inherits")
    _seed("bq_pinned_passthrough", source_table="pinned")
    _seed("bq_service", source_table="service_only")
    table_registry_repo().set_enforcement_mode("bq_pinned_passthrough", "passthrough")
    table_registry_repo().set_enforcement_mode("bq_service", "service")
    r = bq["client"].put(
        "/api/admin/source-connections/bq-default",
        json={"enforcement_mode": "service"},
        headers=_auth(bq["token"]),
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "enforcement_mode_would_widen"
    assert r.json()["detail"]["tables"] == ["bq_inherits"]


def _refuse_separate_override_write(monkeypatch):
    from src.repositories.table_registry_pg import TableRegistryPgRepository

    def refuse(self, table_id, mode):
        raise AssertionError("the override must be written together with the row")

    monkeypatch.setattr(TableRegistryPgRepository, "set_enforcement_mode", refuse)


def test_register_writes_the_override_in_the_same_statement(bq, monkeypatch):
    from src.repositories import table_registry_repo

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    _refuse_separate_override_write(monkeypatch)
    r = _register(bq, enforcement_mode="passthrough")
    assert r.status_code in (200, 201, 202), r.text
    assert table_registry_repo().get("bq_new")["enforcement_mode"] == "passthrough"


def test_a_failed_register_with_an_override_leaves_no_row(bq, monkeypatch):
    from src.repositories import table_registry_repo
    from src.repositories.table_registry_pg import TableRegistryPgRepository

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    original = TableRegistryPgRepository.register

    def failing(self, *args, **kwargs):
        kwargs["enforcement_mode"] = "mirror"
        return original(self, *args, **kwargs)

    monkeypatch.setattr(TableRegistryPgRepository, "register", failing)
    import sqlalchemy as sa

    try:
        status = _register(bq, enforcement_mode="passthrough").status_code
    except sa.exc.IntegrityError:
        status = 500
    assert status >= 500
    assert table_registry_repo().get("bq_new") is None


def test_registry_put_writes_the_override_with_the_row(bq, monkeypatch):
    from src.repositories import table_registry_repo

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    _seed("bq_t")
    _refuse_separate_override_write(monkeypatch)
    r = _put(bq, "bq_t", {"enforcement_mode": "passthrough", "description": "edited"})
    assert r.status_code == 200, r.text
    row = table_registry_repo().get("bq_t")
    assert row["enforcement_mode"] == "passthrough"
    assert row["description"] == "edited"


def test_registry_rows_expose_the_inherited_mode_beside_an_override(bq):
    _seed("bq_t")
    _set_connection_mode("passthrough")
    row = _registry_row(bq, "bq_t")
    assert row["inherited_enforcement_mode"] == "passthrough"
    if not bq["pg"]:
        return
    r = _put(bq, "bq_t", {"enforcement_mode": "service"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "enforcement_mode_would_widen"
    assert r.json()["detail"]["tables"] == ["bq_t"]
    r = _put(bq, "bq_t", {"enforcement_mode": "service", "confirm_widen": True})
    assert r.status_code == 200, r.text
    assert r.json()["inherited_enforcement_mode"] == "passthrough"
    assert r.json()["effective_enforcement_mode"] == "service"
    row = _registry_row(bq, "bq_t")
    assert row["enforcement_mode"] == "service"
    assert row["inherited_enforcement_mode"] == "passthrough"
    assert row["effective_enforcement_mode"] == "service"


def test_a_service_override_on_the_row_a_twin_shares_needs_confirmation(bq):
    from src.repositories import table_registry_repo

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    _seed("bq_ue")
    _seed("bq_twin")
    table_registry_repo().set_enforcement_mode("bq_ue", "passthrough")
    assert _registry_row(bq, "bq_twin")["effective_enforcement_mode"] == "passthrough"
    assert _registry_row(bq, "bq_twin")["enforcement_shared_with"] == ["bq_ue"]

    r = _put(bq, "bq_ue", {"enforcement_mode": "service"})

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "enforcement_mode_would_widen"
    assert r.json()["detail"]["tables"] == ["bq_twin", "bq_ue"]
    assert table_registry_repo().get("bq_ue")["enforcement_mode"] == "passthrough"

    r = _put(bq, "bq_twin", {"enforcement_mode": "service"})

    assert r.status_code == 200, r.text
    assert r.json()["effective_enforcement_mode"] == "passthrough"
    assert r.json()["enforcement_shared_with"] == ["bq_ue"]


def test_concurrent_unregisters_cannot_widen_a_twin_unconfirmed(bq, monkeypatch):
    import contextlib
    import threading

    import app.api.admin as admin
    from src import db_pg
    from src.repositories import table_registry_repo
    from src.source_access import modes
    from tests._wait import wait_until

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    for row_id in ("bq_pt_a", "bq_pt_b", "bq_twin"):
        _seed(row_id, source_table="shared")
    table_registry_repo().set_enforcement_mode("bq_pt_a", "passthrough")
    table_registry_repo().set_enforcement_mode("bq_pt_b", "passthrough")
    monkeypatch.setattr(admin, "_materialize_bigquery_extract_bg", lambda: None)
    real_gate = modes.gate_table_change
    real_lease = db_pg.bigquery_enforcement_lease
    lease_attempts: list[int] = []

    @contextlib.contextmanager
    def counting_lease():
        lease_attempts.append(threading.get_ident())
        with real_lease():
            yield

    def gate_held_until_both_contend(*args, **kwargs):
        change = real_gate(*args, **kwargs)
        wait_until(lambda: len(set(lease_attempts)) >= 2, timeout=10)
        return change

    monkeypatch.setattr(db_pg, "bigquery_enforcement_lease", counting_lease)
    monkeypatch.setattr(modes, "gate_table_change", gate_held_until_both_contend)
    results: dict[str, object] = {}

    def unregister(row_id):
        results[row_id] = bq["client"].delete(f"/api/admin/registry/{row_id}", headers=_auth(bq["token"]))

    threads = [threading.Thread(target=unregister, args=(row_id,)) for row_id in ("bq_pt_a", "bq_pt_b")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == 2, results
    statuses = sorted(r.status_code for r in results.values())
    assert statuses == [204, 409], {k: r.text for k, r in results.items()}
    refused = next(r for r in results.values() if r.status_code == 409)
    assert refused.json()["detail"]["tables"] == ["bq_twin"]


def test_concurrent_registrations_of_one_table_cannot_overwrite_each_other(bq, monkeypatch):
    import threading

    import app.api.admin as admin
    from src.repositories import table_registry_repo

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    monkeypatch.setattr(admin, "_materialize_bigquery_extract_bg", lambda: None)
    real_validate = admin._validate_bigquery_register_payload
    arrived = {mode: threading.Event() for mode in ("passthrough", "service")}

    def held_validate(request):
        real_validate(request)
        arrived[request.enforcement_mode].set()
        for event in arrived.values():
            event.wait(timeout=10)

    monkeypatch.setattr(admin, "_validate_bigquery_register_payload", held_validate)
    results: dict[str, object] = {}

    def register(mode):
        results[mode] = _register(bq, enforcement_mode=mode)

    threads = [threading.Thread(target=register, args=(mode,)) for mode in arrived]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == 2, results
    statuses = {mode: r.status_code for mode, r in results.items()}
    winners = [mode for mode, status in statuses.items() if status < 300]
    losers = [mode for mode, status in statuses.items() if status == 409]
    assert len(winners) == 1 and len(losers) == 1, {m: r.text for m, r in results.items()}
    assert "already registered" in results[losers[0]].json()["detail"]
    assert table_registry_repo().get("bq_new")["enforcement_mode"] == winners[0]


def test_a_mode_write_while_the_modes_are_unresolvable_answers_503_and_writes_nothing(bq):
    import sqlalchemy as sa

    from src.repositories import table_registry_repo

    if not bq["pg"]:
        pytest.skip("the enforcement snapshot is Postgres-only")
    _seed("bq_t")
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("ALTER TABLE bigquery_enforcement_epoch RENAME TO bigquery_enforcement_epoch_gone"))
    r = _put(bq, "bq_t", {"enforcement_mode": "passthrough"})
    assert r.status_code == 503, r.text
    assert r.json()["detail"]["reason"] == "enforcement_unresolvable"
    assert table_registry_repo().get("bq_t")["enforcement_mode"] is None


def test_a_table_mode_change_queues_the_rebuild(bq, monkeypatch):
    import app.api.admin as admin

    if not bq["pg"]:
        pytest.skip("table overrides are Postgres-only")
    _seed("bq_t")
    calls: list[int] = []
    monkeypatch.setattr(admin, "_schedule_bq_materialize", lambda background: calls.append(1) or False)

    r = _put(bq, "bq_t", {"enforcement_mode": "passthrough"})
    assert r.status_code == 200, r.text
    assert calls == [1]

    calls.clear()
    r = _put(bq, "bq_t", {"description": "same mode"})
    assert r.status_code == 200, r.text
    assert calls == []


def test_register_rechecks_the_gate_under_the_write_lease(bq, monkeypatch):
    import contextlib

    from app.api import admin
    from src.repositories import table_registry_repo

    real_lock = admin._registry_write_lock

    @contextlib.contextmanager
    def lock_after_a_concurrent_flip(table_id, *, bigquery):
        _set_connection_mode("passthrough")
        with real_lock(table_id, bigquery=bigquery):
            yield

    monkeypatch.setattr(admin, "_registry_write_lock", lock_after_a_concurrent_flip)

    r = _register(bq, query_mode="materialized", source_query="SELECT 1")

    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_materialized"
    assert table_registry_repo().get("bq_new") is None
