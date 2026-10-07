from __future__ import annotations

import asyncio
import contextlib
import os
from pathlib import Path

import pytest
import yaml

CONNECTIONS = "/api/admin/source-connections"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _loop_running() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@pytest.fixture
def lease_entries(monkeypatch):
    from src.source_access import modes

    entries: list[bool] = []
    real = modes.enforcement_write_lease

    @contextlib.contextmanager
    def spy():
        entries.append(_loop_running())
        with real():
            yield

    monkeypatch.setattr(modes, "enforcement_write_lease", spy)
    return entries


@pytest.fixture
def env(seeded_app):
    from app.instance_config import reset_cache
    from src.repositories import source_connections_repo, table_registry_repo

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"data_source": {"bigquery": {"project": "my-test-project"}}}))
    reset_cache()
    source_connections_repo().create(
        id="bq-default",
        name="bq-default",
        source_type="bigquery",
        config={"project": "my-test-project", "enforcement_mode": "service"},
        token_env=None,
        is_default=False,
        created_by="admin1",
    )
    table_registry_repo().register(
        id="bq_t", name="bq_t", source_type="bigquery", bucket="fin", source_table="t", query_mode="remote"
    )
    yield seeded_app["client"], seeded_app["admin_token"]
    reset_cache()


_WRITES = {
    "create_connection": lambda c, h: c.post(
        CONNECTIONS,
        json={"name": "bq-new", "source_type": "bigquery", "is_default": False, "config": {"project": "p"}},
        headers=h,
    ),
    "update_connection": lambda c, h: c.put(
        f"{CONNECTIONS}/bq-default",
        json={"config": {"project": "my-test-project", "enforcement_mode": "service"}},
        headers=h,
    ),
    "delete_connection": lambda c, h: c.delete(f"{CONNECTIONS}/bq-default", headers=h),
    "update_table": lambda c, h: c.put("/api/admin/registry/bq_t", json={"description": "d"}, headers=h),
    "unregister_table": lambda c, h: c.delete("/api/admin/registry/bq_t", headers=h),
    "server_config_project": lambda c, h: c.post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"bigquery": {"project": "p2"}}}, "confirm_connection_change": True},
        headers=h,
    ),
    "server_config_project_fallback": lambda c, h: c.post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"bigquery": None}}, "confirm_connection_change": True},
        headers=h,
    ),
    "server_config_location": lambda c, h: c.post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"bigquery": {"location": "EU"}}}, "confirm_connection_change": True},
        headers=h,
    ),
    "configure_same_project": lambda c, h: c.post(
        "/api/admin/configure",
        json={"data_source": "bigquery", "bigquery_project": "my-test-project", "confirm_connection_change": True},
        headers=h,
    ),
    "configure_project": lambda c, h: c.post(
        "/api/admin/configure",
        json={"data_source": "bigquery", "bigquery_project": "p2", "confirm_connection_change": True},
        headers=h,
    ),
}


@pytest.mark.parametrize("write", sorted(_WRITES))
def test_the_bigquery_enforcement_lease_is_held_off_the_event_loop(env, lease_entries, write):
    c, token = env

    r = _WRITES[write](c, _auth(token))

    assert r.status_code < 300, r.text
    assert lease_entries, "the write did not take the BigQuery enforcement lease"
    assert not any(lease_entries), "the lease was entered on the event loop"


def test_a_busy_lease_answers_a_retryable_conflict(monkeypatch):
    import src.db_pg as db_pg
    from fastapi import HTTPException

    from src.source_access import modes

    @contextlib.contextmanager
    def busy():
        raise db_pg.BigQueryEnforcementLeaseBusy("held elsewhere")
        yield

    monkeypatch.setattr(db_pg, "bigquery_enforcement_lease", busy)

    with pytest.raises(HTTPException) as exc, modes.enforcement_write_lease():
        pass

    assert exc.value.status_code == 409
    assert exc.value.detail["reason"] == "enforcement_change_in_progress"
    assert exc.value.detail["connection"] == "bigquery"
    assert "retry" in exc.value.detail["hint"].lower()


@pytest.mark.parametrize("write", ["update_table", "unregister_table"])
def test_a_table_write_decides_on_the_lease_from_the_row_it_locked(env, lease_entries, monkeypatch, write):
    import app.api.admin as admin

    monkeypatch.setattr(admin, "_registered_as_bigquery", lambda _table_id: False)
    c, token = env

    r = _WRITES[write](c, _auth(token))

    assert r.status_code < 300, r.text
    assert lease_entries, "a BigQuery row was written without the BigQuery enforcement lease"
