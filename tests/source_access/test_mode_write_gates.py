import pytest
from fastapi import HTTPException

from src.source_access import modes
from tests.source_access.test_modes import world  # noqa: F401


@pytest.fixture
def file_catalog(monkeypatch):
    state = {"active": False}
    monkeypatch.setattr(modes, "ducklake_file_catalog_active", lambda: state["active"])
    return state


def _conn(cid, mode=None, *, default=False):
    config = {"project": "p"}
    if mode is not None:
        config["enforcement_mode"] = mode
    return {"id": cid, "source_type": "bigquery", "config": config, "is_default": default}


def _reason(exc):
    return exc.value.detail["reason"]


def test_passthrough_on_the_default_blocked_by_an_unpinned_materialized_row(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "service", default=True)
    registry.add("mat", query_mode="materialized")
    registry.add("remote_ok")
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)
    assert exc.value.status_code == 409
    assert _reason(exc) == "passthrough_blocked_by_materialized"
    assert exc.value.detail["tables"] == ["mat"]


def test_a_service_override_shields_the_row(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "service", default=True)
    registry.add("mat", query_mode="materialized", override="service")
    change = modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)
    assert change == modes.ConnectionModeChange(mode_before="service", mode_after="passthrough", tables_widened=0)


def test_rows_pinned_elsewhere_are_not_affected(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "service", default=True)
    conns.add("other", "service")
    registry.add("mat", query_mode="materialized", connection_id="d")
    change = modes.gate_connection_write(_conn("other", "passthrough"), make_default=None)
    assert change == modes.ConnectionModeChange(mode_before="service", mode_after="passthrough", tables_widened=0)


def test_a_non_default_connection_gates_its_pinned_rows(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "service", default=True)
    conns.add("other", "service")
    registry.add("mat", query_mode="materialized", connection_id="other")
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("other", "passthrough"), make_default=None)
    assert _reason(exc) == "passthrough_blocked_by_materialized"


def test_promoting_a_passthrough_connection_moves_unpinned_rows(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "service", default=True)
    conns.add("p", "passthrough")
    registry.add("mat", query_mode="materialized")
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("p", "passthrough"), make_default=True)
    assert _reason(exc) == "passthrough_blocked_by_materialized"


def test_creating_a_passthrough_default_counts_as_a_promotion(world, file_catalog):  # noqa: F811
    _, registry = world
    registry.add("mat", query_mode="materialized")
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("new", "passthrough"), make_default=True)
    assert _reason(exc) == "passthrough_blocked_by_materialized"


def test_ducklake_file_catalog_refuses_any_new_passthrough(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "service", default=True)
    file_catalog["active"] = True
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)
    assert exc.value.status_code == 409
    assert _reason(exc) == "passthrough_blocked_by_ducklake_file_catalog"


def test_an_unchanged_passthrough_connection_is_not_regated(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "passthrough", default=True)
    registry.add("legacy", query_mode="materialized")
    file_catalog["active"] = True
    change = modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)
    assert change == modes.ConnectionModeChange(mode_before="passthrough", mode_after="passthrough", tables_widened=0)


def test_service_is_always_allowed(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "passthrough", default=True)
    registry.add("mat", query_mode="materialized")
    file_catalog["active"] = True
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("d", "service", default=True), make_default=None)
    assert _reason(exc) == "enforcement_mode_would_widen"
    assert exc.value.detail["tables"] == ["mat"]
    change = modes.gate_connection_write(_conn("d", "service", default=True), make_default=None, confirm_widen=True)
    assert change.audit_params() == {
        "enforcement_mode": {"before": "passthrough", "after": "service"},
        "tables_widened": 1,
    }


def test_table_override_to_passthrough_blocked_on_a_materialized_row(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "service", default=True)
    before = {"id": "mat", "source_type": "bigquery", "query_mode": "materialized", "enforcement_mode": None}
    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(before, {**before, "enforcement_mode": "passthrough"})
    assert exc.value.status_code == 409
    assert _reason(exc) == "passthrough_blocked_by_materialized"
    assert exc.value.detail["tables"] == ["mat"]


def test_table_override_to_passthrough_blocked_by_file_catalog(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "service", default=True)
    file_catalog["active"] = True
    before = {"id": "r", "source_type": "bigquery", "query_mode": "remote", "enforcement_mode": None}
    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(before, {**before, "enforcement_mode": "passthrough"})
    assert _reason(exc) == "passthrough_blocked_by_ducklake_file_catalog"


def test_table_override_on_a_remote_row_is_allowed(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "service", default=True)
    before = {"id": "r", "source_type": "bigquery", "query_mode": "remote", "enforcement_mode": None}
    assert modes.gate_table_change(before, {**before, "enforcement_mode": "passthrough"}) == modes.TableModeChange()
    assert modes.gate_table_change(None, {**before, "enforcement_mode": "passthrough"}) == modes.TableModeChange()


def test_table_already_passthrough_is_not_regated(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "passthrough", default=True)
    file_catalog["active"] = True
    before = {"id": "r", "source_type": "bigquery", "query_mode": "remote", "enforcement_mode": None}
    assert modes.gate_table_change(before, {**before, "enforcement_mode": "passthrough"}) == modes.TableModeChange()


def test_local_copy_refused_under_a_passthrough_connection(world):  # noqa: F811
    from src.source_access.refusals import SourceAccessRefusal

    conns, _ = world
    conns.add("d", "passthrough", default=True)
    with pytest.raises(SourceAccessRefusal) as exc:
        modes.refuse_local_copy({"id": "m", "source_type": "bigquery", "query_mode": "materialized"})
    assert exc.value.reason == "local_copy_forbidden"


