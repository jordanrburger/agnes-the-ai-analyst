from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _overview(seeded_app):
    r = seeded_app["client"].get("/api/admin/access-overview", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    return r.json()


def test_a_granted_thing_the_page_does_not_offer_is_named(seeded_app):
    from src.repositories import resource_grants_repo, table_registry_repo

    table_registry_repo().register(id="tbl_named_grant", name="Revenue by month")
    table_registry_repo().register(id="tbl_never_granted", name="Nobody was granted this")
    admin_gid = next(g["id"] for g in _overview(seeded_app)["groups"] if g["name"] == "Admin")
    resource_grants_repo().create(group_id=admin_gid, resource_type="table", resource_id="tbl_named_grant")

    ov = _overview(seeded_app)

    assert "table" not in {r["type_key"] for r in ov["resources"]}
    assert ov["grant_names"]["table:tbl_named_grant"] == "Revenue by month"
    assert "table:tbl_never_granted" not in ov["grant_names"]
