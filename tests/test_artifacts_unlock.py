"""Spec §8.3: the password gate, the unlock cookie — and no guest credential.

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
    PASSWORD_HEADER,
    unlock_cookie_name,
)
from src.artifacts.secrets import hash_secret, mint_unlock_cookie
from tests.artifacts import reader_fixtures as _fx

# The reader host is served over https in these tests, where every reader-host
# cookie travels under its `__Host-` name (see reader_auth.cookie_name).
CSRF_COOKIE = "__Host-" + CSRF_COOKIE
VIEWER_COOKIE = "__Host-pub_session"
_unlock_cookie_base = unlock_cookie_name


def unlock_cookie_name(share_id):
    return "__Host-" + _unlock_cookie_base(share_id)


HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
SECRET = "correct horse battery staple"


@pytest.fixture
def locked(artifact):
    artifact["password_hash"] = hash_secret(SECRET)
    artifact["password_epoch"] = 3
    return artifact


@pytest.fixture
def locked_client(reader_client, locked):
    return reader_client


def _browser() -> dict:
    return {"Accept": "text/html,application/xhtml+xml"}


# -- the gate ---------------------------------------------------------------


def test_locked_artifact_shows_the_form_to_a_browser(locked_client):
    response = locked_client.get(f"/p/{SHARE}", headers=_browser())
    assert response.status_code == 401
    assert "Password required" in response.text
    assert 'name="csrf_token"' in response.text
    # The form is Agnes's own page, so it must NOT be sandboxed.
    assert "sandbox" not in response.headers["content-security-policy"]
    # ...and it mints the double-submit cookie the POST will check.
    assert CSRF_COOKIE in locked_client.cookies


def test_locked_artifact_answers_401_json_to_a_machine(locked_client):
    response = locked_client.get(f"/p/{SHARE}", headers={"Accept": "application/json"})
    assert response.status_code == 401
    assert response.json()["error"] == "password_required"
    # The hint names the header the resolver actually reads, so a machine can
    # act on the refusal rather than guess.
    assert PASSWORD_HEADER == "x-artifact-password"
    assert "X-Artifact-Password" in response.json()["hint"]


def test_password_header_is_the_machine_equivalent(locked_client):
    response = locked_client.get(f"/p/{SHARE}", headers={"X-Artifact-Password": SECRET})
    assert response.status_code == 200
    assert locked_client.get(f"/p/{SHARE}", headers={"X-Artifact-Password": "wrong"}).status_code == 401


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
    # locked artifact, or the review page on any of them.
    client.get(f"/p/{SHARE}", headers=_browser())
    if CSRF_COOKIE not in client.cookies:
        client.get(f"/p/{SHARE}/review", headers=_browser())
    data = {"password": password, "csrf_token": client.cookies[CSRF_COOKIE]}
    data.update(kwargs.pop("data", {}))
    # A browser's form POST carries this host's Origin (the gate page sets
    # `Referrer-Policy: same-origin` so that it does); the route requires it.
    kwargs["headers"] = {"Origin": BASE_URL, **kwargs.get("headers", {})}
    return client.post(f"/p/{SHARE}/unlock", data=data, follow_redirects=False, **kwargs)


def test_unlock_sets_a_host_prefixed_epoch_bound_cookie(locked_client):
    response = _unlock(locked_client)
    assert response.status_code == 303
    assert response.headers["location"] == f"/p/{SHARE}"
    cookie = unlock_cookie_name(SHARE)
    assert cookie in response.cookies
    set_cookie = response.headers["set-cookie"]
    assert set_cookie.startswith("__Host-pub_unlock_")
    assert "Path=/;" in set_cookie and "Secure" in set_cookie and "Domain" not in set_cookie
    assert locked_client.get(f"/p/{SHARE}").status_code == 200


def test_wrong_password_reshows_the_form_and_grants_nothing(locked_client):
    response = _unlock(locked_client, password="nope")
    assert response.status_code == 401
    assert unlock_cookie_name(SHARE) not in response.cookies
    assert locked_client.get(f"/p/{SHARE}").status_code == 401


def test_unlock_requires_the_csrf_token(locked_client):
    locked_client.get(f"/p/{SHARE}", headers=_browser())
    response = locked_client.post(
        f"/p/{SHARE}/unlock", data={"password": SECRET}, headers={"Origin": BASE_URL}, follow_redirects=False
    )
    assert response.status_code == 403
    assert response.json()["error"] == "csrf_failed"


def test_unlock_marks_the_next_open_for_the_viewer_for_one_minute(locked_client):
    response = _unlock(locked_client)
    marker = [c for c in response.headers.get_list("set-cookie") if c.startswith("__Host-pub_unlocked=")]
    assert len(marker) == 1
    assert "max-age=60" in marker[0].lower() and "httponly" in marker[0].lower()


def test_a_stale_form_in_a_browser_asks_for_the_password_again(locked_client):
    locked_client.get(f"/p/{SHARE}", headers=_browser())
    response = locked_client.post(
        f"/p/{SHARE}/unlock",
        data={"password": SECRET},
        headers={"Origin": BASE_URL, **_browser()},
        follow_redirects=False,
    )
    assert response.status_code == 401
    assert "That took too long. Enter the password again." in response.text
    assert unlock_cookie_name(SHARE) not in response.cookies


def test_a_stale_form_keeps_the_return_address_it_carried(locked_client):
    locked_client.get(f"/p/{SHARE}", headers=_browser())
    response = locked_client.post(
        f"/p/{SHARE}/unlock",
        data={"password": SECRET, "next": f"/p/{SHARE}?utm_source=news"},
        headers={"Origin": BASE_URL, **_browser()},
        follow_redirects=False,
    )
    assert response.status_code == 401
    assert "utm_source%3Dnews" in response.text


def test_unlocking_returns_to_the_link_in_its_language(locked_client):
    response = _unlock(locked_client, data={"next": f"/p/{SHARE}?lang=en&utm_source=news"})
    assert response.status_code == 303
    assert response.headers["location"] == f"/p/{SHARE}?utm_source=news&lang=en"


@pytest.mark.parametrize("space_reader", [True, False])
@pytest.mark.parametrize(
    ("candidate", "returned"),
    [
        (f"/p/{SHARE}/v/2?lang=en", f"/p/{SHARE}/v/2?lang=en"),
        (f"/p/{SHARE}?utm_source=tv&lang=pt-BR&refresh=auto", f"/p/{SHARE}?utm_source=tv&refresh=auto&lang=pt-BR"),
        (f"/p/{SHARE}?utm_source=tv&lang=en&lang=cs", f"/p/{SHARE}?utm_source=tv"),
        (f"/p/{SHARE}?utm_source=tv&lang=en%22", f"/p/{SHARE}?utm_source=tv"),
        (f"/p/{SHARE}?utm_source=tv&lang=e", f"/p/{SHARE}?utm_source=tv"),
    ],
)
def test_unlocking_keeps_one_valid_language_whatever_the_space_reader_says(
    monkeypatch, space_reader, candidate, returned
):
    from app.api.artifacts_reader import _unlock_return_path

    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: space_reader)
    assert _unlock_return_path(candidate, SHARE) == returned


@pytest.mark.parametrize(
    ("candidate", "returned"),
    [
        (f"/p/{SHARE}/pages/research?space=spaceA&lang=en", f"/p/{SHARE}/pages/research?space=spaceA&lang=en"),
        (f"/p/{SHARE}/pages/research?lang=en&space=spaceA", f"/p/{SHARE}/pages/research?space=spaceA&lang=en"),
        (f"/p/{SHARE}/pages/research?space=spaceA&lang=en&lang=cs", f"/p/{SHARE}/pages/research?space=spaceA"),
        (f"/p/{SHARE}/pages/research?space=spaceA&lang=e", f"/p/{SHARE}/pages/research?space=spaceA"),
        (f"/p/{SHARE}/v/2?lang=en&lang=cs", f"/p/{SHARE}/v/2"),
    ],
)
def test_the_space_reader_return_normalises_the_language(monkeypatch, candidate, returned):
    from app.api.artifacts_reader import _unlock_return_path

    monkeypatch.setattr("app.api.artifacts_reader.space_reader_enabled", lambda: True)
    assert _unlock_return_path(candidate, SHARE) == returned


def test_a_password_change_invalidates_every_cookie_already_issued(locked_client, locked):
    """Epoch invalidation, the whole point of putting the epoch in the token:
    no per-cookie bookkeeping, no revocation list."""
    _unlock(locked_client)
    assert locked_client.get(f"/p/{SHARE}").status_code == 200
    locked["password_epoch"] = 4  # what `update_settings(password_hash=…)` does
    assert locked_client.get(f"/p/{SHARE}").status_code == 401


def test_an_unlock_cookie_for_another_artifact_does_not_transfer(locked_client, locked):
    """The cookie's PATH is routing; the share id inside the token is the
    authorization (spec §8.3)."""
    locked_client.cookies.set(unlock_cookie_name(SHARE), mint_unlock_cookie("someOther", 3))
    assert locked_client.get(f"/p/{SHARE}").status_code == 401


def test_a_manager_bypasses_the_password(signed_in_reader, locked):
    locked.update(visibility="public", owner_user_id="analyst1")
    assert signed_in_reader.get(f"/p/{SHARE}", headers={"Accept": "application/json"}).status_code == 200


def test_unlock_of_an_unprotected_artifact_just_redirects(reader_client):
    response = _unlock(reader_client, password="anything")
    assert response.status_code == 303
    assert response.headers["location"] == f"/p/{SHARE}"


def test_unlock_charges_the_per_artifact_hourly_counter(locked_client, reader_state):
    _unlock(locked_client, password="nope")
    counters = reader_state["repo"].counters
    assert any(scope == "unlock" and key == "pub_1" for scope, key, _bucket in counters)


def test_the_per_artifact_counter_refuses_past_its_ceiling(locked_client, reader_state, monkeypatch):
    """Rotating source addresses walk past the per-IP slowapi limit; this
    counter is what they do not walk past."""
    monkeypatch.setattr("app.artifacts.reader_auth.UNLOCK_PER_ARTIFACT_PER_HOUR", 1)
    assert _unlock(locked_client, password="nope").status_code == 401
    spent = _unlock(locked_client, password=SECRET)
    assert spent.status_code == 429
    assert spent.json()["error"] == "quota_exceeded"


def test_unlock_is_rate_limited_per_ip(shared_app, artifacts_on, reader_state, locked, tmp_path, monkeypatch):
    """The per-client-IP limit is live on this route (30/hour, on the
    slowapi storage — ``reader_auth.charge_password_attempt``).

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
            headers={"Origin": BASE_URL},
            follow_redirects=False,
        ).status_code
        for _ in range(32)
    ]
    limiter.reset()
    assert 429 in statuses, statuses