def test_local_copy_refused_under_a_passthrough_override(world):  # noqa: F811
    from src.source_access.refusals import SourceAccessRefusal

    conns, _ = world
    conns.add("d", "service", default=True)
    row = {"id": "m", "source_type": "bigquery", "query_mode": "materialized", "enforcement_mode": "passthrough"}
    with pytest.raises(SourceAccessRefusal):
        modes.refuse_local_copy(row)


def test_local_copy_allowed_in_service(world):  # noqa: F811
    conns, _ = world
    conns.add("d", "passthrough", default=True)
    assert (
        modes.refuse_local_copy(
            {"id": "m", "source_type": "bigquery", "query_mode": "materialized", "enforcement_mode": "service"}
        )
        is None
    )
    assert modes.refuse_local_copy({"id": "r", "source_type": "bigquery", "query_mode": "remote"}) is None


@pytest.fixture
def no_postgres(monkeypatch):
    monkeypatch.setattr(modes, "passthrough_backend_available", lambda: False)


@pytest.mark.parametrize("stored", ["service", "mirror"])
def test_a_broken_connection_set_to_passthrough_is_blocked_by_its_materialized_rows(
    world,  # noqa: F811
    file_catalog,
    stored,
):
    conns, registry = world
    conns.add("d", stored, default=True)
    registry.add("mat", query_mode="materialized")
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)
    assert exc.value.status_code == 409
    assert _reason(exc) == "passthrough_blocked_by_materialized"
    assert exc.value.detail["tables"] == ["mat"]


@pytest.mark.parametrize("stored", ["service", "mirror"])
def test_a_broken_connection_set_to_passthrough_is_blocked_by_the_file_catalog(
    world,  # noqa: F811
    file_catalog,
    stored,
):
    conns, _ = world
    conns.add("d", stored, default=True)
    file_catalog["active"] = True
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)
    assert _reason(exc) == "passthrough_blocked_by_ducklake_file_catalog"


@pytest.mark.parametrize("stored", ["service", "mirror"])
def test_a_broken_connection_set_to_passthrough_needs_postgres(world, file_catalog, no_postgres, stored):  # noqa: F811
    from src.repositories import RequiresPostgresBackend

    conns, _ = world
    conns.add("d", stored, default=True)
    with pytest.raises(RequiresPostgresBackend):
        modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)


def test_repairing_a_broken_connection_audits_the_unknown_before_state(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "mirror", default=True)
    change = modes.gate_connection_write(_conn("d", "passthrough", default=True), make_default=None)
    assert change.mode_before is None
    assert change.audit_params() == {
        "enforcement_mode": {"before": None, "before_error": "invalid_stored_mode", "after": "passthrough"}
    }


def test_deleting_a_broken_connection_audits_the_unknown_before_state(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "mirror", default=True)
    change = modes.gate_connection_delete(_conn("d", "mirror", default=True), confirm_widen=True)
    assert change.audit_params()["enforcement_mode"] == {
        "before": None,
        "before_error": "invalid_stored_mode",
        "after": None,
    }


def test_repairing_a_broken_connection_to_service_still_asks_to_widen(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "mirror", default=True)
    registry.add("r")
    with pytest.raises(HTTPException) as exc:
        modes.gate_connection_write(_conn("d", "service", default=True), make_default=None)
    assert _reason(exc) == "enforcement_mode_would_widen"
    assert exc.value.detail["tables"] == ["r"]


def test_an_unrelated_write_beside_a_broken_materialized_row_is_not_blocked(world, file_catalog):  # noqa: F811
    conns, registry = world
    conns.add("d", "service", default=True)
    conns.add("other", "service")
    registry.add("mat", query_mode="materialized", override="mirror")
    change = modes.gate_connection_write(_conn("other", "passthrough"), make_default=None)
    assert change == modes.ConnectionModeChange(mode_before="service", mode_after="passthrough", tables_widened=0)


@pytest.mark.parametrize("stored", ["service", "mirror"])
def test_a_broken_materialized_override_set_to_passthrough_is_blocked(world, file_catalog, stored):  # noqa: F811
    conns, _ = world
    conns.add("d", "service", default=True)
    before = {"id": "mat", "source_type": "bigquery", "query_mode": "materialized", "enforcement_mode": stored}
    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(before, {**before, "enforcement_mode": "passthrough"})
    assert exc.value.status_code == 409
    assert _reason(exc) == "passthrough_blocked_by_materialized"
    assert exc.value.detail["tables"] == ["mat"]


@pytest.mark.parametrize("stored", ["service", "mirror"])
def test_a_broken_override_set_to_passthrough_is_blocked_by_the_file_catalog(
    world,  # noqa: F811
    file_catalog,
    stored,
):
    conns, _ = world
    conns.add("d", "service", default=True)
    file_catalog["active"] = True
    before = {"id": "r", "source_type": "bigquery", "query_mode": "remote", "enforcement_mode": stored}
    with pytest.raises(HTTPException) as exc:
        modes.gate_table_change(before, {**before, "enforcement_mode": "passthrough"})
    assert _reason(exc) == "passthrough_blocked_by_ducklake_file_catalog"


def test_repairing_a_broken_override_audits_the_unknown_before_state(world, file_catalog):  # noqa: F811
    conns, _ = world
    conns.add("d", "service", default=True)
    before = {"id": "r", "source_type": "bigquery", "query_mode": "remote", "enforcement_mode": "mirror"}
    change = modes.gate_table_change(before, {**before, "enforcement_mode": "passthrough"})
    assert change.audit_params() == {"enforcement_mode_before_error": "invalid_stored_mode"}
