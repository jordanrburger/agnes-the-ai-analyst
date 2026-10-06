import logging

import pytest

from src.source_access import modes
from src.source_access.refusals import EnforcementUnresolvable, SourceAccessRefusal


class FakeConnections:
    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.fail = False

    def add(self, cid, mode=None, *, default=False):
        config = {"project": "p"}
        if mode is not None:
            config["enforcement_mode"] = mode
        self.rows[cid] = {"id": cid, "source_type": "bigquery", "config": config, "is_default": default}

    def _check(self):
        if self.fail:
            raise RuntimeError("db down")

    def get(self, cid):
        self._check()
        return self.rows.get(cid)

    def get_default(self, source_type):
        self._check()
        return next((r for r in self.rows.values() if r["is_default"] and r["source_type"] == source_type), None)

    def list(self, source_type=None):
        self._check()
        return [r for r in self.rows.values() if source_type is None or r["source_type"] == source_type]


class FakeRegistry:
    def __init__(self):
        self.rows: list[dict] = []
        self.fail = False

    def add(self, rid, *, connection_id=None, override=None, query_mode="remote", source_type="bigquery"):
        self.rows.append(
            {
                "id": rid,
                "source_type": source_type,
                "connection_id": connection_id,
                "enforcement_mode": override,
                "query_mode": query_mode,
            }
        )

    def list_by_source(self, source_type):
        if self.fail:
            raise RuntimeError("db down")
        return [r for r in self.rows if r["source_type"] == source_type]


@pytest.fixture
def world(monkeypatch):
    conns = FakeConnections()
    registry = FakeRegistry()
    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: conns)
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: registry)
    return conns, registry


def _row(connection_id=None, override=None, source_type="bigquery"):
    return {"id": "t", "source_type": source_type, "connection_id": connection_id, "enforcement_mode": override}


def test_connection_mode_defaults_to_service():
    assert modes.connection_enforcement_mode(None) == "service"
    assert modes.connection_enforcement_mode({"id": "c", "config": {}}) == "service"
    assert modes.connection_enforcement_mode({"id": "c", "config": None}) == "service"
    assert modes.connection_enforcement_mode({"id": "c", "config": {"enforcement_mode": "  "}}) == "service"


def test_connection_mode_normalizes_case_and_space():
    assert modes.connection_enforcement_mode({"id": "c", "config": {"enforcement_mode": " Passthrough "}}) == (
        "passthrough"
    )


@pytest.mark.parametrize("bad", ["mirror", "inherit", 3, ["passthrough"]])
def test_invalid_connection_mode_is_unresolvable_and_logs(bad, caplog):
    with caplog.at_level(logging.ERROR), pytest.raises(EnforcementUnresolvable) as exc:
        modes.connection_enforcement_mode({"id": "c", "config": {"enforcement_mode": bad}})
    assert exc.value.cause == "invalid_stored_mode"
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_non_mapping_config_is_unresolvable():
    with pytest.raises(EnforcementUnresolvable) as exc:
        modes.connection_enforcement_mode({"id": "c", "config": "garbage"})
    assert exc.value.cause == "invalid_stored_mode"


def test_unresolvable_is_a_retryable_refusal():
    exc = EnforcementUnresolvable("registry_unreadable")
    assert isinstance(exc, SourceAccessRefusal)
    assert exc.reason == "enforcement_unresolvable"
    assert exc.status_code == 503
    assert exc.to_detail()["reason"] == "enforcement_unresolvable"
    with pytest.raises(ValueError):
        EnforcementUnresolvable("passthrough")


def test_override_wins_over_connection(world):
    conns, _ = world
    conns.add("c1", "passthrough", default=True)
    assert modes.effective_enforcement_mode(_row(override="service")) == "service"
    conns.add("c2", "service")
    assert modes.effective_enforcement_mode(_row(connection_id="c2", override="passthrough")) == "passthrough"


def test_pinned_connection_wins_over_default(world):
    conns, _ = world
    conns.add("default", "service", default=True)
    conns.add("pinned", "passthrough")
    assert modes.effective_enforcement_mode(_row(connection_id="pinned")) == "passthrough"
    assert modes.effective_enforcement_mode(_row()) == "service"


