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


def test_an_artifact_past_a_cutoff_or_withholding_its_rows_now_hides_the_last_value(monkeypatch):
    from types import SimpleNamespace

    import src.monitoring.sources as sources
    import src.repositories as repositories
    from src.monitoring.authority import unchanged_access_indicators

    revision = {"kind": "artifact", "id": "report", "definition": "snapshot-1"}
    base = {"members": ["u1"], "scope": {}, "sources": [{"indicator_id": "i1", "source": "s1", "revision": revision}]}
    proof = {"base": base, "observed_at": "2026-11-01T00:00:00+00:00"}
    policy = {"sql": None}
    snapshot = {"row_count": 3, "last_error": None, "verification": {"status": "verified", "reason": None}}
    live = SimpleNamespace(
        manifest=lambda artifact: SimpleNamespace(queries=[SimpleNamespace(name="revenue")]),
        _tables_of=lambda query: ["orders"],
        catalog=SimpleNamespace(list_all=lambda: [{"id": "orders", "access_policy_sql": policy["sql"]}]),
        snapshot=lambda artifact, name, viewer=None, include_rows=True: dict(snapshot),
    )
    monkeypatch.setattr(sources, "_live", lambda: live)
    monkeypatch.setattr(sources, "_artifact", lambda artifact_id, principal: {"id": artifact_id, "data_mode": "shared"})
    monkeypatch.setattr(repositories, "table_registry_repo", lambda: SimpleNamespace(get_many=lambda ids: []))
    monkeypatch.setattr(
        repositories,
        "monitoring_repo",
        lambda: SimpleNamespace(list_indicators=lambda set_id: [{"id": "i1", "source": {"query_name": "revenue"}}]),
    )
    row = {"id": "set-1"}

    def kept():
        return unchanged_access_indicators(row, proof, (None, {"base": base}))

    assert kept() == {"i1"}
    policy["sql"] = "created_at >= current_timestamp - INTERVAL 30 DAY"
    assert kept() == set()
    policy["sql"] = None
    assert kept() == {"i1"}
    snapshot.update(last_error="refresh_failed")
    assert kept() == set()
    snapshot.update(last_error=None, row_count=None)
    assert kept() == set()
    snapshot.update(row_count=3)
    assert kept() == {"i1"}
    snapshot["verification"] = {"status": "lapsed", "reason": "approval_revoked"}
    monkeypatch.setattr("src.artifacts.verified_metrics.withholds_rows", lambda verification: True)
    assert kept() == set()
