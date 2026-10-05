import logging

import pytest

from src.source_access import modes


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
def test_invalid_connection_mode_fails_closed_and_logs(bad, caplog):
    with caplog.at_level(logging.ERROR):
        assert modes.connection_enforcement_mode({"id": "c", "config": {"enforcement_mode": bad}}) == "passthrough"
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_non_mapping_config_fails_closed():
    assert modes.connection_enforcement_mode({"id": "c", "config": "garbage"}) == "passthrough"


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


def test_invalid_override_fails_closed(world, caplog):
    conns, _ = world
    conns.add("default", "service", default=True)
    with caplog.at_level(logging.ERROR):
        assert modes.effective_enforcement_mode(_row(override="mirror")) == "passthrough"


def test_unreadable_connection_fails_closed(world, caplog):
    conns, _ = world
    conns.add("default", "service", default=True)
    conns.fail = True
    with caplog.at_level(logging.ERROR):
        assert modes.effective_enforcement_mode(_row()) == "passthrough"
    assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_dangling_pinned_connection_fails_closed(world):
    conns, _ = world
    conns.add("default", "service", default=True)
    assert modes.effective_enforcement_mode(_row(connection_id="gone")) == "passthrough"


def test_a_pin_to_a_non_bigquery_connection_fails_closed_on_every_resolver(world):
    conns, _ = world
    conns.add("default", "service", default=True)
    conns.rows["kbc"] = {"id": "kbc", "source_type": "keboola", "config": {}, "is_default": True}
    row = _row(connection_id="kbc")
    assert modes.effective_enforcement_mode(row) == "passthrough"
    assert modes.mode_in_view(row, modes.load_connection_view()) == "passthrough"
    assert modes.effective_modes_for([row]) == {"t": "passthrough"}
    assert modes.ModeResolver().mode(row) == "passthrough"


def test_non_bigquery_rows_are_service(world):
    conns, _ = world
    conns.add("default", "passthrough", default=True)
    assert modes.effective_enforcement_mode(_row(source_type="keboola", override="passthrough")) == "service"


def test_instance_yaml_key_is_not_a_source(world, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_value", lambda *k, default=None: "passthrough")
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


def test_any_passthrough_fails_closed_when_unreadable(world, caplog):
    _, registry = world
    registry.fail = True
    with caplog.at_level(logging.ERROR):
        assert modes.any_bigquery_passthrough() is True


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


def test_resolver_skips_the_read_when_overrides_decide(counted):
    resolver = modes.ModeResolver()
    assert resolver.mode({**_row(override="passthrough"), "id": "a"}) == "passthrough"
    assert counted.lists == 0


def test_resolver_fails_closed(counted):
    counted.fail = True
    resolver = modes.ModeResolver()
    assert resolver.mode({**_row(), "id": "a"}) == "passthrough"
    assert resolver.mode({**_row(override="service"), "id": "b"}) == "service"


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


def test_read_posture_fails_closed(world):
    _, registry = world
    registry.fail = True
    posture = modes.bigquery_read_posture()
    assert posture.service_attach is False
    assert posture.any_passthrough is True


def test_modes_for_rows_resolves_in_one_pass(world):
    conns, _ = world
    conns.add("default", "passthrough", default=True)
    conns.add("svc", "service")
    rows = [
        {**_row(), "id": "a"},
        {**_row(connection_id="svc"), "id": "b"},
        {**_row(source_type="keboola"), "id": "k"},
    ]
    assert modes.effective_modes_for(rows) == {"a": "passthrough", "b": "service", "k": None}


def test_modes_for_rows_fails_closed(world):
    conns, _ = world
    conns.fail = True
    assert modes.effective_modes_for([{**_row(), "id": "a"}]) == {"a": "passthrough"}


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
