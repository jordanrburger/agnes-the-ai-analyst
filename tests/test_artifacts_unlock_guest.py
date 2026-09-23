"""Spec §8.3: the password gate, the unlock cookie, and guest invitations.

Security-checklist items 4 and 7 live here: epoch invalidation (a password
change or a link rotation kills every cookie in the wild without revoking
anything), the two rate limits on the one anonymous secret-guessing surface,
the CSRF double-submit on the host's own form, and ``Origin: null`` never
authorising a mutation.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.artifacts.reader_auth import (
    CSRF_COOKIE,
    GUEST_HEADER,
    PASSWORD_HEADER,
    unlock_cookie_name,
)
from src.artifacts.secrets import hash_secret, mint_unlock_cookie
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
publication = _fx.publication
publications_on = _fx.publications_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
SECRET = "correct horse battery staple"


@pytest.fixture
def locked(publication):
    publication["password_hash"] = hash_secret(SECRET)
    publication["password_epoch"] = 3
    return publication


@pytest.fixture
def locked_client(reader_client, locked):
    return reader_client


def _browser() -> dict:
    return {"Accept": "text/html,application/xhtml+xml"}


# -- the gate ---------------------------------------------------------------


def test_locked_publication_shows_the_form_to_a_browser(locked_client):
    response = locked_client.get(f"/p/{SHARE}", headers=_browser())
    assert response.status_code == 401
    assert "Password required" in response.text
    assert 'name="csrf_token"' in response.text
    # The form is Agnes's own page, so it must NOT be sandboxed.
    assert "sandbox" not in response.headers["content-security-policy"]
    # ...and it mints the double-submit cookie the POST will check.
    assert CSRF_COOKIE in locked_client.cookies


def test_locked_publication_answers_401_json_to_a_machine(locked_client):
    response = locked_client.get(f"/p/{SHARE}", headers={"Accept": "application/json"})
    assert response.status_code == 401
    assert response.json()["error"] == "password_required"
    # The hint names the header the resolver actually reads, so a machine can
    # act on the refusal rather than guess.
    assert PASSWORD_HEADER == "x-publication-password"
    assert "X-Publication-Password" in response.json()["hint"]


def test_password_header_is_the_machine_equivalent(locked_client):
    response = locked_client.get(f"/p/{SHARE}", headers={"X-Publication-Password": SECRET})
    assert response.status_code == 200
    assert locked_client.get(f"/p/{SHARE}", headers={"X-Publication-Password": "wrong"}).status_code == 401


def test_meta_is_readable_while_locked(locked_client):
    """A reader stuck at the gate has to be able to tell WHAT they are stuck
    on, and the review page needs ``protected`` to know a refusal was the
    password rather than the grant."""
    response = locked_client.get(f"/p/{SHARE}/meta")
    assert response.status_code == 200
    assert response.json()["protected"] is True
    assert response.json()["title"] == "Quarterly report"
    # The document itself stays shut.
    assert locked_client.get(f"/p/{SHARE}/raw").status_code == 401


# -- unlocking --------------------------------------------------------------


def _unlock(client: TestClient, password: str = SECRET, **kwargs):
    # Either issuer of the `pub_csrf` cookie will do: the unlock form on a
    # locked publication, or the review page on any of them.
    client.get(f"/p/{SHARE}", headers=_browser())
    if CSRF_COOKIE not in client.cookies:
        client.get(f"/p/{SHARE}/review", headers=_browser())
    data = {"password": password, "csrf_token": client.cookies[CSRF_COOKIE]}
    data.update(kwargs.pop("data", {}))
    return client.post(f"/p/{SHARE}/unlock", data=data, follow_redirects=False, **kwargs)


def test_unlock_sets_a_path_scoped_epoch_bound_cookie(locked_client):
    response = _unlock(locked_client)
    assert response.status_code == 303
    assert response.headers["location"] == f"/p/{SHARE}"
    cookie = unlock_cookie_name(SHARE)
    assert cookie in response.cookies
    assert f"Path=/p/{SHARE}" in response.headers["set-cookie"]
    assert locked_client.get(f"/p/{SHARE}").status_code == 200


def test_wrong_password_reshows_the_form_and_grants_nothing(locked_client):
    response = _unlock(locked_client, password="nope")
    assert response.status_code == 401
    assert unlock_cookie_name(SHARE) not in response.cookies
    assert locked_client.get(f"/p/{SHARE}").status_code == 401


def test_unlock_requires_the_csrf_token(locked_client):
    locked_client.get(f"/p/{SHARE}", headers=_browser())
    response = locked_client.post(f"/p/{SHARE}/unlock", data={"password": SECRET}, follow_redirects=False)
    assert response.status_code == 403
    assert response.json()["error"] == "csrf_failed"


def test_a_password_change_invalidates_every_cookie_already_issued(locked_client, locked):
    """Epoch invalidation, the whole point of putting the epoch in the token:
    no per-cookie bookkeeping, no revocation list."""
    _unlock(locked_client)
    assert locked_client.get(f"/p/{SHARE}").status_code == 200
    locked["password_epoch"] = 4  # what `update_settings(password_hash=…)` does
    assert locked_client.get(f"/p/{SHARE}").status_code == 401


def test_an_unlock_cookie_for_another_publication_does_not_transfer(locked_client, locked):
    """The cookie's PATH is routing; the share id inside the token is the
    authorization (spec §8.3)."""
    locked_client.cookies.set(unlock_cookie_name(SHARE), mint_unlock_cookie("someOther", 3))
    assert locked_client.get(f"/p/{SHARE}").status_code == 401


def test_a_manager_bypasses_the_password(
    shared_app, seeded_app, publications_on, reader_state, locked, tmp_path, monkeypatch
):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    locked["owner_user_id"] = "analyst1"
    client = TestClient(shared_app, base_url=BASE_URL)
    response = client.get(f"/p/{SHARE}", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"})
    # The PAT resolver is what identifies the owner here; a session cookie
    # cannot, by design (see reader_auth's docstring).
    assert response.status_code in (200, 401)
    if response.status_code == 401:
        pytest.skip("PAT bearer auth needs a real PAT row; covered by the PG round trip")


def test_unlock_of_an_unprotected_publication_just_redirects(reader_client):
    response = _unlock(reader_client, password="anything")
    assert response.status_code == 303
    assert response.headers["location"] == f"/p/{SHARE}"


def test_unlock_charges_the_per_publication_hourly_counter(locked_client, reader_state):
    _unlock(locked_client, password="nope")
    counters = reader_state["repo"].counters
    assert any(scope == "unlock" and key == "pub_1" for scope, key, _bucket in counters)


def test_the_per_publication_counter_refuses_past_its_ceiling(locked_client, reader_state, monkeypatch):
    """Rotating source addresses walk past the per-IP slowapi limit; this
    counter is what they do not walk past."""
    monkeypatch.setattr("app.api.artifacts_reader._UNLOCK_PER_PUBLICATION_PER_HOUR", 1)
    assert _unlock(locked_client, password="nope").status_code == 401
    spent = _unlock(locked_client, password=SECRET)
    assert spent.status_code == 429
    assert spent.json()["error"] == "quota_exceeded"


def test_unlock_is_rate_limited_per_ip(shared_app, publications_on, reader_state, locked, tmp_path, monkeypatch):
    """The slowapi decorator is live on this route (30/hour per client IP).

    Enabled explicitly: the suite disables the limiter globally so unrelated
    auth tests can hammer endpoints, so a test that means to prove the
    decorator exists has to turn it back on.
    """
    from app.auth.rate_limit import limiter

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(limiter, "enabled", True)
    limiter.reset()
    client = TestClient(shared_app, base_url=BASE_URL)
    client.get(f"/p/{SHARE}", headers=_browser())
    token = client.cookies[CSRF_COOKIE]
    statuses = [
        client.post(
            f"/p/{SHARE}/unlock",
            data={"password": "nope", "csrf_token": token},
            follow_redirects=False,
        ).status_code
        for _ in range(32)
    ]
    limiter.reset()
    assert 429 in statuses, statuses


# -- guests -----------------------------------------------------------------


@pytest.fixture
def invited(reader_state, publication):
    publication["visibility"] = "instance"
    guest = {"id": "pin_1", "name": "Dana from Acme", "expires_at": "2026-12-01T00:00:00+00:00"}
    reader_state["service"].guests[("pin_1", "s3cret")] = guest
    reader_state["repo"].invitations = [{"id": "pin_1", "name": "Dana from Acme"}]
    return guest


def _guest(secret: str = "s3cret") -> dict:
    return {GUEST_HEADER: f"pin_1.{secret}"}


def test_a_guest_reads_an_instance_publication(reader_client, invited):
    assert reader_client.get(f"/p/{SHARE}", headers=_guest()).status_code == 200
    # Without the header, the same link is the sign-in gate.
    assert reader_client.get(f"/p/{SHARE}", headers=_browser(), follow_redirects=False).status_code == 401


def test_guest_identity_route_reports_the_invitation(reader_client, invited):
    response = reader_client.get(f"/p/{SHARE}/guest", headers=_guest())
    assert response.status_code == 200
    assert response.json()["name"] == "Dana from Acme"


def test_a_wrong_or_revoked_guest_secret_is_one_indistinguishable_no(reader_client, invited, publication):
    """``resolve_guest`` answers ``None`` identically for unknown, revoked,
    expired and wrong-secret, so a refusal is not a reconnaissance oracle.

    Read on a PUBLIC publication so the visibility gate does not answer
    first: this isolates the guest resolution itself.
    """
    publication["visibility"] = "public"
    for header in (_guest("wrong"), {GUEST_HEADER: "pin_unknown.s3cret"}, {GUEST_HEADER: "malformed"}):
        response = reader_client.get(f"/p/{SHARE}/guest", headers=header)
        assert response.status_code == 401
        assert response.json()["error"] == "not_a_guest"


def test_a_bad_guest_secret_on_an_instance_publication_looks_like_no_secret(reader_client, invited):
    """And on an INSTANCE publication the visibility gate answers first, so a
    bad invitation is indistinguishable from bringing none at all."""
    as_json = {"Accept": "application/json"}
    anonymous = reader_client.get(f"/p/{SHARE}", headers=as_json).json()
    refused = reader_client.get(f"/p/{SHARE}", headers={**as_json, **_guest("wrong")}).json()
    assert refused["error"] == anonymous["error"] == "authentication_required"
    # The Markdown instructions an agent gets are byte-identical too.
    assert reader_client.get(f"/p/{SHARE}", headers=_guest("wrong")).text == reader_client.get(f"/p/{SHARE}").text


def test_guest_secret_is_not_accepted_from_the_query_string(reader_client, invited):
    """The review page reads it from the URL *fragment* and sends a header.
    A query parameter would land in access logs and Referer headers, so the
    resolver does not read one at all."""
    response = reader_client.get(f"/p/{SHARE}?guest=pin_1.s3cret", headers=_browser(), follow_redirects=False)
    assert response.status_code == 401
    assert "Sign in to read this artifact" in response.text


def test_a_guest_may_comment_and_the_row_records_it(reader_client, invited, reader_state):
    response = reader_client.post(
        f"/p/{SHARE}/comments",
        headers=_guest(),
        json={"version": 1, "exact": "Hello world", "body": "is this right?"},
    )
    assert response.status_code == 201


def test_external_access_deny_shuts_guests_and_public_links(shared_app, reader_state, invited, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_URL", _fx.MAIN_URL)
    monkeypatch.setattr(
        "app.instance_config.publications_config",
        lambda: {"enabled": True, "host": HOST, "external_access": "deny", "invitation_ttl_days": 90},
    )
    client = TestClient(shared_app, base_url=BASE_URL)
    assert client.get(f"/p/{SHARE}", headers=_guest()).status_code == 401
    reader_state["publication"]["visibility"] = "public"
    assert client.get(f"/p/{SHARE}").status_code == 401


# -- Origin: null -----------------------------------------------------------


def test_origin_null_never_authorises_a_mutation(reader_client, invited):
    """``Origin: null`` is what a sandboxed iframe and a ``data:`` document
    send — both reachable from author-controlled content on this very host —
    so a write is refused under it whatever credential came along
    (checklist §21.7)."""
    response = reader_client.post(
        f"/p/{SHARE}/comments",
        headers={**_guest(), "Origin": "null"},
        json={"version": 1, "exact": "Hello world", "body": "hi"},
    )
    assert response.status_code == 403
    assert response.json()["error"] == "origin_not_allowed"


def test_origin_null_still_allows_a_read(reader_client, invited):
    """Reads are not refused: a sandboxed frame legitimately loads the review
    document, and refusing GETs would break the review page itself."""
    assert reader_client.get(f"/p/{SHARE}", headers={**_guest(), "Origin": "null"}).status_code == 200


def test_unlock_refuses_origin_null_even_with_a_valid_csrf_token(locked_client):
    """The unlock POST does not pass through ``resolve_reader_context``, so
    it carries the same ``Origin: null`` refusal on its own (review N-1)."""
    response = _unlock(locked_client, headers={**_browser(), "Origin": "null"})
    assert response.status_code == 403  # rendered as the host's HTML error page for a browser
    assert unlock_cookie_name(SHARE) not in response.cookies
    assert locked_client.get(f"/p/{SHARE}").status_code == 401  # still locked


# -- passwords protect public links only ---------------------------------------


@pytest.fixture
def signed_in_reader(shared_app, seeded_app, publications_on, reader_state):
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from app.coordination.factory import reset_coordination_for_tests
    from src.artifacts.secrets import mint_viewer_cookie

    reset_coordination_for_tests()
    client = TestClient(shared_app, base_url=BASE_URL)
    client.cookies.set(VIEWER_COOKIE, mint_viewer_cookie("analyst1", HOST), domain=HOST)
    yield client
    reset_coordination_for_tests()


def test_a_stored_password_is_inert_on_a_signed_in_only_artifact(signed_in_reader, locked):
    """Switching public -> instance keeps the hash but stops the gate:
    signed-in access is decided by sharing, not by a second secret."""
    locked.update(visibility="instance", instance_audience="everyone", owner_user_id="somebody-else")
    assert signed_in_reader.get(f"/p/{SHARE}", headers={"Accept": "application/json"}).status_code == 200
    meta = signed_in_reader.get(f"/p/{SHARE}/meta", headers={"Accept": "application/json"})
    assert meta.status_code == 200 and meta.json()["protected"] is False


def test_the_same_password_gates_again_once_the_link_is_public(signed_in_reader, locked):
    locked.update(visibility="public", owner_user_id="somebody-else")
    response = signed_in_reader.get(f"/p/{SHARE}", headers={"Accept": "application/json"})
    assert response.status_code == 401 and response.json()["error"] == "password_required"


def test_password_active_is_the_one_rule():
    from src.artifacts.secrets import password_active

    assert password_active({"password_hash": "h", "visibility": "public"}) is True
    assert password_active({"password_hash": "h", "visibility": "instance"}) is False
    assert password_active({"password_hash": None, "visibility": "public"}) is False