# -- no guests ----------------------------------------------------------------
#
# Guest invitations were removed (migration 0156): external sharing is a public
# link with an optional password. The old guest header and routes must be inert.


@pytest.fixture
def instance_only(reader_state, artifact):
    artifact["visibility"] = "instance"
    return artifact


def test_a_guest_header_grants_nothing(reader_client, instance_only):
    as_json = {"Accept": "application/json"}
    anonymous = reader_client.get(f"/p/{SHARE}", headers=as_json)
    with_header = reader_client.get(f"/p/{SHARE}", headers={**as_json, "X-Artifact-Guest": "pin_1.s3cret"})
    assert anonymous.status_code == with_header.status_code == 401
    assert with_header.json()["error"] == "authentication_required"


def test_the_guest_routes_are_gone(reader_client, artifact):
    artifact["visibility"] = "public"
    assert reader_client.get(f"/p/{SHARE}/guest").status_code in (404, 405)
    assert reader_client.post(f"/p/{SHARE}/guest/session").status_code in (404, 405)


def test_an_anonymous_public_reader_may_not_comment(reader_client, artifact, reader_state):
    """A public link opens the document to anyone, but a comment needs an
    Agnes identity — there is no one to attribute it to otherwise."""
    artifact["visibility"] = "public"
    response = reader_client.post(
        f"/p/{SHARE}/comments", json={"version": 1, "exact": "Hello world", "body": "is this right?"}
    )
    assert response.status_code == 403
    assert reader_state["service"].comment_calls == []


