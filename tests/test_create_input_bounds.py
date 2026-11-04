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
