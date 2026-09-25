"""POST /api/admin/register-table — connection_id acceptance and validation.

Tests the optional ``connection_id`` field added to the register-table endpoint
and the CLI command.  Covers:

- registering without connection_id → 201 (baseline, no regression)
- registering with a valid connection_id → 201
- registering with an unknown connection_id → 400
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _base_payload(name: str = "my_table") -> dict:
    return {
        "name": name,
        "source_type": "keboola",
        "bucket": "in.c-main",
        "source_table": "events",
        "query_mode": "local",
    }


def _sf_payload(name: str = "sf_table", **overrides) -> dict:
    p = {
        "name": name,
        "source_type": "snowflake",
        "bucket": "public",
        "source_table": "orders",
        "query_mode": "remote",
    }
    p.update(overrides)
    return p


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def _conn_id(seeded_app) -> str:
    """Create a source connection and return its id."""
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    cid = "conn-test-abc123"
    repo.create(
        id=cid,
        name="test-keboola-conn",
        source_type="keboola",
        config={"stack_url": "https://connection.keboola.com"},
        token_env="KEBOOLA_STORAGE_TOKEN",
        is_default=False,
    )
    return cid


@pytest.fixture
def _sf_conn_id(seeded_app) -> str:
    """Create a Snowflake source connection and return its id."""
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    cid = "conn-test-sf001"
    repo.create(
        id=cid,
        name="test-snowflake-conn",
        source_type="snowflake",
        config={"account": "xy12345"},
        token_env="SNOWFLAKE_PASSWORD",
        is_default=False,
    )
    return cid


@pytest.fixture
def snowflake_instance(monkeypatch):
    """Patch instance.yaml so Snowflake settings resolve, mirroring
    tests/test_snowflake_connector.py's fixture of the same name."""
    cfg = {
        "data_source": {
            "type": "snowflake",
            "snowflake": {
                "account": "xy12345",
                "user": "alice",
                "database": "analytics",
                "warehouse": "compute_wh",
                "role": "analyst",
                "token_env": "SNOWFLAKE_PASSWORD",
            },
        },
    }
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda: cfg, raising=False)
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "secret")
    from app.instance_config import reset_cache

    reset_cache()
    yield cfg
    reset_cache()


@pytest.fixture
def stub_snowflake_extract(monkeypatch):
    from unittest.mock import MagicMock

    rebuild = MagicMock(return_value={"tables_registered": 1, "errors": [], "skipped": False})
    monkeypatch.setattr("connectors.snowflake.extract_init.rebuild_from_registry", rebuild)
    return rebuild


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_register_table_without_connection_id(seeded_app):
    """Baseline: register without connection_id still returns 201."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    r = c.post(
        "/api/admin/register-table",
        json=_base_payload("no_conn_table"),
        headers=_auth(token),
    )
    assert r.status_code == 201
    data = r.json()
    assert data["id"] == "no_conn_table"


def test_register_table_with_valid_connection_id(seeded_app, _conn_id):
    """Providing a connection_id that exists → 201; id round-trips in response."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    payload = _base_payload("with_conn_table")
    payload["connection_id"] = _conn_id

    r = c.post(
        "/api/admin/register-table",
        json=payload,
        headers=_auth(token),
    )
    assert r.status_code == 201
    assert r.json()["id"] == "with_conn_table"


def test_register_table_with_no_connection_of_that_type_reports_unverified(seeded_app):
    """TCRD-277 item 2: the actual defect. A fresh instance (its `data_
    source.type` unset, defaulting to 'local'/'csv') lets a
    `source_type=keboola` registration through `_validate_source_type_
    configured`'s bootstrap-permissive branch even though NOTHING backs
    keboola on it — no `source_connections` row, no credential. Pre-fix this
    answered a bare `{"status": "registered"}`, indistinguishable from a
    table pointed at a real, working connection. `seeded_app` creates no
    keboola `source_connections` row, so this is exactly that instance."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    r = c.post(
        "/api/admin/register-table",
        json=_base_payload("no_kbc_conn_table"),
        headers=_auth(token),
    )
    assert r.status_code == 201
    assert r.json()["status"] == "registered_unverified"


def test_register_table_with_a_configured_connection_of_that_type_reports_registered(seeded_app, _conn_id):
    """The predicate is "does a `source_connections` row of this source_type
    exist", not "is a specific `connection_id` pinned/verified" — a keboola
    connection existing anywhere is enough to answer `registered`, whether
    or not this particular row names it via `connection_id`."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    r = c.post(
        "/api/admin/register-table",
        json=_base_payload("has_kbc_conn_table"),
        headers=_auth(token),
    )
    assert r.status_code == 201
    assert r.json()["status"] == "registered"


