"""Reader host: public links for signed-in readers, and view-as sessions.

Two gaps the demo kit found (``tests/e2e/artifacts/demo/LIFE_SITUATIONS.md``):

* a signed-in reader without a grant got ``404`` on a ``public`` link an
  anonymous visitor could read — signing in made the link worse;
* admin view-as leaked into a real reader session: the handoff minted an
  ordinary 12-hour ``pub_session`` for the viewed-as person, so comments,
  proposals and data refreshes were written as them, and it outlived the
  mode. Now the session is read-only and expires with the view-as ticket.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.artifacts.reader_auth import HANDOFF_NONCE_COOKIE, VIEWER_COOKIE
from src.artifacts.secrets import mint_viewer_cookie, nonce_hash, read_data_token, read_viewer_session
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
ANALYST = "analyst1"


@pytest.fixture
def coordination_reset():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def reader(shared_app, seeded_app, artifacts_on, reader_state, coordination_reset) -> TestClient:
    return TestClient(shared_app, base_url=BASE_URL)


def _signed_in(reader: TestClient, user_id: str = ANALYST, *, view_as: bool = False) -> TestClient:
    reader.cookies.set(VIEWER_COOKIE, mint_viewer_cookie(user_id, HOST, view_as=view_as), domain=HOST)
    return reader


def _json() -> dict:
    return {"Accept": "application/json"}


# -- public links ----------------------------------------------------------


def test_a_signed_in_reader_without_a_grant_reads_a_public_link(reader, reader_state):
    pub = reader_state["artifact"]
    pub.update(visibility="public", owner_user_id="somebody-else")
    assert reader.get(f"/p/{SHARE}").status_code == 200  # anonymous
    assert _signed_in(reader).get(f"/p/{SHARE}").status_code == 200


def test_a_signed_in_reader_of_a_public_link_gets_a_data_token(reader, reader_state):
    pub = reader_state["artifact"]
    pub.update(visibility="public", owner_user_id="somebody-else", data_mode="viewer", share_generation=0)
    body = _signed_in(reader).get(f"/p/{SHARE}").text
    assert 'data-token="' in body
    token = body.split('data-token="', 1)[1].split('"', 1)[0]
    assert token
    assert read_data_token(token)["sub"] == ANALYST


def test_external_access_deny_keeps_a_public_link_closed_to_ungranted_readers(reader, reader_state, artifacts_on):
    reader_state["artifact"].update(visibility="public", owner_user_id="somebody-else")
    artifacts_on["external_access"] = "deny"
    response = _signed_in(reader).get(f"/p/{SHARE}", headers=_json())
    assert response.status_code == 404


# -- view-as sessions on the reader host -----------------------------------


def test_a_view_as_session_reads_but_cannot_write(reader, reader_state):
    pub = reader_state["artifact"]
    pub.update(visibility="instance", owner_user_id=ANALYST, comments_open=True)
    client = _signed_in(reader, view_as=True)
    assert client.get(f"/p/{SHARE}").status_code == 200
    comment = client.post(f"/p/{SHARE}/comments", json={"body": "hi"}, headers={**_json(), "Origin": BASE_URL})
    assert comment.status_code == 403
    assert comment.json()["error"] == "view_as_read_only"
    status = client.post(
        f"/p/{SHARE}/comments/pct_1/status", json={"status": "dismissed"}, headers={**_json(), "Origin": BASE_URL}
    )
    assert status.status_code == 403
    assert status.json()["error"] == "view_as_read_only"
    assert reader_state["service"].comment_calls == []


def test_a_view_as_session_mints_a_read_only_data_token(reader, reader_state):
    pub = reader_state["artifact"]
    pub.update(visibility="instance", owner_user_id=ANALYST, data_mode="viewer", share_generation=0)
    body = _signed_in(reader, view_as=True).get(f"/p/{SHARE}").text
    token = body.split('data-token="', 1)[1].split('"', 1)[0]
    assert read_data_token(token).get("vas") is True


def test_an_ordinary_session_still_writes(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST, comments_open=True)
    response = _signed_in(reader).post(
        f"/p/{SHARE}/comments", json={"body": "hi"}, headers={**_json(), "Origin": BASE_URL}
    )
    assert response.status_code != 403, response.text


def _view_as_main_client(shared_app, seeded_app) -> TestClient:
    from app.auth.view_as import VIEW_AS_COOKIE, sign_ticket

    ticket = sign_ticket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id=ANALYST,
        target_email="analyst@test.com",
    )
    return TestClient(
        shared_app,
        base_url=MAIN_URL,
        cookies={"access_token": seeded_app["admin_token"], VIEW_AS_COOKIE: ticket},
    )


def _handoff(reader: TestClient, main: TestClient):
    reader.get(f"/p/{SHARE}", headers={"Accept": "text/html"}, follow_redirects=False)
    minted = main.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        follow_redirects=False,
    )
    assert minted.status_code == 302, minted.text
    return reader.get(minted.headers["location"].split(HOST, 1)[1], follow_redirects=False)


def test_the_handoff_during_view_as_mints_a_read_only_session_that_ends_with_the_mode(
    shared_app, seeded_app, reader, reader_state
):
    reader_state["artifact"].update(visibility="instance", instance_audience="shared", owner_user_id=ANALYST)
    redeemed = _handoff(reader, _view_as_main_client(shared_app, seeded_app))
    assert redeemed.status_code == 302
    cookie = reader.cookies[VIEWER_COOKIE]
    assert read_viewer_session(cookie, HOST) == (ANALYST, True)
    # Expires with the view-as ticket (30 minutes), never the 12-hour ceiling.
    from app.auth.jwt import verify_token
    from app.auth.view_as import MAX_AGE_SECONDS

    assert verify_token(cookie)["exp"] <= time.time() + MAX_AGE_SECONDS + 5
    max_age = next(h for h in redeemed.headers.get_list("set-cookie") if h.startswith(f"{VIEWER_COOKIE}="))
    assert int(max_age.lower().split("max-age=", 1)[1].split(";", 1)[0]) <= MAX_AGE_SECONDS


def test_the_handoff_without_view_as_mints_an_ordinary_session(shared_app, seeded_app, reader, reader_state):
    reader_state["artifact"].update(visibility="instance", instance_audience="shared", owner_user_id=ANALYST)
    main = TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["analyst_token"]})
    _handoff(reader, main)
    assert read_viewer_session(reader.cookies[VIEWER_COOKIE], HOST) == (ANALYST, False)


def test_an_admin_arriving_cross_site_is_bounced_once_through_the_main_origin(
    shared_app, seeded_app, reader, reader_state
):
    """The view-as ticket is ``SameSite=Strict``: it never rides the
    cross-site redirect from the reader host, so an admin in view-as would
    silently get a session as themselves. An admin's cross-site arrival is
    bounced once through a same-origin page, which a browser follows WITH
    the Strict cookie."""
    reader_state["artifact"].update(visibility="instance", instance_audience="shared", owner_user_id="admin1")
    admin = TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["admin_token"]})
    cross = {"Sec-Fetch-Site": "cross-site"}
    first = admin.get(f"/artifacts/handoff?share={SHARE}&n=abc", headers=cross, follow_redirects=False)
    assert first.status_code == 200
    assert 'http-equiv="refresh"' in first.text
    assert f"/artifacts/handoff?share={SHARE}&amp;n=abc&amp;b=1" in first.text
    assert first.headers["cache-control"] == "no-store"
    again = admin.get(f"/artifacts/handoff?share={SHARE}&n=abc&b=1", headers=cross, follow_redirects=False)
    assert again.status_code == 302


def test_a_non_admin_is_never_bounced(shared_app, seeded_app, reader, reader_state):
    reader_state["artifact"].update(visibility="instance", instance_audience="shared", owner_user_id=ANALYST)
    analyst = TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["analyst_token"]})
    response = analyst.get(
        f"/artifacts/handoff?share={SHARE}&n=abc", headers={"Sec-Fetch-Site": "cross-site"}, follow_redirects=False
    )
    assert response.status_code == 302


def test_an_admin_in_view_as_is_not_bounced(shared_app, seeded_app, reader, reader_state):
    reader_state["artifact"].update(visibility="instance", instance_audience="shared", owner_user_id=ANALYST)
    response = _view_as_main_client(shared_app, seeded_app).get(
        f"/artifacts/handoff?share={SHARE}&n=abc", headers={"Sec-Fetch-Site": "cross-site"}, follow_redirects=False
    )
    assert response.status_code == 302


def test_a_signed_in_reader_without_a_grant_may_hand_off_into_a_public_link(
    shared_app, seeded_app, reader, reader_state
):
    reader_state["artifact"].update(visibility="public", owner_user_id="somebody-else")
    viewer = TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["viewer_token"]})
    assert viewer.get(f"/artifacts/handoff?share={SHARE}&n=abc", follow_redirects=False).status_code == 302
