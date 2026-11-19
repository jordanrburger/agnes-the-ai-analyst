"""An account outside the sign-in domains needs an admin's confirmation in the web UI.

Google, Microsoft and the magic-link provider enforce `auth.allowed_domain`,
but `keboola`, `password` and `sso` do not, so an out-of-domain account is
legitimate on an instance offering one of those and creating it stays possible.
It is a deliberate act of a person, though: `POST /api/users` answers 409 until
the admin confirms, and a token (a PAT, an MCP connector token, a chat-session
credential) cannot confirm at all, so an agent holding an admin's token cannot
bring an outsider in on its own.
"""

import pytest


@pytest.fixture
def client(seeded_app):
    c = seeded_app["client"]
    c.headers.update({"Authorization": f"Bearer {seeded_app['admin_token']}"})
    return c


def _allow(monkeypatch, domains):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_allowed_domains", lambda: domains)


def _exists(client, email):
    return any(u["email"] == email for u in client.get("/api/users", params={"search": email}).json())


class TestOutsideDomainConfirmation:
    def test_an_out_of_domain_address_is_refused_until_confirmed(self, client, monkeypatch):
        _allow(monkeypatch, ["acme.com"])
        r = client.post("/api/users", json={"email": "x@elsewhere.com", "name": "X"})
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "outside_domain_needs_confirmation"
        assert r.json()["detail"]["allowed_domains"] == ["acme.com"]
        assert not _exists(client, "x@elsewhere.com")

    def test_a_confirmed_out_of_domain_address_is_created_with_a_warning(self, client, monkeypatch):
        _allow(monkeypatch, ["acme.com"])
        r = client.post(
            "/api/users",
            json={"email": "y@elsewhere.com", "name": "Y", "confirm_outside_domain": True},
        )
        assert r.status_code == 201
        assert r.json()["domain_warning"]

    def test_a_token_cannot_confirm_an_out_of_domain_address(self, client, monkeypatch):
        _allow(monkeypatch, ["acme.com"])
        pat = client.post("/auth/tokens", json={"name": "cli", "expires_in_days": 1}).json()["token"]
        r = client.post(
            "/api/users",
            json={"email": "z@elsewhere.com", "name": "Z", "send_invite": True, "confirm_outside_domain": True},
            headers={"Authorization": f"Bearer {pat}"},
        )
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "interactive_session_required"
        assert not _exists(client, "z@elsewhere.com")

    def test_a_token_cannot_activate_an_out_of_domain_account(self, client, monkeypatch):
        _allow(monkeypatch, ["acme.com"])
        created = client.post(
            "/api/users",
            json={"email": "w@elsewhere.com", "name": "W", "confirm_outside_domain": True},
        ).json()
        assert client.post(f"/api/users/{created['id']}/deactivate").status_code == 200
        pat = client.post("/auth/tokens", json={"name": "cli", "expires_in_days": 1}).json()["token"]
        refused = client.post(f"/api/users/{created['id']}/activate", headers={"Authorization": f"Bearer {pat}"})
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "interactive_session_required"
        assert client.get(f"/api/users/{created['id']}").json()["active"] is False
        assert client.post(f"/api/users/{created['id']}/activate").status_code == 200

    def test_an_in_domain_address_needs_no_confirmation(self, client, monkeypatch):
        _allow(monkeypatch, ["acme.com"])
        r = client.post("/api/users", json={"email": "Mixed@ACME.com", "name": "M"})
        assert r.status_code == 201
        assert r.json().get("domain_warning") is None

    def test_no_allowlist_means_no_confirmation(self, client, monkeypatch):
        _allow(monkeypatch, [])
        r = client.post("/api/users", json={"email": "any@wherever.io", "name": "A"})
        assert r.status_code == 201
        assert r.json().get("domain_warning") is None