def test_register_table_local_source_type_is_never_flagged_unverified(seeded_app):
    """`local`/`jira` never populate `source_connections` at all (webhook /
    direct-upload ingestion — no connection concept), so the predicate must
    exempt them; otherwise every local/jira table would read
    `registered_unverified` forever, which is not the defect this closes."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    payload = _base_payload("local_status_table")
    payload["source_type"] = "local"

    r = c.post(
        "/api/admin/register-table",
        json=payload,
        headers=_auth(token),
    )
    assert r.status_code == 201
    assert r.json()["status"] == "registered"


def test_register_table_with_unknown_connection_id(seeded_app):
    """Providing a connection_id that does not exist → 400."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    payload = _base_payload("bad_conn_table")
    payload["connection_id"] = "does-not-exist"

    r = c.post(
        "/api/admin/register-table",
        json=payload,
        headers=_auth(token),
    )
    assert r.status_code == 400
    assert "does-not-exist" in r.json().get("detail", "")


# ---------------------------------------------------------------------------
# Snowflake — the acceptance-critical regression coverage. Every Snowflake
# registration path (CLI, web UI) previously left connection_id NULL; these
# prove the field round-trips through POST /api/admin/register-table for
# Snowflake specifically, the same way it already did for Keboola above.
# ---------------------------------------------------------------------------


def test_register_snowflake_table_without_connection_id(seeded_app, snowflake_instance, stub_snowflake_extract):
    """Baseline: register without connection_id still returns 201."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    r = c.post(
        "/api/admin/register-table",
        json=_sf_payload("sf_no_conn_table"),
        headers=_auth(token),
    )
    assert r.status_code == 201
    assert r.json()["id"] == "sf_no_conn_table"


def test_register_snowflake_table_with_valid_connection_id(
    seeded_app, snowflake_instance, stub_snowflake_extract, _sf_conn_id
):
    """A valid connection_id round-trips into the persisted row — the
    regression this PR fixes: pre-fix, no Snowflake registration path ever
    sent connection_id, so it was always NULL regardless of what the admin
    picked."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    payload = _sf_payload("sf_with_conn_table")
    payload["connection_id"] = _sf_conn_id

    r = c.post(
        "/api/admin/register-table",
        json=payload,
        headers=_auth(token),
    )
    assert r.status_code == 201
    assert r.json()["id"] == "sf_with_conn_table"

    from src.repositories import table_registry_repo

    row = table_registry_repo().get("sf_with_conn_table")
    assert row is not None
    assert row["connection_id"] == _sf_conn_id


