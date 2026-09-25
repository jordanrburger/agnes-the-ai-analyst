"""``POST /api/admin/source-connections/{id}/test`` branches by source type.

The endpoint used to be Keboola-shaped for every connection: it required a
``stack_url`` and called ``GET {stack_url}/v2/storage/tokens/verify``
regardless of what the row actually pointed at. Testing a Snowflake
connection therefore failed with "invalid stack_url" — a message about a
field that source type does not even have, for a connection that may be
perfectly healthy.

Now:

- ``keboola`` — unchanged (the token-verify probe, pinned here so the
  branch cannot silently swallow it).
- ``snowflake`` — a real, cheap connectivity check through the connector's
  own credential resolution + host-allowlist gate
  (``connectors.snowflake.discovery.probe_connection``).
- ``databricks`` — TCRD-277: a two-stage connectivity check (warehouse
  state, then ``SELECT 1`` only when RUNNING —
  ``connectors.databricks.discovery.probe_connection``). Was the ticket's
  own headline example of "anything else" below; this file's Databricks
  fixture used to be the unsupported-type test, now it is its own class.
- anything else — an honest ``{"ok": false, "status": "unsupported",
  "detail": ...}`` naming the type, rather than a Keboola-shaped failure.

The endpoint reports failure as HTTP 200 with ``ok: false`` (only a missing
connection is a status code — 404); the unsupported answer follows that
same convention so every existing caller keeps reading it.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

BASE = "/api/admin/source-connections"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(client, token: str, **payload) -> str:
    resp = client.post(BASE, json=payload, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.fixture
def keboola_conn(seeded_app):
    return _create(
        seeded_app["client"],
        seeded_app["admin_token"],
        name="kbc",
        source_type="keboola",
        config={"stack_url": "https://connection.example.com"},
        token_env="KEBOOLA_STORAGE_TOKEN",
    )


@pytest.fixture
def snowflake_conn(seeded_app):
    return _create(
        seeded_app["client"],
        seeded_app["admin_token"],
        name="sf",
        source_type="snowflake",
        config={
            "account": "acct-123",
            "user": "SVC",
            "database": "PROD",
            "warehouse": "WH",
        },
    )


@pytest.fixture
def databricks_conn(seeded_app):
    return _create(
        seeded_app["client"],
        seeded_app["admin_token"],
        name="dbx",
        source_type="databricks",
        config={"host": "https://example.cloud.databricks.com", "warehouse_id": "abc123"},
    )


@pytest.fixture
def bigquery_conn(seeded_app):
    return _create(
        seeded_app["client"],
        seeded_app["admin_token"],
        name="bq",
        source_type="bigquery",
        config={"project": "proj-1"},
    )


class TestKeboolaIsUnchanged:
    def test_it_still_verifies_the_storage_token(self, seeded_app, keboola_conn):
        c = seeded_app["client"]
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"owner": {"id": 7, "name": "Test Project"}}
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)

        with (
            patch("app.api.admin_source_connections.httpx.AsyncClient", return_value=mock_client),
            patch("app.api.admin._validate_url_not_private", return_value=None),
            patch.dict("os.environ", {"KEBOOLA_STORAGE_TOKEN": "fake-token"}),
        ):
            r = c.post(f"{BASE}/{keboola_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "project_name": "Test Project"}
        assert mock_client.get.call_args[0][0].endswith("/v2/storage/tokens/verify")


class TestSnowflake:
    def test_a_reachable_account_reports_ok(self, seeded_app, snowflake_conn, monkeypatch):
        seen: dict = {}

        def _probe(connection=None):
            seen["connection"] = connection
            return {"account": "acct-123", "database": "PROD", "warehouse": "WH"}

        monkeypatch.setattr("connectors.snowflake.discovery.probe_connection", _probe)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{snowflake_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["project_name"] == "acct-123/PROD"
        # The probe is handed THIS connection's row, not the instance default —
        # otherwise "Test" would report on whichever connection happens to be
        # the default rather than the one the admin clicked.
        assert seen["connection"]["id"] == snowflake_conn

    def test_an_unconfigured_connection_says_so(self, seeded_app, snowflake_conn, monkeypatch):
        monkeypatch.setattr("connectors.snowflake.discovery.probe_connection", lambda connection=None: None)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{snowflake_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "credential" in body["error"]

    def test_a_driver_failure_is_classified_not_echoed(self, seeded_app, snowflake_conn, monkeypatch):
        """The raw driver text can carry SQLSTATE/request ids; the caller gets
        the one-sentence classification the browse endpoint already uses."""

        def _boom(connection=None):
            raise RuntimeError("Incorrect username or password was specified (390100)")

        monkeypatch.setattr("connectors.snowflake.discovery.probe_connection", _boom)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{snowflake_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "390100" not in body["error"]
        assert body["error"]

    def test_a_host_outside_the_allowlist_is_reported_verbatim(self, seeded_app, snowflake_conn, monkeypatch):
        """An operator misconfiguration, not an upstream fault — the message
        names the allowlist so it points somewhere useful."""
        from connectors.snowflake.discovery import RemoteAttachHostNotAllowed

        def _refuse(connection=None):
            raise RemoteAttachHostNotAllowed("Snowflake host is not in AGNES_REMOTE_ATTACH_HOST_ALLOWLIST")

        monkeypatch.setattr("connectors.snowflake.discovery.probe_connection", _refuse)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{snowflake_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "ALLOWLIST" in body["error"]

    def test_an_unrelated_value_error_is_classified_not_echoed(self, seeded_app, snowflake_conn, monkeypatch):
        """Verbatim pass-through is for the allowlist refusal ONLY.

        The probe path raises ``ValueError`` for several other reasons — a
        rejected identifier, a key that will not parse — and echoing those
        unclassified hands the admin raw library text (and, for a PEM
        failure, text derived from the credential itself) instead of the
        one-sentence classification every other driver failure gets.
        """

        def _boom(connection=None):
            raise ValueError("Could not deserialize key data: bad base64 in PEM body")

        monkeypatch.setattr("connectors.snowflake.discovery.probe_connection", _boom)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{snowflake_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "PEM" not in body["error"]
        assert "base64" not in body["error"]
        assert body["error"]

    def test_a_hanging_probe_is_bounded_and_reported_as_a_timeout(self, seeded_app, snowflake_conn, monkeypatch):
        """The Snowflake branch had no timeout at all, where the Keboola one
        is 10s-bounded: an unreachable account (a dropped SYN, a wedged
        warehouse) held the admin request — and a worker — open indefinitely.
        """
        import threading
        import time

        import app.api.admin_source_connections as asc

        release = threading.Event()

        def _hang(connection=None):
            # Bounded so the abandoned worker thread cannot outlive the test
            # run; the endpoint must answer long before this returns.
            release.wait(30)
            return {"account": "a", "database": "d", "warehouse": "w"}

        monkeypatch.setattr("connectors.snowflake.discovery.probe_connection", _hang)
        monkeypatch.setattr(asc, "_SNOWFLAKE_PROBE_TIMEOUT_S", 0.2)
        c = seeded_app["client"]

        started = time.monotonic()
        try:
            r = c.post(f"{BASE}/{snowflake_conn}/test", headers=_auth(seeded_app["admin_token"]))
        finally:
            release.set()
        elapsed = time.monotonic() - started

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "timed out" in body["error"]
        # A structured failure, not "it eventually errored": the answer has
        # to arrive on the timeout, not when the probe finally returns.
        assert elapsed < 10, elapsed

    def test_it_never_asks_for_a_stack_url(self, seeded_app, snowflake_conn, monkeypatch):
        """The regression this whole branch exists for: a Snowflake row has no
        `stack_url`, and the Keboola-shaped handler failed on that field."""
        monkeypatch.setattr(
            "connectors.snowflake.discovery.probe_connection",
            lambda connection=None: {"account": "a", "database": "d", "warehouse": "w"},
        )
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{snowflake_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        assert "stack_url" not in r.text


class TestDatabricks:
    """TCRD-277: the two-stage probe behind ``connectors.databricks.
    discovery.probe_connection`` — mirrors ``TestSnowflake``'s coverage plus
    the warehouse-state cases the ticket's failure-mode table names."""

    def test_a_running_warehouse_reports_ok(self, seeded_app, databricks_conn, monkeypatch):
        from connectors.databricks.discovery import ProbeResult

        seen: dict = {}

        def _probe(connection=None, **_kwargs):
            seen["connection"] = connection
            return ProbeResult(ok=True, state="RUNNING", warehouse_name="Main Warehouse")

        monkeypatch.setattr("connectors.databricks.discovery.probe_connection", _probe)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["project_name"] == "Main Warehouse"
        assert "wait" not in body
        # The probe is handed THIS connection's row, not the instance default.
        assert seen["connection"]["id"] == databricks_conn

    def test_a_starting_warehouse_is_ok_and_notes_the_wait(self, seeded_app, databricks_conn, monkeypatch):
        from connectors.databricks.discovery import ProbeResult

        monkeypatch.setattr(
            "connectors.databricks.discovery.probe_connection",
            lambda connection=None, **_kwargs: ProbeResult(
                ok=True, state="STARTING", warehouse_name="Cold Warehouse", wait=True
            ),
        )
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True
        assert body["wait"] is True
        assert "starting" in body["detail"]

    def test_a_deleted_warehouse_reports_failure(self, seeded_app, databricks_conn, monkeypatch):
        from connectors.databricks.discovery import ProbeResult

        monkeypatch.setattr(
            "connectors.databricks.discovery.probe_connection",
            lambda connection=None, **_kwargs: ProbeResult(
                ok=False, state="DELETED", error="warehouse is deleted — pick another"
            ),
        )
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "deleted" in body["error"]

    def test_an_unconfigured_connection_says_so(self, seeded_app, databricks_conn, monkeypatch):
        monkeypatch.setattr("connectors.databricks.discovery.probe_connection", lambda connection=None, **_kwargs: None)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "credential" in body["error"]

    def test_a_host_outside_the_allowlist_is_reported_verbatim(self, seeded_app, databricks_conn, monkeypatch):
        from connectors.databricks.discovery import RemoteAttachHostNotAllowed

        def _refuse(connection=None, **_kwargs):
            raise RemoteAttachHostNotAllowed("Databricks host is not in AGNES_REMOTE_ATTACH_HOST_ALLOWLIST")

        monkeypatch.setattr("connectors.databricks.discovery.probe_connection", _refuse)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "ALLOWLIST" in body["error"]

    def test_a_transport_failure_is_classified_by_status(self, seeded_app, databricks_conn, monkeypatch):
        """``.status is None`` (DNS/TLS/connect) reads as "did not answer" —
        not the raw driver text, which could carry request internals."""
        from connectors.databricks.client import DatabricksApiError

        def _boom(connection=None, **_kwargs):
            raise DatabricksApiError("Connection refused to dbc-xyz.cloud.databricks.com", status=None)

        monkeypatch.setattr("connectors.databricks.discovery.probe_connection", _boom)
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "typo" in body["error"]
        assert "dbc-xyz" not in body["error"]

    def test_a_401_is_classified_as_a_bad_token(self, seeded_app, databricks_conn, monkeypatch):
        from connectors.databricks.client import DatabricksApiError

        monkeypatch.setattr(
            "connectors.databricks.discovery.probe_connection",
            lambda connection=None, **_kwargs: (_ for _ in ()).throw(
                DatabricksApiError("denied", status=401, code="PERMISSION_DENIED")
            ),
        )
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "expired or revoked" in body["error"]
        assert "PERMISSION_DENIED" not in body["error"]

    def test_a_404_is_classified_as_a_wrong_warehouse_id(self, seeded_app, databricks_conn, monkeypatch):
        from connectors.databricks.client import DatabricksApiError

        monkeypatch.setattr(
            "connectors.databricks.discovery.probe_connection",
            lambda connection=None, **_kwargs: (_ for _ in ()).throw(DatabricksApiError("not found", status=404)),
        )
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "no warehouse with that id" in body["error"]

    def test_a_hanging_probe_is_bounded_and_reported_as_a_timeout(self, seeded_app, databricks_conn, monkeypatch):
        import threading
        import time

        import app.api.admin_source_connections as asc

        release = threading.Event()

        def _hang(connection=None, **_kwargs):
            release.wait(30)
            from connectors.databricks.discovery import ProbeResult

            return ProbeResult(ok=True, state="RUNNING")

        monkeypatch.setattr("connectors.databricks.discovery.probe_connection", _hang)
        monkeypatch.setattr(asc, "_DATABRICKS_PROBE_TIMEOUT_S", 0.2)
        c = seeded_app["client"]

        started = time.monotonic()
        try:
            r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))
        finally:
            release.set()
        elapsed = time.monotonic() - started

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert "timed out" in body["error"]
        assert elapsed < 10, elapsed

    def test_it_never_asks_for_a_stack_url(self, seeded_app, databricks_conn, monkeypatch):
        from connectors.databricks.discovery import ProbeResult

        monkeypatch.setattr(
            "connectors.databricks.discovery.probe_connection",
            lambda connection=None, **_kwargs: ProbeResult(ok=True, state="RUNNING", warehouse_name="wh"),
        )
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{databricks_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        assert "stack_url" not in r.text


class TestUnsupportedSourceType:
    def test_bigquery_gets_an_honest_answer(self, seeded_app, bigquery_conn):
        c = seeded_app["client"]

        r = c.post(f"{BASE}/{bigquery_conn}/test", headers=_auth(seeded_app["admin_token"]))

        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is False
        assert body["status"] == "unsupported"
        assert body["detail"] == "connection test is not implemented for bigquery yet"
        # No Keboola vocabulary in an answer about a BigQuery connection.
        assert "stack_url" not in r.text
        assert "token" not in r.text


class TestMissingConnection:
    def test_unknown_id_is_still_a_404(self, seeded_app):
        c = seeded_app["client"]
        r = c.post(f"{BASE}/nope/test", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 404, r.text
