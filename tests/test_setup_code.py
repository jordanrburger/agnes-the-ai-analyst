"""Tests for POST /api/me/setup-code — the "universal setup prompt" flow.

A session-authenticated user mints a one-time code here; the agent-side
CLI later trades it for a real PAT through the EXISTING
``POST /cli/auth/exchange`` (see ``tests/test_cli_auth_server.py`` for the
sibling browser-loopback flow that shares the same single-use store).
"""

from __future__ import annotations

from datetime import timedelta

from tests._pkce import loopback_query, new_pkce, start_body


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestSetupCodeMint:
    def test_unauthenticated_mint_rejected(self, seeded_app):
        client = seeded_app["client"]
        r = client.post("/api/me/setup-code")
        assert r.status_code == 401

    def test_pat_cannot_mint(self, seeded_app):
        """require_session_token posture: a PAT must not mint a fresh
        setup code, mirroring POST /auth/tokens."""
        client = seeded_app["client"]
        # Mint a PAT the ordinary way (browser-loopback exchange), then try
        # to use IT to mint a setup code.
        verifier, challenge = new_pkce()
        r = client.post(
            "/cli/auth/start",
            json=start_body(challenge),
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        code = loopback_query(r.json()["redirect_url"])["code"]
        exch = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert exch.status_code == 200
        pat = exch.json()["token"]

        r2 = client.post("/api/me/setup-code", headers=_auth(pat))
        assert r2.status_code == 403

    def test_mint_returns_expected_shape(self, seeded_app):
        client = seeded_app["client"]
        r = client.post("/api/me/setup-code", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body.keys()) == {"code", "expires_at", "server_url"}
        assert len(body["code"]) >= 24
        assert body["server_url"].startswith("http")
        # ISO 8601 UTC — must parse cleanly.
        from datetime import datetime

        datetime.fromisoformat(body["expires_at"])


class TestSetupCodeExchange:
    def test_mint_then_exchange_roundtrip_mints_pat(self, seeded_app):
        from app.auth.jwt import verify_token

        client = seeded_app["client"]
        mint = client.post("/api/me/setup-code", headers=_auth(seeded_app["admin_token"]))
        assert mint.status_code == 200
        code = mint.json()["code"]

        exch = client.post("/cli/auth/exchange", json={"code": code, "name": "agnes onboard"})
        assert exch.status_code == 200, exch.text
        payload = verify_token(exch.json()["token"])
        assert payload is not None
        assert payload["typ"] == "pat"
        assert payload["email"] == "admin@test.com"

    def test_code_is_single_use(self, seeded_app):
        client = seeded_app["client"]
        mint = client.post("/api/me/setup-code", headers=_auth(seeded_app["admin_token"]))
        code = mint.json()["code"]

        first = client.post("/cli/auth/exchange", json={"code": code})
        assert first.status_code == 200
        second = client.post("/cli/auth/exchange", json={"code": code})
        assert second.status_code == 400

    def test_setup_code_redeemed_with_a_verifier_fails_and_stays_redeemable(self, seeded_app):
        client = seeded_app["client"]
        verifier, _ = new_pkce()
        mint = client.post("/api/me/setup-code", headers=_auth(seeded_app["admin_token"]))
        code = mint.json()["code"]

        downgraded = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert downgraded.status_code == 400
        plain = client.post("/cli/auth/exchange", json={"code": code})
        assert plain.status_code == 200, plain.text

    def test_expiry_is_honoured(self, seeded_app, monkeypatch):
        """A code minted with an already-elapsed TTL must not exchange."""
        import app.api.me as me_module

        monkeypatch.setattr(me_module, "_SETUP_CODE_TTL", timedelta(seconds=-1))
        client = seeded_app["client"]
        mint = client.post("/api/me/setup-code", headers=_auth(seeded_app["admin_token"]))
        assert mint.status_code == 200
        code = mint.json()["code"]

        exch = client.post("/cli/auth/exchange", json={"code": code})
        assert exch.status_code == 400
