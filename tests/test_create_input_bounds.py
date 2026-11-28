import pytest


@pytest.fixture
def admin_client(seeded_app):
    c = seeded_app["client"]
    c.headers.update({"Authorization": f"Bearer {seeded_app['admin_token']}"})
    return c


@pytest.mark.parametrize(
    "path,body",
    [
        ("/api/users", {"email": "a" * 400 + "@example.com", "name": "x"}),
        ("/api/users", {"email": "ok@example.com", "name": ""}),
        ("/api/users", {"email": "ok@example.com", "name": "n" * 121}),
        ("/api/admin/groups", {"name": ""}),
        ("/api/admin/groups", {"name": "g" * 121}),
    ],
)
def test_create_refuses_out_of_bounds_input(admin_client, path, body):
    assert admin_client.post(path, json=body).status_code == 422


def test_create_accepts_input_at_the_bounds(admin_client):
    assert admin_client.post("/api/users", json={"email": "ok@example.com", "name": "n" * 120}).status_code == 201
    assert admin_client.post("/api/admin/groups", json={"name": "g" * 120}).status_code == 201


def test_group_name_differing_only_by_case_is_refused(admin_client):
    from src.repositories import user_groups_repo

    for name in ("ADMIN", "everyone"):
        assert admin_client.post("/api/admin/groups", json={"name": name}).status_code == 409
    finance = admin_client.post("/api/admin/groups", json={"name": "Finance"}).json()
    sales = admin_client.post("/api/admin/groups", json={"name": "Sales"}).json()
    assert admin_client.post("/api/admin/groups", json={"name": "FINANCE"}).status_code == 409
    assert admin_client.patch(f"/api/admin/groups/{sales['id']}", json={"name": "finance"}).status_code == 409
    assert admin_client.patch(f"/api/admin/groups/{sales['id']}", json={"name": "s" * 121}).status_code == 422
    assert admin_client.patch(f"/api/admin/groups/{finance['id']}", json={"name": "FINANCE"}).status_code == 200

    legacy = user_groups_repo().create(name="everyone", description=None, created_by="before-the-check")
    kept = admin_client.patch(f"/api/admin/groups/{legacy['id']}", json={"name": "everyone", "description": "kept"})
    assert kept.status_code == 200
    assert kept.json()["description"] == "kept"
