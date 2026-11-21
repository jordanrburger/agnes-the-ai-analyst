from src.monitoring.authority import same_source_access

TABLE = {"id": "orders", "definition": "def-1", "policy": "emea-group"}
METRIC = {"kind": "metric", "id": "bookings", "definition": "sql-1", "approval": "a-1", "tables": [TABLE]}


def test_a_metric_keeps_access_when_only_its_formula_changed():
    assert same_source_access(METRIC, {**METRIC, "definition": "sql-2", "approval": "a-2"})


def test_a_changed_row_filter_or_table_set_hides_the_last_value():
    assert not same_source_access(METRIC, {**METRIC, "tables": [{**TABLE, "policy": "no-emea-group"}]})
    assert not same_source_access(METRIC, {**METRIC, "tables": [{**TABLE, "definition": "def-2"}]})
    assert not same_source_access(METRIC, {**METRIC, "tables": [TABLE, {**TABLE, "id": "refunds"}]})


def test_an_unreadable_or_changed_artifact_source_hides_the_last_value():
    artifact = {"kind": "artifact", "id": "report", "definition": "snapshot-1"}
    assert same_source_access(artifact, dict(artifact))
    assert not same_source_access(artifact, {**artifact, "definition": "snapshot-2"})
    assert not same_source_access(METRIC, {"kind": "metric", "unavailable": "monitoring_source_not_shared"})
    assert not same_source_access(None, METRIC)


def test_an_artifact_past_a_time_cutoff_since_the_check_hides_the_last_value(monkeypatch):
    from types import SimpleNamespace

    import src.monitoring.sources as sources
    import src.repositories as repositories
    from src.monitoring.authority import unchanged_access_indicators

    revision = {"kind": "artifact", "id": "report", "definition": "snapshot-1"}
    base = {"members": ["u1"], "scope": {}, "sources": [{"indicator_id": "i1", "source": "s1", "revision": revision}]}
    proof = {"base": base, "observed_at": "2026-11-01T00:00:00+00:00"}
    crossed = {"value": False}
    live = SimpleNamespace(
        manifest=lambda artifact: SimpleNamespace(queries=[SimpleNamespace(name="revenue")]),
        _tables_of=lambda query: ["orders"],
        _time_bound_passed=lambda tables, moment: crossed["value"],
    )
    monkeypatch.setattr(sources, "_live", lambda: live)
    monkeypatch.setattr(sources, "_artifact", lambda artifact_id, principal: {"id": artifact_id})
    monkeypatch.setattr(repositories, "table_registry_repo", lambda: SimpleNamespace(get_many=lambda ids: []))
    monkeypatch.setattr(
        repositories,
        "monitoring_repo",
        lambda: SimpleNamespace(list_indicators=lambda set_id: [{"id": "i1", "source": {"query_name": "revenue"}}]),
    )
    row = {"id": "set-1"}
    assert unchanged_access_indicators(row, proof, (None, {"base": base})) == {"i1"}
    crossed["value"] = True
    assert unchanged_access_indicators(row, proof, (None, {"base": base})) == set()
