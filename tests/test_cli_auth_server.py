"""Server-side tests for the browser-loopback CLI login (/cli/auth/*)."""

from urllib.parse import parse_qs, urlparse

import pytest

from tests._pkce import loopback_query, new_pkce, start_body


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
        _, challenge = new_pkce()
        r = client.post(
            "/cli/auth/start",
            json=start_body(challenge, port=port, state=state),
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 400

    def test_confirm_error_stays_json_for_html_clients(self, seeded_app):
        client = seeded_app["client"]
        r = client.post(
            "/cli/auth/start",
            json=start_body(new_pkce()[1], port=80),
            headers={**_auth(seeded_app["admin_token"]), "Accept": "text/html"},
        )
        assert r.status_code == 400
        assert r.json() == {"detail": "invalid loopback port"}


def _confirm_and_get_code(client, token, challenge, *, port=54321, state="s" * 24) -> str:
    """Drive POST /cli/auth/start and pull the code out of the loopback URL."""
    r = client.post(
        "/cli/auth/start",
        json=start_body(challenge, port=port, state=state),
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


class TestCliAuthStartRequiresPkce:
    @pytest.mark.parametrize(
        "extra",
        [
            {},
            {"code_challenge_method": "S256"},
            {"code_challenge": "A" * 43},
            {"code_challenge": "A" * 43, "code_challenge_method": "plain"},
            {"code_challenge": "A" * 42, "code_challenge_method": "S256"},
            {"code_challenge": "A" * 44, "code_challenge_method": "S256"},
            {"code_challenge": "A" * 42 + "+", "code_challenge_method": "S256"},
        ],
    )
    def test_start_without_a_valid_challenge_mints_nothing(self, seeded_app, extra):
        client = seeded_app["client"]
        r = client.post(
            "/cli/auth/start",
            json={"port": 54321, "state": "s" * 24, **extra},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 400
        assert "redirect_url" not in r.json()

    def test_redirect_carries_the_canonical_public_issuer(self, seeded_app, monkeypatch):
        monkeypatch.setenv("PUBLIC_URL", "HTTPS://Agnes.Example.com:443/")
        client = seeded_app["client"]
        _, challenge = new_pkce()
        r = client.post(
            "/cli/auth/start",
            json=start_body(challenge),
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200, r.text
        assert loopback_query(r.json()["redirect_url"])["iss"] == "https://agnes.example.com"


class TestCliAuthExchange:
    def test_full_happy_path_mints_pat(self, seeded_app):
        from app.auth.jwt import verify_token

        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)

        r = client.post("/cli/auth/exchange", json={"code": code, "name": "laptop", "code_verifier": verifier})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["email"] == "admin@test.com"
        payload = verify_token(body["token"])
        assert payload is not None
        assert payload["typ"] == "pat"
        assert payload["email"] == "admin@test.com"
        assert payload.get("scope") == "cli-login"

    def test_odd_hostname_name_is_stored_as_bounded_plain_text(self, seeded_app):
        from src.repositories import access_token_repo

        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)
        odd = "Agnes CLI (lap\u202etop\n" + "z" * 100 + ")"

        r = client.post("/cli/auth/exchange", json={"code": code, "name": odd, "code_verifier": verifier})

        assert r.status_code == 200, r.text
        assert access_token_repo().get_by_id(r.json()["token_id"])["name"] == "Agnes CLI (laptop " + "z" * 62

        verifier, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)
        blank = client.post(
            "/cli/auth/exchange", json={"code": code, "name": "\u200d\t\u202e", "code_verifier": verifier}
        )
        assert access_token_repo().get_by_id(blank.json()["token_id"])["name"] == "Agnes CLI"

    def test_code_is_single_use(self, seeded_app):
        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)

        first = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert first.status_code == 200
        second = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert second.status_code == 400

    def test_pkce_code_without_verifier_is_rejected_and_still_redeemable(self, seeded_app):
        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)

        assert client.post("/cli/auth/exchange", json={"code": code}).status_code == 400
        ok = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert ok.status_code == 200

    def test_wrong_verifier_fails_without_burning_the_code(self, seeded_app):
        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        wrong, _ = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)

        bad = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": wrong})
        assert bad.status_code == 400
        good = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert good.status_code == 200
        again = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert again.status_code == 400

    @pytest.mark.parametrize("verifier", ["", "short", "v" * 129, "bad verifier with spaces" + "x" * 30])
    def test_malformed_verifier_is_rejected(self, seeded_app, verifier):
        client = seeded_app["client"]
        _, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)
        r = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert r.status_code == 400

    def test_namespaced_or_odd_length_codes_cannot_address_a_pkce_entry(self, seeded_app):
        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)

        for forged in (
            f"pkce-s256:{challenge}:{code}",
            f"pkce-s256:{code}",
            code + "A",
            code[:-1],
            "",
        ):
            r = client.post("/cli/auth/exchange", json={"code": forged})
            assert r.status_code == 400, forged
            r = client.post("/cli/auth/exchange", json={"code": forged, "code_verifier": verifier})
            assert r.status_code == 400, forged

        ok = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier})
        assert ok.status_code == 200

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