def test_unpinned_row_follows_the_default_connection(world):
    conns, _ = world
    conns.add("default", "passthrough", default=True)
    assert modes.effective_enforcement_mode(_row()) == "passthrough"


def test_no_connection_at_all_is_service(world):
    assert modes.effective_enforcement_mode(_row()) == "service"


def test_inherit_override_reads_as_unset(world):
    conns, _ = world
    conns.add("default", "passthrough", default=True)
    assert modes.effective_enforcement_mode(_row(override="inherit")) == "passthrough"
    assert modes.effective_enforcement_mode(_row(override=None)) == "passthrough"


def test_invalid_override_is_unresolvable(world, caplog):
    conns, _ = world
    conns.add("default", "service", default=True)
    with caplog.at_level(logging.ERROR), pytest.raises(EnforcementUnresolvable) as exc:
        modes.effective_enforcement_mode(_row(override="mirror"))
    assert exc.value.cause == "invalid_stored_mode"


def test_unreadable_connection_is_unresolvable(world, caplog):
    conns, _ = world
    conns.add("default", "service", default=True)
    conns.fail = True
    with caplog.at_level(logging.ERROR), pytest.raises(EnforcementUnresolvable) as exc:
        modes.effective_enforcement_mode(_row())
    assert exc.value.cause == "connections_unreadable"
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_unreadable_registry_is_unresolvable(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.fail = True
    with pytest.raises(EnforcementUnresolvable) as exc:
        modes.ModeResolver()
    assert exc.value.cause == "registry_unreadable"


def test_unreadable_instance_config_is_unresolvable(world, monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("overlay unreadable")

    monkeypatch.setattr("app.instance_config.get_value", _boom)
    with pytest.raises(EnforcementUnresolvable) as exc:
        modes.current_snapshot()
    assert exc.value.cause == "project_unresolvable"


def test_dangling_pinned_connection_is_unresolvable(world):
    conns, _ = world
    conns.add("default", "service", default=True)
    with pytest.raises(EnforcementUnresolvable) as exc:
        modes.effective_enforcement_mode(_row(connection_id="gone"))
    assert exc.value.cause == "connection_not_bigquery"


def test_a_pin_to_a_non_bigquery_connection_is_unresolvable_on_every_resolver(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    conns.rows["kbc"] = {"id": "kbc", "source_type": "keboola", "config": {}, "is_default": True}
    registry.add("t", connection_id="kbc")
    row = registry.rows[-1]
    with pytest.raises(EnforcementUnresolvable):
        modes.effective_enforcement_mode(row)
    with pytest.raises(EnforcementUnresolvable):
        modes.mode_in_view(row, modes.current_snapshot().view)
    assert modes.effective_modes_for([row]) == ({"t": None}, {"t": "connection_not_bigquery"})
    with pytest.raises(EnforcementUnresolvable):
        modes.ModeResolver().mode(row)
    assert modes.ModeResolver().is_protected(row) is True


def test_an_unresolvable_row_never_reads_as_a_mode_and_blocks_its_shared_target(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.add("bad", override="mirror")
    registry.rows[-1].update(bucket="fin", source_table="ue")
    registry.add("twin")
    registry.rows[-1].update(bucket="fin", source_table="ue")
    registry.add("other")
    registry.rows[-1].update(bucket="fin", source_table="other")
    snapshot = modes.current_snapshot()
    assert snapshot.resolution().modes == {"other": "service"}
    assert set(snapshot.resolution().unresolved) == {"bad", "twin"}
    assert [r["id"] for r in snapshot.protected_rows()] == ["bad", "twin"]
    with pytest.raises(EnforcementUnresolvable):
        snapshot.any_passthrough()


def test_non_bigquery_rows_are_service(world):
    conns, _ = world
    conns.add("default", "passthrough", default=True)
    assert modes.effective_enforcement_mode(_row(source_type="keboola", override="passthrough")) == "service"


def test_instance_yaml_key_is_not_a_source(world, monkeypatch):
    def _value(*keys, default=None):
        return "passthrough" if keys[-1] == "enforcement_mode" else default

    monkeypatch.setattr("app.instance_config.get_value", _value)
    assert modes.effective_enforcement_mode(_row()) == "service"
    assert modes.any_bigquery_passthrough() is False


def test_read_on_every_call(world):
    conns, _ = world
    conns.add("default", "service", default=True)
    assert modes.effective_enforcement_mode(_row()) == "service"
    conns.rows["default"]["config"]["enforcement_mode"] = "passthrough"
    assert modes.effective_enforcement_mode(_row()) == "passthrough"


def test_any_passthrough_false_when_everything_is_service(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.add("a")
    registry.add("b", override="service")
    assert modes.any_bigquery_passthrough() is False


def test_any_passthrough_true_for_a_single_overridden_table(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.add("a")
    registry.add("b", override="passthrough")
    assert modes.any_bigquery_passthrough() is True


def test_any_passthrough_true_for_a_passthrough_connection(world):
    conns, _ = world
    conns.add("default", "service", default=True)
    conns.add("other", "passthrough")
    assert modes.any_bigquery_passthrough() is True


def test_any_passthrough_is_unresolvable_when_unreadable(world, caplog):
    _, registry = world
    registry.fail = True
    with caplog.at_level(logging.ERROR), pytest.raises(EnforcementUnresolvable):
        modes.any_bigquery_passthrough()


def test_the_global_question_is_gone():
    assert not hasattr(modes, "is_bigquery_passthrough")
    assert not hasattr(modes, "bigquery_enforcement_mode")


class CountingConnections(FakeConnections):
    def __init__(self):
        super().__init__()
        self.lists = 0

    def list(self, source_type=None):
        self.lists += 1
        return super().list(source_type)


@pytest.fixture
def counted(monkeypatch):
    conns = CountingConnections()
    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: conns)
    return conns


def test_resolver_reads_connections_once(counted):
    counted.add("default", "passthrough", default=True)
    counted.add("svc", "service")
    resolver = modes.ModeResolver()
    assert resolver.mode({**_row(), "id": "a"}) == "passthrough"
    assert resolver.mode({**_row(connection_id="svc"), "id": "b"}) == "service"
    assert resolver.mode({**_row(override="service"), "id": "c"}) == "service"
    assert resolver.mode({**_row(source_type="keboola"), "id": "k"}) == "service"
    assert counted.lists == 1


def test_one_request_reads_one_snapshot(counted):
    counted.add("default", "passthrough", default=True)
    with modes.enforcement_snapshot_scope():
        first = modes.ModeResolver()
        second = modes.ModeResolver()
        assert first.snapshot is second.snapshot
        assert modes.effective_enforcement_mode({**_row(), "id": "a"}) == "passthrough"
    assert counted.lists == 1
    modes.ModeResolver()
    assert counted.lists == 2


def test_resolver_is_built_from_one_snapshot_only(counted):
    with pytest.raises(TypeError):
        modes.ModeResolver(object())


def test_resolver_is_unresolvable_when_connections_are_unreadable(counted):
    counted.fail = True
    with pytest.raises(EnforcementUnresolvable) as exc:
        modes.ModeResolver()
    assert exc.value.cause == "connections_unreadable"


def test_the_snapshot_row_decides_not_the_callers_copy(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.add("a", override="passthrough")
    resolver = modes.ModeResolver()
    assert resolver.mode({**_row(override="service"), "id": "a"}) == "passthrough"
    assert resolver.snapshot.mode_as_if({**_row(override="service"), "id": "a"}) == "service"


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ([], None),
        (["service"], "service"),
        (["passthrough", "passthrough"], "passthrough"),
        (["service", "passthrough"], "mixed"),
    ],
)
def test_classify_bigquery_rows(world, overrides, expected):
    conns, _ = world
    conns.add("default", "service", default=True)
    rows = [{**_row(override=o), "id": f"t{i}"} for i, o in enumerate(overrides)]
    rows.append({**_row(source_type="keboola"), "id": "k"})
    assert modes.ModeResolver().classify(rows) == expected


def test_read_posture_mixed_keeps_service_attach_and_names_passthrough_rows(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.add("svc")
    registry.add("pt", override="passthrough")
    registry.rows[-1].update(name="pt_name", bucket="fin", source_table="pt_src")
    posture = modes.bigquery_read_posture()
    assert posture.service_attach is True
    assert posture.any_passthrough is True
    assert "pt_name" in posture.protection.names
    assert "pt" not in posture.protection.names
    assert posture.protection.ids == {"pt"}
    assert ("fin", "pt_src") in posture.protection.paths


def test_read_posture_all_passthrough_withholds_service_attach(world):
    conns, registry = world
    conns.add("default", "passthrough", default=True)
    registry.add("a")
    posture = modes.bigquery_read_posture()
    assert posture.service_attach is False
    assert posture.any_passthrough is True


def test_read_posture_service_only(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.add("a")
    posture = modes.bigquery_read_posture()
    assert posture.service_attach is True
    assert posture.any_passthrough is False
    assert not posture.protection


def test_read_posture_ignores_materialized_service_rows_for_the_attach(world):
    conns, registry = world
    conns.add("default", "passthrough", default=True)
    registry.add("m", override="service", query_mode="materialized")
    registry.add("a")
    assert modes.bigquery_read_posture().service_attach is False


def test_read_posture_is_unresolvable_when_unreadable(world):
    _, registry = world
    registry.fail = True
    with pytest.raises(EnforcementUnresolvable):
        modes.bigquery_read_posture()
    posture = modes.unresolvable_read_posture()
    assert posture.resolved is False
    assert posture.service_attach is False
    assert posture.protection.refusal().reason == "enforcement_unresolvable"
    assert posture.protection.touches("SELECT * FROM bigquery.fin.ue")
    assert posture.protection.touches("SELECT * FROM bigquery_query('p', 'SELECT 1')")
    assert not posture.protection.touches("SELECT * FROM local_orders")


def test_read_posture_protects_an_unresolvable_row(world):
    conns, registry = world
    conns.add("default", "service", default=True)
    registry.add("svc")
    registry.add("bad", override="mirror")
    registry.rows[-1].update(name="bad_name")
    posture = modes.bigquery_read_posture()
    assert posture.resolved is True
    assert posture.service_attach is True
    assert "bad_name" in posture.protection.names


def test_modes_for_rows_resolves_in_one_pass(world):
    conns, _ = world
    conns.add("default", "passthrough", default=True)
    conns.add("svc", "service")
    rows = [
        {**_row(), "id": "a"},
        {**_row(connection_id="svc"), "id": "b"},
        {**_row(source_type="keboola"), "id": "k"},
    ]
    assert modes.effective_modes_for(rows) == ({"a": "passthrough", "b": "service", "k": None}, {})


def test_modes_for_rows_report_an_unresolvable_snapshot(world):
    conns, _ = world
    conns.fail = True
    assert modes.effective_modes_for([{**_row(), "id": "a"}]) == ({"a": None}, {"a": "connections_unreadable"})


@pytest.mark.parametrize(("value", "expected"), [(None, None), ("", None), (" Service ", "service")])
def test_parse_connection_mode_input(value, expected):
    assert modes.parse_connection_mode_input(value) == expected


@pytest.mark.parametrize("bad", ["inherit", "mirror", 1])
def test_parse_connection_mode_input_rejects(bad):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        modes.parse_connection_mode_input(bad)
    assert exc.value.status_code == 422


@pytest.mark.parametrize(
    ("value", "expected"), [(None, None), ("", None), ("inherit", None), ("PASSTHROUGH", "passthrough")]
)
def test_parse_table_mode_input(value, expected):
    assert modes.parse_table_mode_input(value) == expected


def test_parse_table_mode_input_rejects():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        modes.parse_table_mode_input("mirror")
    assert exc.value.status_code == 422


def test_read_posture_without_bigquery_tables_keeps_the_service_attach(world):
    conns, _ = world
    conns.add("default", "passthrough", default=True)
    posture = modes.bigquery_read_posture()
    assert posture.service_attach is True
    assert posture.any_passthrough is False