def test_external_access_deny_shuts_public_links(shared_app, reader_state, monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("PUBLIC_URL", _fx.MAIN_URL)
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"enabled": True, "host": HOST, "external_access": "deny"},
    )
    client = TestClient(shared_app, base_url=BASE_URL)
    reader_state["artifact"]["visibility"] = "public"
    assert client.get(f"/p/{SHARE}").status_code == 401


# -- Origin: null -----------------------------------------------------------


def test_origin_null_never_authorises_a_mutation(reader_client, artifact):
    """``Origin: null`` is what a sandboxed iframe and a ``data:`` document
    send — both reachable from author-controlled content on this very host —
    so a write is refused under it whatever credential came along
    (checklist §21.7)."""
    response = reader_client.post(
        f"/p/{SHARE}/comments",
        headers={"Origin": "null"},
        json={"version": 1, "exact": "Hello world", "body": "hi"},
    )
    assert response.status_code == 403
    assert response.json()["error"] == "origin_not_allowed"


def test_origin_null_still_allows_a_read(reader_client, artifact):
    """Reads are not refused: a sandboxed frame legitimately loads the review
    document, and refusing GETs would break the review page itself."""
    assert reader_client.get(f"/p/{SHARE}", headers={"Origin": "null"}).status_code == 200


