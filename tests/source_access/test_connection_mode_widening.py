from __future__ import annotations

import pytest

BASE = "/api/admin/source-connections"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _create(c, token, name, *, mode, is_default, **extra):
    config = {"project": "my-test-project"}
    if mode is not None:
        config["enforcement_mode"] = mode
    return c.post(
        BASE,
        json={
            "name": name,
            "source_type": "bigquery",
            "is_default": is_default,
            "config": config,
            "confirm_connection_change": True,
            **extra,
        },
        headers=_auth(token),
    )


def _created(c, token, name, *, mode, is_default):
    r = _create(c, token, name, mode=mode, is_default=is_default)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _put(c, token, connection_id, body):
    return c.put(f"{BASE}/{connection_id}", json={**body, "confirm_connection_change": True}, headers=_auth(token))


def _seed(row_id, *, connection_id=None):
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=row_id,
        name=row_id,
        source_type="bigquery",
        bucket="fin",
        source_table=row_id,
        query_mode="remote",
        connection_id=connection_id,
    )


def _assert_widen_refusal(r, tables):
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "enforcement_mode_would_widen"
    assert detail["connection"] == "bigquery"
    assert detail["tables"] == tables
    assert "confirm_widen" in detail["hint"]


@pytest.fixture
def api(seeded_app):
    return seeded_app["client"], seeded_app["admin_token"]


@pytest.fixture
def audit(monkeypatch):
    import app.api.admin_source_connections as mod

    calls: list[dict] = []
    original = mod.log_safe

    def capture(**kwargs):
        calls.append(kwargs)
        original(**kwargs)

    monkeypatch.setattr(mod, "log_safe", capture)
    return calls


def test_deleting_a_passthrough_default_needs_confirmation(api, audit):
    c, token = api
    cid = _created(c, token, "bq", mode="passthrough", is_default=True)
    _seed("bq_ue")
    r = c.delete(f"{BASE}/{cid}", params={"confirm_connection_change": "true"}, headers=_auth(token))
    _assert_widen_refusal(r, ["bq_ue"])
    assert c.get(f"{BASE}/{cid}", headers=_auth(token)).status_code == 200

    r = c.delete(
        f"{BASE}/{cid}", params={"confirm_connection_change": "true", "confirm_widen": "true"}, headers=_auth(token)
    )
    assert r.status_code == 204, r.text
    entry = next(a for a in audit if a["action"] == "source_connection.delete")
    assert entry["params"]["enforcement_mode"] == {"before": "passthrough", "after": None}
    assert entry["params"]["tables_widened"] == 1


def test_demoting_a_passthrough_default_needs_confirmation(api):
    c, token = api
    cid = _created(c, token, "bq", mode="passthrough", is_default=True)
    _seed("bq_ue")
    _assert_widen_refusal(_put(c, token, cid, {"is_default": False}), ["bq_ue"])
    r = _put(c, token, cid, {"is_default": False, "confirm_widen": True})
    assert r.status_code == 200, r.text


def test_promoting_a_service_connection_over_a_passthrough_default_names_the_unpinned_tables(api):
    c, token = api
    default = _created(c, token, "bq-pt", mode="passthrough", is_default=True)
    other = _created(c, token, "bq-svc", mode="service", is_default=False)
    _seed("bq_unpinned")
    _seed("bq_pinned", connection_id=default)
    _assert_widen_refusal(_put(c, token, other, {"is_default": True}), ["bq_unpinned"])
    assert _put(c, token, other, {"is_default": True, "confirm_widen": True}).status_code == 200


def test_creating_a_service_default_over_a_passthrough_default_needs_confirmation(api):
    c, token = api
    _created(c, token, "bq-pt", mode="passthrough", is_default=True)
    _seed("bq_ue")
    _assert_widen_refusal(_create(c, token, "bq-svc", mode="service", is_default=True), ["bq_ue"])
    r = _create(c, token, "bq-svc", mode="service", is_default=True, confirm_widen=True)
    assert r.status_code == 201, r.text


def test_switching_a_connection_to_service_needs_confirmation(api, audit):
    c, token = api
    _created(c, token, "bq-default", mode="service", is_default=True)
    other = _created(c, token, "bq-pt", mode="passthrough", is_default=False)
    _seed("bq_pinned", connection_id=other)
    body = {"config": {"project": "my-test-project", "enforcement_mode": "service"}}
    _assert_widen_refusal(_put(c, token, other, body), ["bq_pinned"])
    r = _put(c, token, other, {**body, "confirm_widen": True})
    assert r.status_code == 200, r.text
    assert r.json()["enforcement_mode"] == "service"
    entry = [a for a in audit if a["action"] == "source_connection.update"][-1]
    assert entry["params"]["enforcement_mode"] == {"before": "passthrough", "after": "service"}
    assert entry["params"]["tables_widened"] == 1


def test_switching_to_service_without_tables_needs_no_confirmation(api):
    c, token = api
    cid = _created(c, token, "bq", mode="passthrough", is_default=True)
    r = _put(c, token, cid, {"config": {"project": "my-test-project", "enforcement_mode": "service"}})
    assert r.status_code == 200, r.text


def test_a_mode_change_is_audited_with_both_values(api, audit):
    c, token = api
    cid = _created(c, token, "bq", mode="service", is_default=True)
    r = _put(c, token, cid, {"config": {"project": "my-test-project", "enforcement_mode": "passthrough"}})
    assert r.status_code == 200, r.text
    entry = [a for a in audit if a["action"] == "source_connection.update"][-1]
    assert entry["params"]["enforcement_mode"] == {"before": "service", "after": "passthrough"}
    assert "tables_widened" not in entry["params"]


def test_an_edit_that_keeps_the_mode_records_no_transition(api, audit):
    c, token = api
    cid = _created(c, token, "bq", mode="passthrough", is_default=True)
    assert _put(c, token, cid, {"config": {"project": "another-project"}}).status_code == 200
    entry = [a for a in audit if a["action"] == "source_connection.update"][-1]
    assert "enforcement_mode" not in entry["params"]


def test_top_level_mode_updates_only_the_mode(api):
    c, token = api
    cid = _created(c, token, "bq", mode="service", is_default=True)
    r = _put(c, token, cid, {"enforcement_mode": "passthrough"})
    assert r.status_code == 200, r.text
    assert r.json()["config"]["project"] == "my-test-project"
    assert r.json()["config"]["enforcement_mode"] == "passthrough"
    assert r.json()["enforcement_mode"] == "passthrough"


def test_top_level_mode_is_gated_like_a_config_change(api):
    c, token = api
    cid = _created(c, token, "bq", mode="passthrough", is_default=True)
    _seed("bq_ue")
    _assert_widen_refusal(_put(c, token, cid, {"enforcement_mode": "service"}), ["bq_ue"])


def test_top_level_mode_rejects_bad_input(api):
    c, token = api
    cid = _created(c, token, "bq", mode="service", is_default=True)
    assert _put(c, token, cid, {"enforcement_mode": "mirror"}).status_code == 422
    r = _put(
        c,
        token,
        cid,
        {"enforcement_mode": "passthrough", "config": {"project": "my-test-project", "enforcement_mode": "service"}},
    )
    assert r.status_code == 422


def test_top_level_mode_is_bigquery_only(api):
    c, token = api
    r = c.post(
        BASE,
        json={"name": "kbc", "source_type": "keboola", "config": {}, "is_default": False},
        headers=_auth(token),
    )
    assert r.status_code == 201, r.text
    assert _put(c, token, r.json()["id"], {"enforcement_mode": "service"}).status_code == 422
