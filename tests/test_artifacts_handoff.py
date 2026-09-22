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

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
MAIN_URL = _fx.MAIN_URL
publication = _fx.publication
publications_on = _fx.publications_on
reader_state = _fx.reader_state

SHARE = "sharE1"
#: The seeded non-admin user the fake publication is owned by, so
#: `effective_level` short-circuits to "owner" without any grant plumbing.
OWNER = "analyst1"


@pytest.fixture
def instance_publication(publication):
    publication["visibility"] = "instance"
    publication["instance_audience"] = "shared"
    publication["owner_user_id"] = OWNER
    return publication


@pytest.fixture
def coordination_reset():
    """A fresh in-memory coordination backend per test — the handoff's KV."""
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def hosts(shared_app, seeded_app, publications_on, reader_state, instance_publication, coordination_reset):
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


def test_instance_publication_redirects_to_handoff_and_back(hosts):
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
    response = reader.get(f"/p/{SHARE}", headers={"Accept": "application/json"})
    assert response.status_code == 401
    assert response.json()["error"] == "authentication_required"
    assert "Bearer" in response.json()["hint"]
    # Without an Accept, the same 401 carries Markdown instructions instead.
    bare = reader.get(f"/p/{SHARE}")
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
    assert reader.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False).status_code == 404


def _revoke() -> None:
    """Hand the fake publication to somebody else, in place."""
    from src.repositories import publications_repo

    publications_repo().publication["owner_user_id"] = "somebody-else"


def test_main_handoff_refuses_a_publication_the_user_cannot_read(hosts):
    """404, not 403 — the existence non-leak of the rest of the API."""
    _revoke()
    signed_in = hosts["signed_in"]
    response = signed_in.get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "publication_not_found"


def test_main_handoff_sends_an_anonymous_caller_to_login(hosts):
    main = hosts["main"]
    response = main.get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith("/login?next=")
    assert "artifacts%2Fhandoff" in response.headers["location"]


def test_main_handoff_is_404_when_publications_are_off(shared_app, seeded_app, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.instance_config.publications_config",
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
    assert response.json()["error"] == "publications_handoff_unconfigured"
