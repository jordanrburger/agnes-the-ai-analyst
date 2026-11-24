import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "client-id-value")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "client-secret-value")
    return TestClient(shared_app)


def test_signed_out_caller_gets_only_page_data(client):
    response = client.get("/api/auth/login-options", params={"error": "oauth_failed"})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "instance_name",
        "operator",
        "logo_svg",
        "providers",
        "error",
        "next",
        "google_url",
        "allowed_domains",
    }
    assert body["error"]
    assert "client-secret-value" not in response.text
    assert "client-id-value" not in response.text
    assert "csrf" not in response.text.lower()


@pytest.mark.parametrize(
    "candidate",
    ["//evil.example", "https://evil.example/x", "/\\evil.example", "javascript:alert(1)", "\\\\evil.example"],
)
def test_next_cannot_leave_the_site(client, candidate):
    body = client.get("/api/auth/login-options", params={"next": candidate}).json()

    assert body["next"] == ""
    assert body["providers"]
    assert all("evil" not in p["url"] and "javascript" not in p["url"] for p in body["providers"])


def test_same_site_next_is_carried_to_every_provider(client):
    body = client.get("/api/auth/login-options", params={"next": "/catalog?q=a&b=1"}).json()

    assert body["next"] == "/catalog?q=a&b=1"
    assert all(p["url"].endswith("?next=%2Fcatalog%3Fq%3Da%26b%3D1") for p in body["providers"])


def test_unnamed_instance_sends_no_name(client, monkeypatch):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "_instance_config", {})
    assert client.get("/api/auth/login-options").json()["instance_name"] == ""


def test_named_instance_sends_its_name(client, monkeypatch):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "_instance_config", {"instance": {"name": "Northwind"}})
    assert client.get("/api/auth/login-options").json()["instance_name"] == "Northwind"
