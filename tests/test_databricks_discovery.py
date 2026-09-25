"""connectors/databricks/discovery.py — the two-stage connectivity probe.

TCRD-277 item 1. Every case in the ticket's failure-mode table gets its own
test; ``STARTING``/``STOPPED`` are pinned as PASSES that make **no**
statement call — that assertion is what proves the probe is cheap (it never
auto-starts a stopped warehouse by submitting a statement to it).

The Databricks HTTP layer is mocked throughout — a duck-typed fake client
(``client_factory``, the same test seam ``connectors.snowflake.discovery.
probe_connection`` exposes as ``attach_fn``), never a real workspace.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pytest

from connectors.databricks import discovery
from connectors.databricks.client import DatabricksApiError

DBX_SETTINGS = {
    "host": "https://example.cloud.databricks.com",
    "warehouse_id": "wh-123",
    "catalog": "main",
    "catalogs": ["main"],
    "token": "tok-secret",
}


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(discovery, "resolve_databricks_settings", lambda connection=None: DBX_SETTINGS.copy())
    monkeypatch.setattr(discovery, "is_attach_host_allowed", lambda url: True)
    return DBX_SETTINGS


class FakeWarehouseClient:
    """Duck-typed stand-in for DatabricksStatementClient — no network."""

    def __init__(self, *, host: str, token: str, warehouse_id: str, **_kwargs):
        self.host = host
        self.token = token
        self.warehouse_id = warehouse_id
        self.get_warehouse_calls = 0
        self.execute_rows_calls: List[str] = []

    def get_warehouse(self, warehouse_id: Optional[str] = None) -> Dict[str, Any]:
        self.get_warehouse_calls += 1
        if self._get_warehouse_error is not None:
            raise self._get_warehouse_error
        return {"id": warehouse_id or self.warehouse_id, "name": self._name, "state": self._state}

    def execute_rows(self, statement: str, **_kwargs):
        self.execute_rows_calls.append(statement)
        if self._execute_error is not None:
            raise self._execute_error
        return (["1"], [["1"]])


def _make_client_factory(*, state="RUNNING", name="Main Warehouse", get_warehouse_error=None, execute_error=None):
    """Builds a client_factory whose produced instance is captured on the
    factory itself (``factory.instances``), so a test can assert on calls
    made — e.g. that execute_rows was never invoked for a STOPPED probe."""
    instances: List[FakeWarehouseClient] = []

    def factory(*, host, token, warehouse_id, **kwargs):
        client = FakeWarehouseClient(host=host, token=token, warehouse_id=warehouse_id, **kwargs)
        client._state = state
        client._name = name
        client._get_warehouse_error = get_warehouse_error
        client._execute_error = execute_error
        instances.append(client)
        return client

    factory.instances = instances
    return factory


def test_returns_none_when_not_configured(monkeypatch):
    monkeypatch.setattr(discovery, "resolve_databricks_settings", lambda connection=None: None)
    assert discovery.probe_connection() is None


def test_passes_the_row_through_to_resolution(configured, monkeypatch):
    seen = {}

    def _resolve(connection=None):
        seen["connection"] = connection
        return DBX_SETTINGS.copy()

    monkeypatch.setattr(discovery, "resolve_databricks_settings", _resolve)
    factory = _make_client_factory(state="RUNNING")
    row = {"id": "conn-1"}
    discovery.probe_connection(row, client_factory=factory)
    assert seen["connection"] is row


def test_refuses_a_host_outside_the_allowlist(configured, monkeypatch):
    def _refuse(url):
        return False

    monkeypatch.setattr(discovery, "is_attach_host_allowed", _refuse)
    with pytest.raises(discovery.RemoteAttachHostNotAllowed) as exc_info:
        discovery.probe_connection(client_factory=_make_client_factory())
    assert "AGNES_REMOTE_ATTACH_HOST_ALLOWLIST" in str(exc_info.value)


def test_transport_failure_propagates_as_databricks_api_error(configured):
    factory = _make_client_factory(get_warehouse_error=DatabricksApiError("connect failed", status=None))
    with pytest.raises(DatabricksApiError) as exc_info:
        discovery.probe_connection(client_factory=factory)
    assert exc_info.value.status is None


def test_auth_rejection_propagates_with_status(configured):
    factory = _make_client_factory(
        get_warehouse_error=DatabricksApiError("denied", status=403, code="PERMISSION_DENIED")
    )
    with pytest.raises(DatabricksApiError) as exc_info:
        discovery.probe_connection(client_factory=factory)
    assert exc_info.value.status == 403


def test_unknown_warehouse_id_propagates_404(configured):
    factory = _make_client_factory(get_warehouse_error=DatabricksApiError("not found", status=404))
    with pytest.raises(DatabricksApiError) as exc_info:
        discovery.probe_connection(client_factory=factory)
    assert exc_info.value.status == 404


def test_running_warehouse_with_select_1_ok_is_a_pass(configured):
    factory = _make_client_factory(state="RUNNING", name="Main Warehouse")
    result = discovery.probe_connection(client_factory=factory)
    assert result.ok is True
    assert result.state == "RUNNING"
    assert result.warehouse_name == "Main Warehouse"
    assert result.wait is False
    assert factory.instances[0].execute_rows_calls == ["SELECT 1"]


def test_running_warehouse_with_select_1_rejected_is_a_fail(configured):
    factory = _make_client_factory(
        state="RUNNING", execute_error=DatabricksApiError("no perms", status=403, code="PERMISSION_DENIED")
    )
    result = discovery.probe_connection(client_factory=factory)
    assert result.ok is False
    assert result.state == "RUNNING"
    assert "running" in result.error
    assert "rejected" in result.error
    # The raw driver text must not leak into the admin-facing message.
    assert "PERMISSION_DENIED" not in result.error


@pytest.mark.parametrize("state", ["STARTING", "STOPPED"])
def test_starting_or_stopped_is_a_pass_with_a_wait_and_no_statement_call(configured, state):
    factory = _make_client_factory(state=state, name="Cold Warehouse")
    result = discovery.probe_connection(client_factory=factory)
    assert result.ok is True, f"{state} must be a PASS, not a failure"
    assert result.state == state
    assert result.wait is True
    assert result.warehouse_name == "Cold Warehouse"
    # The whole point of the two-stage design: a STOPPED/STARTING warehouse
    # must never see a submitted statement, which would auto-start it.
    assert factory.instances[0].execute_rows_calls == [], f"{state} probe made a statement call — no longer cheap"


@pytest.mark.parametrize("state", ["DELETED", "STOPPING"])
def test_deleted_or_stopping_is_a_fail_with_no_statement_call(configured, state):
    factory = _make_client_factory(state=state)
    result = discovery.probe_connection(client_factory=factory)
    assert result.ok is False
    assert result.state == state
    assert factory.instances[0].execute_rows_calls == []


def test_unrecognized_state_fails_closed(configured):
    factory = _make_client_factory(state="MYSTERY_STATE")
    result = discovery.probe_connection(client_factory=factory)
    assert result.ok is False
    assert factory.instances[0].execute_rows_calls == []