def _native_body(challenge: str, **overrides) -> dict:
    body = {"redirect": "ios", "state": "s" * 24, "code_challenge": challenge, "code_challenge_method": "S256"}
    body.update(overrides)
    return body


class TestCliAuthNativeRedirect:
    def test_authorize_then_exchange_with_verifier(self, seeded_app, monkeypatch):
        from app.auth.jwt import verify_token

        monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        r = client.post(
            "/cli/auth/start",
            json=_native_body(challenge, state="a b&c=" + "s" * 20),
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200, r.text
        redirect_url = r.json()["redirect_url"]
        assert redirect_url.startswith("com.keboola.agnes.ios:/auth/callback?")
        query = loopback_query(redirect_url)
        assert query["state"] == "a b&c=" + "s" * 20
        assert query["iss"] == "https://agnes.example.com"

        ex = client.post(
            "/cli/auth/exchange",
            json={"code": query["code"], "name": "Agnes iPhone", "code_verifier": verifier},
        )
        assert ex.status_code == 200, ex.text
        body = ex.json()
        payload = verify_token(body["token"])
        assert payload is not None
        assert body["token_id"] == payload["jti"]

        tokens = client.get("/auth/tokens", headers=_auth(body["token"]))
        assert tokens.status_code == 200
        assert any(t["name"] == "Agnes iPhone" for t in tokens.json())

    def test_wrong_verifier_is_refused(self, seeded_app):
        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        wrong, _ = new_pkce()
        r = client.post("/cli/auth/start", json=_native_body(challenge), headers=_auth(seeded_app["admin_token"]))
        code = loopback_query(r.json()["redirect_url"])["code"]

        assert client.post("/cli/auth/exchange", json={"code": code, "code_verifier": wrong}).status_code == 400
        assert client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier}).status_code == 200

    @pytest.mark.parametrize(
        "overrides",
        [
            {"port": 54321},
            {"redirect": None},
            {"redirect": "android"},
            {"redirect": "IOS"},
            {"redirect": ""},
            {"redirect": "ios", "port": 80},
        ],
    )
    def test_exactly_one_destination_is_required(self, seeded_app, overrides):
        client = seeded_app["client"]
        _, challenge = new_pkce()
        r = client.post(
            "/cli/auth/start",
            json=_native_body(challenge, **overrides),
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 400
        assert "redirect_url" not in r.json()

    def test_loopback_exchange_response_also_carries_token_id(self, seeded_app):
        client = seeded_app["client"]
        verifier, challenge = new_pkce()
        code = _confirm_and_get_code(client, seeded_app["admin_token"], challenge)
        body = client.post("/cli/auth/exchange", json={"code": code, "code_verifier": verifier}).json()
        assert body["token_id"]
