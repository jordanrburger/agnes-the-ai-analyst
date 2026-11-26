"""Spec §8.2: the one-time session handoff, end to end.

The property under test is security-checklist item 3, and it has four parts:
the code is single-use, it is bound to the nonce cookie the reader host set,
it is bound to THIS host, and the resulting viewer cookie proves identity only
— access is re-checked per request, so a revoked grant bites on the next
click rather than in twelve hours.

Plus the negative that motivates the whole mechanism: a valid MAIN-ORIGIN
session cookie on the reader host authorises nothing
(:func:`test_main_session_cookie_alone_never_authorises_reader`).
"""

from __future__ import annotations

import html
import json
import re

import pytest
from fastapi.testclient import TestClient

from app.artifacts.reader_auth import HANDOFF_NONCE_COOKIE, VIEWER_COOKIE
from src.artifacts.secrets import handoff_key, nonce_hash
from tests.artifacts import reader_fixtures as _fx

# The reader host is served over https in these tests, where every reader-host
# cookie travels under its `__Host-` name (see reader_auth.cookie_name).
HANDOFF_NONCE_COOKIE = "__Host-" + HANDOFF_NONCE_COOKIE
VIEWER_COOKIE = "__Host-" + VIEWER_COOKIE

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
MAIN_URL = _fx.MAIN_URL
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state

SHARE = "sharE1"
#: The seeded non-admin user the fake artifact is owned by, so
#: `effective_level` short-circuits to "owner" without any grant plumbing.
OWNER = "analyst1"


@pytest.fixture
def instance_artifact(artifact):
    artifact["visibility"] = "instance"
    artifact["instance_audience"] = "shared"
    artifact["owner_user_id"] = OWNER
    return artifact


@pytest.fixture
def coordination_reset():
    """A fresh in-memory coordination backend per test — the handoff's KV."""
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def hosts(shared_app, seeded_app, artifacts_on, reader_state, instance_artifact, coordination_reset):
    """A reader-host client, a main-origin client, and a signed-in one.

    ``seeded_app`` is requested for its side effects only: it seeds the four
    role users into this test's ``DATA_DIR`` so the main origin can resolve
    the session cookie to a real row.
    """
    token = seeded_app["analyst_token"]
    return {
        "reader": TestClient(shared_app, base_url=BASE_URL),
        "main": TestClient(shared_app, base_url=MAIN_URL),
        "signed_in": TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": token}),
        "token": token,
    }


def _browser() -> dict:
    """The headers a browser NAVIGATION sends; a machine sends none of them,
    which is how the reader decides between a redirect and a 401."""
    return {"Accept": "text/html,application/xhtml+xml"}


def _sign_in_url(response) -> str:
    """The handoff URL the sign-in gate continues into (``gate.js``'s
    ``data-sign-in``, the same URL the page's Sign-in button links)."""
    match = re.search(r'data-sign-in="([^"]*)"', response.text)
    assert match, "the sign-in gate carries no handoff URL"
    return html.unescape(match.group(1))


def test_instance_artifact_redirects_to_handoff_and_back(hosts):
    reader, main, signed_in = hosts["reader"], hosts["main"], hosts["signed_in"]

    # A browser gets the 401 sign-in gate, whose script continues into the
    # handoff at once (it may first redeem a #invite= fragment the server
    # never sees — tests/test_artifacts_ai_discovery.py).
    first = reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert first.status_code == 401
    location = _sign_in_url(first)
    assert "/artifacts/handoff?share=" in location
    nonce = reader.cookies[HANDOFF_NONCE_COOKIE]
    # The URL carries the HASH, never the nonce itself.
    assert nonce not in location
    assert nonce_hash(nonce) in location

    second = signed_in.get(location, follow_redirects=False)
    assert second.status_code == 302
    assert second.headers["location"].startswith(f"https://{HOST}/_handoff?c=")

    third = reader.get(_path_of(second.headers["location"]), follow_redirects=False)
    assert third.status_code == 302
    assert third.headers["location"] == f"/p/{SHARE}"
    assert VIEWER_COOKIE in third.cookies
    # The nonce is spent along with the code.
    assert reader.cookies.get(HANDOFF_NONCE_COOKIE) in (None, "")

    assert reader.get(f"/p/{SHARE}").status_code == 200
    # ...and the main origin is not involved again: `main` never signed in.
    assert main.get(f"/artifacts/handoff?share={SHARE}&n=x", follow_redirects=False).status_code == 302


def _path_of(location: str) -> str:
    return location.split(HOST, 1)[1]