def test_unlock_refuses_origin_null_even_with_a_valid_csrf_token(locked_client):
    """The unlock POST does not pass through ``resolve_reader_context``, so
    it carries the same ``Origin: null`` refusal on its own (review N-1)."""
    response = _unlock(locked_client, headers={**_browser(), "Origin": "null"})
    assert response.status_code == 403  # rendered as the host's HTML error page for a browser
    assert unlock_cookie_name(SHARE) not in response.cookies
    assert locked_client.get(f"/p/{SHARE}").status_code == 401  # still locked


# -- passwords protect public links only ---------------------------------------


@pytest.fixture
def signed_in_reader(shared_app, seeded_app, artifacts_on, reader_state):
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


def test_unlock_returns_to_the_linked_passage_and_spends_it(locked_client):
    from urllib.parse import quote

    fragment = "tab=2&agnes-passage=" + quote('{"exact":"Revenue grew","prefix":"","suffix":""}', safe="")
    locked_client.cookies.set("__Host-pub_hs_passage", quote(f"{SHARE}|{fragment}", safe=""), domain=HOST)
    assert _unlock(locked_client, password="nope").status_code == 401
    response = _unlock(locked_client)
    assert response.headers["location"] == f"/p/{SHARE}#{fragment}"
    assert any(
        h.startswith("__Host-pub_hs_passage=") and "Max-Age=0" in h for h in response.headers.get_list("set-cookie")
    )
    locked_client.cookies.set("__Host-pub_hs_passage", quote(f"otherShare|{fragment}", safe=""), domain=HOST)
    assert _unlock(locked_client).headers["location"] == f"/p/{SHARE}"
    plain = _unlock(locked_client).headers.get_list("set-cookie")
    assert not any(h.startswith("__Host-pub_hs_passage=") for h in plain)


def test_only_a_bounded_passage_fragment_for_this_artifact_rides_a_sign_in_or_unlock():
    from urllib.parse import quote

    from app.artifacts.reader_auth import passage_fragment

    envelope = "agnes-passage=" + quote('{"exact":"Costs fell.","prefix":"","suffix":""}', safe="")
    for fragment in (envelope, "tab=2&" + envelope):
        assert passage_fragment(quote(f"{SHARE}|{fragment}", safe=""), SHARE) == fragment
    for value in (
        quote(f"other|{envelope}", safe=""),
        quote(f"{SHARE}|tab=2", safe=""),
        quote(f"{SHARE}|x{envelope}", safe=""),
        quote(f"{SHARE}|{envelope}\r\nX-Injected: 1", safe=""),
        quote(f"{SHARE}|{envelope}" + "a" * 5000, safe=""),
        "%FF%FE",
        "",
    ):
        assert passage_fragment(value, SHARE) is None, value
