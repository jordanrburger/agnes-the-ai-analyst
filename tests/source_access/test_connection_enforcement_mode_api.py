from __future__ import annotations

import pytest

BASE = "/api/admin/source-connections"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _config(mode):
    config = {"project": "my-test-project"}
    if mode is not None:
        config["enforcement_mode"] = mode
    return config


def _create(c, token, name, *, mode, is_default):
    return c.post(
        BASE,
        json={"name": name, "source_type": "bigquery", "is_default": is_default, "config": _config(mode)},
        headers=_auth(token),
    )


def _created(c, token, name, *, mode, is_default):
    r = _create(c, token, name, mode=mode, is_default=is_default)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _put(c, token, connection_id, body):
    return c.put(f"{BASE}/{connection_id}", json={**body, "confirm_connection_change": True}, headers=_auth(token))


def _seed(row_id, *, query_mode="materialized", connection_id=None):
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=row_id,
        name=row_id,
        source_type="bigquery",
        bucket="fin",
        source_table="invoices",
        query_mode=query_mode,
        connection_id=connection_id,
        **({"source_query": "SELECT 1"} if query_mode == "materialized" else {}),
    )


@pytest.fixture
def api(seeded_app):
    return seeded_app["client"], seeded_app["admin_token"]


def test_a_mode_on_a_non_default_connection_is_accepted(api):
    c, token = api
    _created(c, token, "bq-default", mode="service", is_default=True)
    r = _create(c, token, "bq-other", mode="passthrough", is_default=False)
    assert r.status_code == 201, r.text
    assert r.json()["config"]["enforcement_mode"] == "passthrough"
    assert r.json()["enforcement_mode"] == "passthrough"
    other = r.json()["id"]
    r = _put(c, token, other, {"config": _config("service")})
    assert r.status_code == 200, r.text
    assert r.json()["enforcement_mode"] == "service"


def test_responses_expose_the_resolved_mode(api):
    c, token = api
    cid = _created(c, token, "bq-default", mode=None, is_default=True)
    listed = c.get(BASE, params={"source_type": "bigquery"}, headers=_auth(token)).json()
    rows = listed if isinstance(listed, list) else listed.get("connections", listed)
    assert next(r for r in rows if r["id"] == cid)["enforcement_mode"] == "service"
    one = c.get(f"{BASE}/{cid}", headers=_auth(token))
    assert one.status_code == 200, one.text
    assert one.json()["enforcement_mode"] == "service"


def test_unknown_value_is_422(api):
    c, token = api
    assert _create(c, token, "bq", mode="mirror", is_default=True).status_code == 422
    cid = _created(c, token, "bq2", mode=None, is_default=True)
    assert _put(c, token, cid, {"config": _config("inherit")}).status_code == 422


def test_normalized_on_save(api):
    c, token = api
    r = _create(c, token, "bq", mode=" Passthrough ", is_default=True)
    assert r.status_code == 201, r.text
    assert r.json()["config"]["enforcement_mode"] == "passthrough"


def test_passthrough_on_the_default_blocked_by_an_unpinned_materialized_row(api):
    c, token = api
    cid = _created(c, token, "bq", mode="service", is_default=True)
    _seed("bq_mat")
    _seed("bq_remote", query_mode="remote")
    r = _put(c, token, cid, {"config": _config("passthrough")})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_materialized"
    assert r.json()["detail"]["tables"] == ["bq_mat"]


def test_passthrough_on_a_non_default_connection_only_counts_its_pinned_rows(api):
    c, token = api
    _created(c, token, "bq-default", mode="service", is_default=True)
    other = _created(c, token, "bq-other", mode="service", is_default=False)
    _seed("bq_mat_unpinned")
    r = _put(c, token, other, {"config": _config("passthrough")})
    assert r.status_code == 200, r.text
    r = _put(c, token, other, {"config": _config("service")})
    assert r.status_code == 200, r.text
    _seed("bq_mat_pinned", connection_id=other)
    r = _put(c, token, other, {"config": _config("passthrough")})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["tables"] == ["bq_mat_pinned"]


def test_creating_a_passthrough_default_is_gated(api):
    c, token = api
    _seed("bq_mat")
    r = _create(c, token, "bq", mode="passthrough", is_default=True)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_materialized"