def test_handoff_code_is_single_use(hosts):
    reader, signed_in = hosts["reader"], hosts["signed_in"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    minted = signed_in.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        follow_redirects=False,
    )
    path = _path_of(minted.headers["location"])

    assert reader.get(path, follow_redirects=False).status_code == 302
    # Replay: `kv_delete` is get-and-delete, so the second redemption finds
    # nothing at all.
    replay = reader.get(path, follow_redirects=False)
    assert replay.status_code == 400
    assert replay.json()["error"] == "handoff_invalid"


def test_handoff_is_bound_to_the_nonce_cookie(hosts):
    """A code lifted from a log or a Referer is useless without the browser
    that started the flow."""
    reader, signed_in = hosts["reader"], hosts["signed_in"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    minted = signed_in.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        follow_redirects=False,
    )
    path = _path_of(minted.headers["location"])

    thief = TestClient(reader.app, base_url=BASE_URL)
    assert thief.get(path, follow_redirects=False).status_code == 400
    assert VIEWER_COOKIE not in thief.cookies

    reader.cookies.set(HANDOFF_NONCE_COOKIE, "a-different-nonce")
    assert reader.get(path, follow_redirects=False).status_code == 400


def test_handoff_is_bound_to_this_host(hosts, coordination_reset):
    """A code minted for another instance's reader host cannot be spent here."""
    from app.coordination.factory import coordination

    reader = hosts["reader"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    nonce = reader.cookies[HANDOFF_NONCE_COOKIE]
    coordination().kv_set(
        handoff_key("forged"),
        json.dumps(
            {
                "user_id": OWNER,
                "share_id": SHARE,
                "nonce_hash": nonce_hash(nonce),
                "host": "hub.other-instance.example.com",
            }
        ),
        ttl_s=60,
    )
    assert reader.get("/_handoff?c=forged", follow_redirects=False).status_code == 400


def test_expired_or_unknown_code_is_refused(hosts):
    reader = hosts["reader"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    # Nothing was ever stored under this code: indistinguishable from a code
    # whose 60-second TTL has passed, which is the point.
    assert reader.get("/_handoff?c=never-minted", follow_redirects=False).status_code == 400
    assert reader.get("/_handoff", follow_redirects=False).status_code == 400


def test_main_session_cookie_alone_never_authorises_reader(hosts):
    """The negative the whole handoff exists for.

    A main-origin session cookie can legitimately be present on this host
    (data-apps widen the cookie to a shared parent domain), and it must buy
    nothing: the reader gets the handoff redirect exactly as an anonymous
    visitor would.
    """
    reader = hosts["reader"]
    reader.cookies.set("access_token", hosts["token"])
    gate = reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert gate.status_code == 401
    assert "/artifacts/handoff?share=" in _sign_in_url(gate)
    # And the machine-shaped request is a 401, not a silent 200.
    assert reader.get(f"/p/{SHARE}").status_code == 401


def test_a_machine_gets_401_not_a_redirect(hosts):
    reader = hosts["reader"]
    for suffix in (
        "",
        "/pages/research",
        "/pages/research/v/1",
        "/pages/research/raw",
        "/pages/research/v/1/raw",
        "/pages/research/export/markdown",
    ):
        response = reader.get(f"/p/{SHARE}{suffix}", headers={"Accept": "application/json"})
        assert response.status_code == 401
        assert response.json()["error"] == "authentication_required"
        assert "Bearer" in response.json()["hint"]
        bare = reader.get(f"/p/{SHARE}{suffix}")
        assert bare.status_code == 401
        assert bare.headers["content-type"].startswith("text/markdown")


def test_revoked_access_mid_session_stops_the_next_request(hosts):
    """The viewer cookie proves identity, never authority (spec §8.2 step 4)."""
    reader, signed_in = hosts["reader"], hosts["signed_in"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    minted = signed_in.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        follow_redirects=False,
    )
    reader.get(_path_of(minted.headers["location"]), follow_redirects=False)
    assert reader.get(f"/p/{SHARE}").status_code == 200

    # Ownership moves away. Nothing about the browser's cookie changes: the
    # next request re-derives the level and finds none.
    _revoke()
    after = reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert after.status_code == 302
    assert after.headers["location"].endswith(f"/artifacts-access?share={SHARE}")
    assert reader.get(f"/p/{SHARE}/raw", follow_redirects=False).status_code == 404


def _revoke() -> None:
    """Hand the fake artifact to somebody else, in place."""
    from src.repositories import artifacts_repo

    artifacts_repo().artifact["owner_user_id"] = "somebody-else"


def test_main_handoff_sends_a_person_without_access_to_the_request_page(hosts):
    _revoke()
    signed_in = hosts["signed_in"]
    response = signed_in.get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"/artifacts-access?share={SHARE}"


def test_main_handoff_refuses_an_unknown_share(hosts):
    signed_in = hosts["signed_in"]
    response = signed_in.get("/artifacts/handoff?share=nope&n=abc", follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "artifact_not_found"


def test_main_handoff_sends_an_anonymous_caller_to_login(hosts):
    main = hosts["main"]
    response = main.get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login?next=")
    assert "artifacts%2Fhandoff" in response.headers["location"]


def test_main_handoff_is_404_when_artifacts_are_off(shared_app, seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"enabled": False, "host": "", "external_access": "allow"},
    )
    client = TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["analyst_token"]})
    assert client.get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False).status_code == 404


