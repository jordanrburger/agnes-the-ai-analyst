from __future__ import annotations

import pytest

from ._hr_util import write_settings
from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

SOURCES = "/api/admin/directory/sources"
PUBLIC = "https://agnes.lumen-labs.example"


class World:
    def __init__(self, client, token, engine, tmp_path):
        self.client, self.token, self.engine, self.tmp_path = client, token, engine, tmp_path

    def rows(self, query: str, **params):
        import sqlalchemy as sa

        with self.engine.connect() as conn:
            return conn.execute(sa.text(query), params).mappings().all()


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine):
    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    write_settings(tmp_path, public_url=PUBLIC)
    return World(client, token, pg_engine, tmp_path)


def _admin(world, method: str, path: str, **kwargs):
    return world.client.request(method, path, headers={"Authorization": f"Bearer {world.token}"}, **kwargs)


def test_adding_a_scim_source_validates_the_name_and_a_token_is_issued_for_it(world):
    assert _admin(world, "POST", SOURCES, json={"name": "admin", "kind": "scim"}).status_code == 422
    assert _admin(world, "POST", SOURCES, json={"name": "idp", "kind": "ldap"}).status_code == 422

    created = _admin(world, "POST", SOURCES, json={"name": "idp-scim", "kind": "scim"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "scim" and body["rank"] == 1 and body["scim_users"] == 0
    assert body["scim_endpoint"] == f"{PUBLIC}/scim/v2"
    assert _admin(world, "POST", SOURCES, json={"name": "idp-scim", "kind": "scim"}).status_code == 409

    shown = _admin(world, "GET", f"{SOURCES}/idp-scim")
    assert shown.status_code == 200 and shown.json()["name"] == "idp-scim"
    assert _admin(world, "GET", f"{SOURCES}/missing").status_code == 404

    token = _admin(world, "POST", f"{SOURCES}/idp-scim/scim-token", json={}).json()
    assert token["scim_endpoint"].endswith("/scim/v2") and token["token"]
    assert _admin(world, "POST", f"{SOURCES}/missing/scim-token", json={}).status_code == 404
    assert "scim_token" not in _admin(world, "GET", f"{SOURCES}/idp-scim").text
    kinds = [r["action"] for r in world.rows("SELECT action FROM audit_log")]
    assert "directory.source_add" in kinds and "directory.scim_token_issue" in kinds


def test_a_scim_source_is_moved_and_removed_for_good(world):
    assert _admin(world, "POST", SOURCES, json={"name": "idp-scim", "kind": "scim"}).status_code == 201
    moved = _admin(world, "PATCH", f"{SOURCES}/idp-scim", json={"rank": 1})
    assert moved.status_code == 200
    assert _admin(world, "PATCH", f"{SOURCES}/idp-scim", json={}).status_code == 422
    removed = _admin(world, "DELETE", f"{SOURCES}/idp-scim")
    assert removed.status_code == 200 and removed.json()["plan_id"] is None
    assert _admin(world, "GET", f"{SOURCES}/idp-scim").status_code == 404


def test_every_source_route_refuses_while_the_people_switch_is_off_even_with_the_directory_on(world):
    import yaml

    from app import instance_config

    assert _admin(world, "POST", SOURCES, json={"name": "idp-scim", "kind": "scim"}).status_code == 201
    (world.tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"features": {"people": False, "directory": True}})
    )
    instance_config._instance_config = None
    named = f"{SOURCES}/idp-scim"
    calls = (
        ("POST", SOURCES, {"name": "other", "kind": "scim"}),
        ("GET", named, None),
        ("POST", f"{named}/scim-token", {}),
        ("PATCH", named, {"rank": 1}),
        ("DELETE", named, None),
    )
    seen = [
        (method, path, r.status_code, r.json()["detail"]["error"])
        for method, path, body in calls
        for r in [_admin(world, method, path, **({"json": body} if body is not None else {}))]
    ]
    assert [(m, p, c, e) for m, p, c, e in seen if (c, e) != (409, "people_disabled")] == []
    assert world.rows("SELECT count(*) AS n FROM org_sources WHERE source = 'other'")[0]["n"] == 0