def test_promoting_a_passthrough_connection_to_default_is_gated(api):
    c, token = api
    _created(c, token, "bq-service", mode="service", is_default=True)
    other = _created(c, token, "bq-passthrough", mode="passthrough", is_default=False)
    _seed("bq_mat")
    r = _put(c, token, other, {"is_default": True})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_materialized"


def test_demoting_and_deleting_the_default_stay_allowed(api):
    c, token = api
    cid = _created(c, token, "bq", mode="service", is_default=True)
    _seed("bq_mat")
    assert _put(c, token, cid, {"is_default": False}).status_code == 200
    r = c.delete(f"{BASE}/{cid}", params={"confirm_connection_change": "true"}, headers=_auth(token))
    assert r.status_code == 204, r.text


def test_put_without_mode_keeps_the_stored_mode(api):
    c, token = api
    cid = _created(c, token, "bq", mode="passthrough", is_default=True)
    r = _put(c, token, cid, {"config": {"project": "other-project-id"}})
    assert r.status_code == 200, r.text
    assert r.json()["config"]["enforcement_mode"] == "passthrough"


def test_an_unchanged_passthrough_is_not_regated(api):
    c, token = api
    cid = _created(c, token, "bq", mode="passthrough", is_default=True)
    _seed("bq_legacy_mat")
    r = _put(c, token, cid, {"config": {"project": "other-project-id", "enforcement_mode": "passthrough"}})
    assert r.status_code == 200, r.text


def test_ducklake_file_catalog_blocks_a_passthrough_connection(api, monkeypatch):
    from src.source_access import modes

    monkeypatch.setattr(modes, "ducklake_file_catalog_active", lambda: True)
    c, token = api
    r = _create(c, token, "bq", mode="passthrough", is_default=False)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "passthrough_blocked_by_ducklake_file_catalog"


def test_the_mode_decides_effective_resolution(api):
    from src.source_access import modes

    c, token = api
    cid = _created(c, token, "bq", mode="service", is_default=True)
    row = {"id": "x", "source_type": "bigquery", "connection_id": None}
    assert modes.effective_enforcement_mode(row) == "service"
    assert _put(c, token, cid, {"config": _config("passthrough")}).status_code == 200
    assert modes.effective_enforcement_mode(row) == "passthrough"
    assert modes.any_bigquery_passthrough() is True


def test_server_config_no_longer_offers_the_mode(api):
    c, token = api
    r = c.get("/api/admin/server-config", headers=_auth(token))
    assert r.status_code == 200, r.text
    fields = r.json().get("known_fields", {})
    assert "enforcement_mode" not in (fields.get("data_source", {}) or {}).get("bigquery", {})
    assert "enforcement_mode" not in str(fields.get("data_source", {}))


def test_a_mode_only_change_needs_no_repoint_confirmation(api):
    c, token = api
    cid = _created(c, token, "bq", mode="service", is_default=True)
    _seed("bq_remote", query_mode="remote")
    _seed("bq_pinned", query_mode="remote", connection_id=cid)
    r = c.put(f"{BASE}/{cid}", json={"config": _config("passthrough")}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert r.json()["enforcement_mode"] == "passthrough"


def _scheduled(monkeypatch) -> list[int]:
    import app.api.admin as admin

    calls: list[int] = []
    monkeypatch.setattr(admin, "_schedule_bq_materialize", lambda background: calls.append(1) or False)
    return calls


def test_a_connection_mode_change_queues_the_rebuild(api, monkeypatch):
    c, token = api
    connection_id = _created(c, token, "bq-default", mode="service", is_default=True)
    _seed("bq_t", query_mode="remote")
    calls = _scheduled(monkeypatch)

    r = _put(c, token, connection_id, {"enforcement_mode": "passthrough"})

    assert r.status_code == 200, r.text
    assert calls == [1]


def test_a_connection_edit_that_changes_no_mode_queues_nothing(api, monkeypatch):
    c, token = api
    connection_id = _created(c, token, "bq-default", mode="service", is_default=True)
    _seed("bq_t", query_mode="remote")
    calls = _scheduled(monkeypatch)

    r = _put(c, token, connection_id, {"name": "renamed"})

    assert r.status_code == 200, r.text
    assert calls == []