def test_handoff_is_unavailable_without_a_public_url(hosts, monkeypatch):
    """Fail loud rather than guess the main origin (see ``HandoffUnavailable``)."""
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setattr("app.instance_config.get_public_url", lambda: "")
    response = hosts["reader"].get(f"/p/{SHARE}", headers=_browser())
    assert response.status_code == 503
    assert response.json()["error"] == "artifacts_handoff_unconfigured"


def test_handoff_uses_server_url_when_public_url_is_unset(hosts, monkeypatch):
    """A fleet instance gets SERVER_URL from its boot script and neither
    PUBLIC_URL nor server.public_url; the reader host must still hand off."""
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.setenv("SERVER_URL", MAIN_URL)
    response = hosts["reader"].get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert response.status_code == 401
    assert _sign_in_url(response).startswith(f"{MAIN_URL}/artifacts/handoff?share=")


def test_handoff_is_unavailable_for_a_schemeless_server_url(hosts, monkeypatch):
    """Never a relative sign-in link: a bare ``host:port`` fails loud like unset."""
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.setenv("SERVER_URL", MAIN_URL.removeprefix("https://"))
    response = hosts["reader"].get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert response.status_code == 503
    assert response.json()["error"] == "artifacts_handoff_unconfigured"


# -- a code is bound to the credential, issue time and view-as it was minted under


def _session_issued_seconds_ago(token: str, seconds: int) -> str:
    from datetime import datetime, timedelta

    import app.auth.jwt as jwt_module

    claims = jwt_module.verify_token(token)

    class _Earlier(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) - timedelta(seconds=seconds)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(jwt_module, "datetime", _Earlier)
        return jwt_module.create_access_token(claims["sub"], claims["email"])


def _sign_in_with_an_older_session(hosts) -> None:
    hosts["signed_in"].cookies.set("access_token", _session_issued_seconds_ago(hosts["token"], 2))


def _mint_code_path(hosts) -> str:
    """Start a handoff and stop before redeeming: the reader-host path."""
    reader, signed_in = hosts["reader"], hosts["signed_in"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    minted = signed_in.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        follow_redirects=False,
    )
    assert minted.status_code == 302, minted.text
    return _path_of(minted.headers["location"])


def _revoke_sessions_now(monkeypatch, floor=None) -> None:
    """``session_revoked_before`` = now (or ``floor``) for the analyst
    (logout, password change, admin revoke). The column is PG-only; the rule
    is exercised through the repo seam, like
    ``test_artifacts_credential_boundaries``."""
    from datetime import UTC, datetime

    from src.repositories import users_repo

    real = users_repo()
    floor = floor or datetime.now(UTC)

    class _Revoked:
        def __getattr__(self, name):
            return getattr(real, name)

        def get_by_id(self, user_id):
            row = real.get_by_id(user_id)
            if row is not None and user_id == OWNER:
                row = {**row, "session_revoked_before": floor}
            return row

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Revoked())


def test_a_code_minted_before_a_session_revocation_is_worthless(hosts, monkeypatch):
    """The redemption must not mint a FRESH session that passes the floor."""
    _sign_in_with_an_older_session(hosts)
    path = _mint_code_path(hosts)
    _revoke_sessions_now(monkeypatch)
    reader = hosts["reader"]
    response = reader.get(path, follow_redirects=False)
    assert response.status_code == 400
    assert response.json()["error"] == "handoff_invalid"
    assert not reader.cookies.get(VIEWER_COOKIE)


def test_a_code_minted_before_a_view_as_change_is_worthless(hosts):
    from app.artifacts.reader_auth import note_view_as_change

    path = _mint_code_path(hosts)
    note_view_as_change(OWNER)
    assert hosts["reader"].get(path, follow_redirects=False).status_code == 400


def test_a_code_for_an_account_deactivated_since_is_worthless(hosts):
    from src.repositories import users_repo

    path = _mint_code_path(hosts)
    users_repo().update(OWNER, active=False)
    assert hosts["reader"].get(path, follow_redirects=False).status_code == 400


