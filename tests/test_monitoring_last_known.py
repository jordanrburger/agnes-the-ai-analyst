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
