from src import sql_length


def test_default(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_value", lambda section, key, default=None: default)
    assert sql_length.max_inspected_sql_bytes() == 262_144


def test_read_per_call(monkeypatch):
    values = iter([1000, 2000])
    monkeypatch.setattr("app.instance_config.get_value", lambda section, key, default=None: next(values))
    assert sql_length.max_inspected_sql_bytes() == 1000
    assert sql_length.max_inspected_sql_bytes() == 2000


def test_invalid_and_non_positive_fall_back(monkeypatch):
    for raw in ("x", 0, -5, None):
        monkeypatch.setattr("app.instance_config.get_value", lambda section, key, default=None, raw=raw: raw)
        assert sql_length.max_inspected_sql_bytes() == 262_144


def test_declared_in_server_config():
    from app.api.admin import _KNOWN_FIELDS

    field = _KNOWN_FIELDS["query"]["max_inspected_sql_bytes"]
    assert field["kind"] == "int" and field["default"] == 262_144