def test_the_reader_session_keeps_the_main_sessions_age(hosts, monkeypatch):
    """Revoking the main session AFTER the handoff ends the reader session it
    produced, even in the same second: the cookie carries the main session's
    issue time, not the moment the code was exchanged."""
    from datetime import UTC, datetime

    from app.auth.jwt import verify_token

    _sign_in_with_an_older_session(hosts)
    reader = hosts["reader"]
    assert reader.get(_mint_code_path(hosts), follow_redirects=False).status_code == 302
    assert reader.get(f"/p/{SHARE}").status_code == 200
    # Revoked in the very second the reader session carries as its own issue
    # time — a later revocation can never land earlier than that.
    issued_ms = verify_token(reader.cookies[VIEWER_COOKIE])["iat_ms"]
    _revoke_sessions_now(monkeypatch, datetime.fromtimestamp(issued_ms / 1000, tz=UTC))
    assert reader.get(f"/p/{SHARE}").status_code == 401


def test_the_reader_session_never_outlives_the_main_session(hosts):
    from app.auth.jwt import verify_token

    reader = hosts["reader"]
    reader.get(_mint_code_path(hosts), follow_redirects=False)
    cookie = verify_token(reader.cookies[VIEWER_COOKIE])
    main = verify_token(hosts["token"])
    assert cookie["exp"] <= main["exp"]
    assert cookie["org"] == {"k": "session", "iat": main["iat"], "exp": main["exp"], "person": True}


# -- __Host- cookies: a sibling subdomain cannot plant a reader-host cookie ------


def _cookie_headers(response) -> list[str]:
    return response.headers.get_list("set-cookie")


def test_reader_cookies_are_host_prefixed_over_https(hosts):
    reader, signed_in = hosts["reader"], hosts["signed_in"]
    first = reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    location = _sign_in_url(first)
    for header in _cookie_headers(first):
        assert header.startswith("__Host-pub_"), header
        assert "Secure" in header and "Path=/;" in header and "Domain" not in header
    code_url = signed_in.get(location, follow_redirects=False).headers["location"]
    third = reader.get(_path_of(code_url), follow_redirects=False)
    session = [h for h in _cookie_headers(third) if h.startswith("__Host-pub_session=")]
    assert session and "Secure" in session[0] and "Path=/;" in session[0] and "Domain" not in session[0]
    # The spent nonce is expired with the attributes a __Host- delete needs.
    spent = [h for h in _cookie_headers(third) if h.startswith("__Host-pub_hs=")]
    assert spent and "Secure" in spent[0] and "Path=/;" in spent[0]


def test_unprefixed_planted_cookies_are_ignored_over_https(hosts):
    from src.artifacts.secrets import mint_viewer_cookie

    reader = hosts["reader"]
    # A sibling-subdomain app plants the bare names with Domain=<parent>.
    reader.cookies.set("pub_session", mint_viewer_cookie(OWNER, HOST), domain=HOST)
    reader.cookies.set("pub_hs", "attacker-known-nonce", domain=HOST)
    response = reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    assert response.status_code == 401  # not signed in: the planted session counts for nothing
    # ...and a fresh nonce was minted rather than the planted one adopted.
    assert reader.cookies.get("__Host-pub_hs") not in (None, "", "attacker-known-nonce")


def test_bare_cookie_names_still_work_over_plain_http(
    shared_app, seeded_app, artifacts_on, reader_state, instance_artifact
):
    from src.artifacts.secrets import mint_viewer_cookie

    client = TestClient(shared_app, base_url=BASE_URL.replace("https://", "http://"))
    client.cookies.set("pub_session", mint_viewer_cookie(OWNER, HOST), domain=HOST)
    assert client.get(f"/p/{SHARE}").status_code == 200
    first = TestClient(shared_app, base_url=BASE_URL.replace("https://", "http://")).get(
        f"/p/{SHARE}", headers=_browser(), follow_redirects=False
    )
    assert any(h.startswith("pub_hs=") for h in _cookie_headers(first))


def _ensure_chat_session(session_id: str, email: str) -> None:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    chat_session_repo().create_session(user_email=email, surface=Surface.WEB, session_id=session_id)


@pytest.mark.parametrize("scope", ["chat", "mcp-oauth"])
def test_a_chat_session_credential_gets_no_reader_session(hosts, scope):
    from app.auth.jwt import create_access_token

    reader = hosts["reader"]
    reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False)
    from tests.helpers.auth import mint_mcp_oauth_token

    _ensure_chat_session("chat_x", "analyst@test.com")

    if scope == "mcp-oauth":
        sandbox_token = mint_mcp_oauth_token("analyst1", "analyst@test.com", chat_session_id="chat_x")
    else:
        sandbox_token = create_access_token(
            "analyst1", "analyst@test.com", extra_claims={"scope": scope, "chat_session_id": "chat_x"}
        )
    sandbox = TestClient(hosts["main"].app, base_url=MAIN_URL)
    response = sandbox.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        headers={"Authorization": f"Bearer {sandbox_token}"},
        follow_redirects=False,
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"]["error"] == "handoff_needs_session"
