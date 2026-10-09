"""Server-side tests for the browser-loopback CLI login (/cli/auth/*)."""

from urllib.parse import parse_qs, urlparse

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestCliAuthStart:
    def test_unauthenticated_redirects_to_login(self, seeded_app):
        client = seeded_app["client"]
        r = client.get(
            "/cli/auth/start",
            params={"port": 54321, "state": "x" * 24},
            headers={"Accept": "text/html"},
            follow_redirects=False,
        )
        assert r.status_code == 302
        loc = r.headers["location"]
        assert loc.startswith("/login?next=")
        # The loopback params survive the round-trip through sign-in.
        assert "cli%2Fauth%2Fstart" in loc or "cli/auth/start" in loc

    def test_authenticated_serves_the_private_spa_shell(self, seeded_app):
        client = seeded_app["client"]
        r = client.get(
            "/cli/auth/start",
            params={"port": 54321, "state": "s" * 24},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        assert 'id="agnes-bootstrap"' in r.text
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["cache-control"] == "no-store"

    @pytest.mark.parametrize(
        "port,state",
        [
            (80, "s" * 24),
            (54321, "short"),
            (999999, "s" * 24),
            (54321, "s" * 257),
        ],
    )
    def test_confirm_rejects_bad_params(self, seeded_app, port, state):
        client = seeded_app["client"]
        r = client.post(
            "/cli/auth/start",
            json={"port": port, "state": state},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 400

    def test_confirm_error_stays_json_for_html_clients(self, seeded_app):
        client = seeded_app["client"]
        r = client.post(
            "/cli/auth/start",
            json={"port": 80, "state": "s" * 24},
            headers={**_auth(seeded_app["admin_token"]), "Accept": "text/html"},
        )
        assert r.status_code == 400
        assert r.json() == {"detail": "invalid loopback port"}


def _confirm_and_get_code(client, token, *, port=54321, state="s" * 24) -> str:
    """Drive POST /cli/auth/start and pull the code out of the loopback URL."""
    r = client.post(
        "/cli/auth/start",
        json={"port": port, "state": state},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    loc = r.json()["redirect_url"]
    parsed = urlparse(loc)
    assert parsed.scheme == "http"
    assert parsed.hostname == "127.0.0.1"
    assert parsed.port == port
    assert parsed.path == "/callback"
    q = parse_qs(parsed.query)
    assert q["state"][0] == state
    return q["code"][0]


class TestCliAuthExchange:
    def test_full_happy_path_mints_pat(self, seeded_app):
        from app.auth.jwt import verify_token

        client = seeded_app["client"]
        code = _confirm_and_get_code(client, seeded_app["admin_token"])

        r = client.post("/cli/auth/exchange", json={"code": code, "name": "laptop"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["email"] == "admin@test.com"
        payload = verify_token(body["token"])
        assert payload is not None
        assert payload["typ"] == "pat"
        assert payload["email"] == "admin@test.com"
        assert payload.get("scope") == "cli-login"

    def test_code_is_single_use(self, seeded_app):
        client = seeded_app["client"]
        code = _confirm_and_get_code(client, seeded_app["admin_token"])

        first = client.post("/cli/auth/exchange", json={"code": code})
        assert first.status_code == 200
        second = client.post("/cli/auth/exchange", json={"code": code})
        assert second.status_code == 400

    def test_unknown_code_rejected(self, seeded_app):
        client = seeded_app["client"]
        r = client.post("/cli/auth/exchange", json={"code": "nope-not-a-real-code"})
        assert r.status_code == 400

    def test_confirm_requires_session(self, seeded_app):
        """POST /cli/auth/start with no auth must not mint a code."""
        client = seeded_app["client"]
        r = client.post(
            "/cli/auth/start",
            json={"port": 54321, "state": "s" * 24},
        )
        assert r.status_code in (401, 403)
