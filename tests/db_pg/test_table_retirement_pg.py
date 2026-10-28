from __future__ import annotations

import pytest

from app.auth.jwt import create_access_token
from src import table_retirement
from src.duckdb_conn import _open_duckdb
from src.repositories import (
    data_packages_repo,
    resource_grants_repo,
    table_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from tests.helpers.analytics_catalog import GateCatalog

pytestmark = pytest.mark.pg_only

OLD = "sf_user"
NEW = "sf_user_v2"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _package(slug: str, tables: list[str], member: str) -> None:
    group = user_groups_repo().create(name=f"{slug}-group", created_by="admin1")
    user_group_members_repo().add_member(member, group["id"], source="admin", added_by="admin1")
    pkg_id = data_packages_repo().create(
        name=slug, slug=slug, description=None, icon=None, color=None, created_by="admin1"
    )
    for table_id in tables:
        data_packages_repo().add_table(pkg_id, table_id, added_by="admin1")
    resource_grants_repo().create(group["id"], "data_package", pkg_id, assigned_by="admin1", requirement="required")


@pytest.fixture
def world(seeded_app_both, state_backend, monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(
        switches, "switch_value", lambda name: state["on"] if name == "table_retirement" else real(name)
    )
    users_repo().create(id="viewer1", email="viewer@test.com", name="Viewer")
    for table_id in (OLD, NEW):
        table_registry_repo().register(id=table_id, name=table_id, source_type="keboola", query_mode="local")
    _package("retire-both", [OLD, NEW], "analyst1")
    _package("retire-old-only", [OLD], "viewer1")

    def analytics(*_a, **_k):
        conn = _open_duckdb(":memory:")
        conn.execute(f"CREATE VIEW {OLD} AS SELECT 1 AS x")
        conn.execute(f"CREATE VIEW {NEW} AS SELECT 2 AS x")
        return GateCatalog(conn, views=[OLD, NEW])

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", analytics, raising=False)
    seeded_app_both["switch"] = state
    seeded_app_both["viewer_token"] = create_access_token("viewer1", "viewer@test.com")
    return seeded_app_both


def _retire(world, **body):
    return world["client"].put(f"/api/admin/registry/{OLD}", json=body, headers=_auth(world["admin_token"]))


def test_retired_table_names_its_successor_only_to_callers_who_can_read_it(world):
    client = world["client"]
    assert _retire(world, retired=True, replaced_by=NEW, retired_note="moved to the SCD1 feed").status_code == 200

    analyst = _auth(world["analyst_token"])
    viewer = _auth(world["viewer_token"])
    query = client.post("/api/query", json={"sql": f"SELECT x FROM {OLD}"}, headers=analyst)
    schema = client.get(f"/api/v2/schema/{OLD}", headers=analyst)
    hidden = client.get(f"/api/v2/schema/{OLD}", headers=viewer)
    successor = client.post("/api/query", json={"sql": f"SELECT x FROM {NEW}"}, headers=analyst)

    for resp in (query, schema):
        assert resp.status_code == 403, resp.text
        assert f"'{OLD}' was retired; use '{NEW}' instead" in resp.json()["detail"]
        assert "moved to the SCD1 feed" in resp.json()["detail"]
    assert hidden.status_code == 403, hidden.text
    assert "was retired and can no longer be read" in hidden.json()["detail"]
    assert NEW not in hidden.json()["detail"]
    assert "moved to the SCD1 feed" in hidden.json()["detail"]
    assert successor.status_code == 200, successor.text

    listed = {t["id"]: t for t in client.get("/api/v2/catalog", headers=analyst).json()["tables"]}
    admin_listed = {
        t["id"]: t for t in client.get("/api/v2/catalog", headers=_auth(world["admin_token"])).json()["tables"]
    }
    manifest = client.get("/api/sync/manifest", headers=analyst).json()
    packaged = {t["id"] for pkg in manifest.get("data_packages", []) for t in pkg.get("tables", [])}
    assert OLD not in listed
    assert OLD not in manifest.get("tables", {})
    assert OLD not in packaged and NEW in packaged
    assert listed[NEW]["replaces"] == [OLD]
    assert admin_listed[OLD]["retired"] == {"replaced_by": NEW, "note": "moved to the SCD1 feed"}


def test_unretire_and_switch_off_restore_the_stack_answer(world):
    client = world["client"]
    viewer = _auth(world["viewer_token"])
    _retire(world, retired=True, replaced_by=NEW)
    world["switch"]["on"] = False
    table_retirement.invalidate()
    off = client.post("/api/query", json={"sql": f"SELECT x FROM {OLD}"}, headers=viewer)
    assert off.status_code == 200, off.text
    assert _retire(world, retired=False).status_code == 404

    world["switch"]["on"] = True
    table_retirement.invalidate()
    assert _retire(world, retired=False).status_code == 200
    row = table_registry_repo().get(OLD)
    after = client.post("/api/query", json={"sql": f"SELECT x FROM {OLD}"}, headers=viewer)
    refused = client.get(f"/api/v2/schema/{NEW}", headers=viewer)

    assert (row["retired_at"], row["replaced_by"], row["retired_note"]) == (None, None, None)
    assert after.status_code == 200, after.text
    assert "is not in your stack" in refused.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"retired": True, "replaced_by": OLD},
        {"retired": True, "replaced_by": "no_such_table"},
        {"replaced_by": NEW},
    ],
)
def test_retire_refuses_an_incoherent_successor(world, body):
    resp = _retire(world, **body)

    assert resp.status_code == 422, resp.text
    assert table_registry_repo().get(OLD)["retired_at"] is None