def test_register_snowflake_table_with_unknown_connection_id(seeded_app, snowflake_instance):
    """Providing a connection_id that does not exist → 400, same as Keboola."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    payload = _sf_payload("sf_bad_conn_table")
    payload["connection_id"] = "does-not-exist"

    r = c.post(
        "/api/admin/register-table",
        json=payload,
        headers=_auth(token),
    )
    assert r.status_code == 400
    assert "does-not-exist" in r.json().get("detail", "")


# ---------------------------------------------------------------------------
# PUT /api/admin/registry/{id} — fixing an existing NULL connection_id row
# without delete + recreate.
# ---------------------------------------------------------------------------


def test_update_table_sets_connection_id_on_null_row(
    seeded_app, snowflake_instance, stub_snowflake_extract, _sf_conn_id
):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    r = c.post(
        "/api/admin/register-table",
        json=_sf_payload("sf_fix_conn_table"),
        headers=_auth(token),
    )
    assert r.status_code == 201

    from src.repositories import table_registry_repo

    assert table_registry_repo().get("sf_fix_conn_table")["connection_id"] is None

    r = c.put(
        "/api/admin/registry/sf_fix_conn_table",
        json={"connection_id": _sf_conn_id},
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert table_registry_repo().get("sf_fix_conn_table")["connection_id"] == _sf_conn_id


def test_update_table_with_unknown_connection_id(seeded_app, snowflake_instance, stub_snowflake_extract):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]

    r = c.post(
        "/api/admin/register-table",
        json=_sf_payload("sf_fix_conn_bad"),
        headers=_auth(token),
    )
    assert r.status_code == 201

    r = c.put(
        "/api/admin/registry/sf_fix_conn_bad",
        json={"connection_id": "does-not-exist"},
        headers=_auth(token),
    )
    assert r.status_code == 400
    assert "does-not-exist" in r.json().get("detail", "")


# ---------------------------------------------------------------------------
# source_type coherence: omitted vs explicit null vs a different type
# ---------------------------------------------------------------------------


def test_a_legacy_payload_that_omits_source_type_still_registers(seeded_app, _conn_id):
    """`RegisterTableRequest.source_type` is nullable for legacy clients, and
    pinning a connection never used to require declaring one — only that the
    connection existed. Comparing the connection's concrete type against the
    omitted `None` rejected every such payload with "is a 'keboola'
    connection, not None"."""
    c = seeded_app["client"]
    payload = _base_payload("legacy_no_source_type")
    payload.pop("source_type")
    payload["connection_id"] = _conn_id

    r = c.post("/api/admin/register-table", json=payload, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 201, r.text


def test_a_wrong_type_connection_is_still_refused_when_the_type_is_declared(seeded_app, _sf_conn_id):
    """The check the omitted-type tolerance must not weaken: declaring
    `keboola` while pinning a snowflake connection stays a 400."""
    c = seeded_app["client"]
    payload = _base_payload("mismatched_conn")
    payload["connection_id"] = _sf_conn_id

    r = c.post("/api/admin/register-table", json=payload, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 400, r.text
    assert "connection" in r.json()["detail"]


def test_the_dry_run_precheck_refuses_what_the_real_register_refuses(seeded_app, _sf_conn_id):
    """`--dry-run` posts this payload and reports the answer as whether
    registration can proceed. The non-bigquery precheck returned OK before
    reaching any coherence check, so the dry run passed and the identical
    POST without `--dry-run` came back 400."""
    c = seeded_app["client"]
    payload = _base_payload("precheck_mismatched_conn")
    payload["connection_id"] = _sf_conn_id
    headers = _auth(seeded_app["admin_token"])

    pre = c.post("/api/admin/register-table/precheck", json=payload, headers=headers)
    real = c.post("/api/admin/register-table", json=payload, headers=headers)
    assert pre.status_code == real.status_code == 400, (pre.text, real.text)
    assert pre.json()["detail"] == real.json()["detail"]


def test_a_valid_pairing_still_prechecks_ok(seeded_app, _conn_id):
    """The precheck must not start refusing coherent payloads."""
    c = seeded_app["client"]
    payload = _base_payload("precheck_ok_conn")
    payload["connection_id"] = _conn_id

    r = c.post("/api/admin/register-table/precheck", json=payload, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True


class TestUpdateTableSourceTypeIsNotCleared:
    """PUT distinguishes "field omitted" from "field sent as null" for every
    other field; `source_type` read both as "keep existing", then persisted
    the null anyway."""

    def _register(self, c, headers, name, conn_id):
        payload = _base_payload(name)
        payload["connection_id"] = conn_id
        r = c.post("/api/admin/register-table", json=payload, headers=headers)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def test_omitted_source_type_keeps_the_row_on_its_current_type(self, seeded_app, _conn_id):
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        tid = self._register(c, headers, "upd_omitted", _conn_id)

        r = c.put(f"/api/admin/registry/{tid}", json={"description": "touched"}, headers=headers)
        assert r.status_code == 200, r.text

        from src.repositories import table_registry_repo

        assert table_registry_repo().get(tid)["source_type"] == "keboola"

    def test_explicit_null_source_type_is_refused(self, seeded_app, _conn_id):
        """Pre-fix this validated against the type the row was LEAVING and
        then wrote the null, so the row ended up with no source_type at all
        and every source-specific sync path skipped it."""
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        tid = self._register(c, headers, "upd_nulled", _conn_id)

        r = c.put(f"/api/admin/registry/{tid}", json={"source_type": None}, headers=headers)
        assert r.status_code == 400, r.text
        assert "source_type cannot be cleared" in r.json()["detail"]

        from src.repositories import table_registry_repo

        assert table_registry_repo().get(tid)["source_type"] == "keboola", (
            "the refused PUT must not have written anything"
        )

    def test_a_different_source_type_is_judged_against_the_new_type(self, seeded_app, _conn_id):
        """Re-pinning the row to snowflake while it keeps its keboola
        connection must fail against the NEW type, not the one it leaves."""
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        tid = self._register(c, headers, "upd_retyped", _conn_id)

        r = c.put(f"/api/admin/registry/{tid}", json={"source_type": "snowflake"}, headers=headers)
        assert r.status_code == 400, r.text
        assert "not 'snowflake'" in r.json()["detail"]
