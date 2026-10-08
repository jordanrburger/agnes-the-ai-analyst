"""Reader host: the five defects the product owner's user test found.

1. A reader session outlived a view-as change: an admin who had opened any
   artifact kept reading as themselves after "View a page as Bob", so Bob
   "saw" an artifact he has no access to — and a view-as session kept reading
   as the previous person. Starting or ending view-as now makes every reader
   session that admin holds stale, and a stale session goes through the
   handoff again (which answers for the current mode).
2. A not-found on a browser navigation was raw JSON.
3. There was no way to read as an anonymous visitor again once a browser had
   a reader session (``LOCAL_DEV_MODE`` signs every handoff in as the admin):
   the host now has its own sign-out.
4. The unlock form was refused on every real browser: under the chrome's
   ``Referrer-Policy: no-referrer`` a form POST carries ``Origin: null``,
   which the host refuses — and the refusal rendered the MAIN origin's error
   page, unstyled, on the reader host.
5. A reader who may not comment could still open the passage composer.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.artifacts.reader_auth import CSRF_COOKIE, HANDOFF_NONCE_COOKIE, VIEWER_COOKIE, note_view_as_change
from src.artifacts.secrets import hash_secret, mint_viewer_cookie, read_viewer_claims
from tests.artifacts import reader_fixtures as _fx

# The reader host is served over https in these tests, where every reader-host
# cookie travels under its `__Host-` name (see reader_auth.cookie_name).
CSRF_COOKIE = "__Host-" + CSRF_COOKIE
HANDOFF_NONCE_COOKIE = "__Host-" + HANDOFF_NONCE_COOKIE
VIEWER_COOKIE = "__Host-" + VIEWER_COOKIE

HOST = _fx.HOST
BASE_URL = _fx.BASE_URL
MAIN_URL = _fx.MAIN_URL
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state

SHARE = "sharE1"
ADMIN = "admin1"
ANALYST = "analyst1"
HTML = {"Accept": "text/html,application/xhtml+xml"}
JSON = {"Accept": "application/json"}
STATIC = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "artifacts"


@pytest.fixture
def coordination_reset():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


@pytest.fixture
def reader(shared_app, seeded_app, artifacts_on, reader_state, coordination_reset) -> TestClient:
    return TestClient(shared_app, base_url=BASE_URL)


def _session(reader: TestClient, user_id: str, *, view_as: bool = False, viewer: str | None = None) -> TestClient:
    cookie = mint_viewer_cookie(user_id, HOST, view_as=view_as, viewer_user_id=viewer)
    reader.cookies.set(VIEWER_COOKIE, cookie, domain=HOST)
    return reader


# -- 1. a view-as change makes the admin's reader sessions stale -------------


def test_an_admins_own_session_is_stale_after_they_start_view_as(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ADMIN)
    client = _session(reader, ADMIN)
    assert client.get(f"/p/{SHARE}", headers=HTML).status_code == 200
    time.sleep(0.002)
    note_view_as_change(ADMIN)
    stale = client.get(f"/p/{SHARE}", headers=HTML)
    # Signed in again through the handoff, never read as the admin.
    assert stale.status_code == 401
    assert "Sign in to read this artifact" in stale.text
    assert HANDOFF_NONCE_COOKIE in client.cookies


def test_a_view_as_session_is_stale_once_the_admin_leaves_or_switches(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST, view_as=True, viewer=ADMIN)
    assert client.get(f"/p/{SHARE}", headers=HTML).status_code == 200
    time.sleep(0.002)
    note_view_as_change(ADMIN)
    assert client.get(f"/p/{SHARE}", headers=JSON).status_code == 401


def test_a_session_minted_after_the_change_is_current(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    note_view_as_change(ADMIN)
    time.sleep(0.002)
    client = _session(reader, ANALYST, view_as=True, viewer=ADMIN)
    assert client.get(f"/p/{SHARE}", headers=HTML).status_code == 200


def test_another_persons_session_is_untouched_by_an_admins_view_as(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST)
    client = _session(reader, ANALYST)
    time.sleep(0.002)
    note_view_as_change(ADMIN)
    assert client.get(f"/p/{SHARE}", headers=HTML).status_code == 200


def test_a_stale_session_on_a_public_link_signs_in_again_rather_than_reading_anonymously(reader, reader_state):
    reader_state["artifact"].update(visibility="public", owner_user_id=ANALYST)
    assert reader.get(f"/p/{SHARE}", headers=HTML).status_code == 200  # anonymous, no session
    client = _session(reader, ADMIN)
    time.sleep(0.002)
    note_view_as_change(ADMIN)
    assert client.get(f"/p/{SHARE}", headers=HTML).status_code == 401


def test_the_handoff_records_who_was_viewing_as(shared_app, seeded_app, reader, reader_state):
    from app.auth.view_as import VIEW_AS_COOKIE, sign_ticket
    from src.artifacts.secrets import nonce_hash

    reader_state["artifact"].update(visibility="instance", instance_audience="shared", owner_user_id=ANALYST)
    ticket = sign_ticket(
        viewer_user_id=ADMIN, viewer_email="admin@test.com", target_user_id=ANALYST, target_email="analyst@test.com"
    )
    main = TestClient(
        shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["admin_token"], VIEW_AS_COOKIE: ticket}
    )
    reader.get(f"/p/{SHARE}", headers=HTML)
    minted = main.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        follow_redirects=False,
    )
    reader.get(minted.headers["location"].split(HOST, 1)[1], follow_redirects=False)
    session = read_viewer_claims(reader.cookies[VIEWER_COOKIE], HOST)
    assert (session.user_id, session.view_as, session.viewer_user_id) == (ANALYST, True, ADMIN)


def _epoch(user_id: str) -> int:
    from app.artifacts.reader_auth import _view_as_epoch_ms

    return _view_as_epoch_ms(user_id)


def test_entering_and_leaving_view_as_both_record_the_change(shared_app, seeded_app, artifacts_on, coordination_reset):
    main = TestClient(
        shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["admin_token"], "web_csrf": "tok"}
    )
    assert _epoch(ADMIN) == 0
    entered = main.post(
        "/admin/view-as", data={"user_id": ANALYST, "csrf_token": "tok", "next": "/"}, follow_redirects=False
    )
    assert entered.status_code == 303, entered.text
    first = _epoch(ADMIN)
    assert first > 0
    time.sleep(0.002)
    left = main.post("/admin/view-as/exit", data={"csrf_token": "tok"}, follow_redirects=False)
    assert left.status_code == 303
    assert _epoch(ADMIN) > first


# -- 2. not found is a page for a browser -------------------------------------


def test_not_found_is_an_html_page_for_a_browser_and_json_for_a_script(reader, reader_state):
    # Signed in, but the artifact is not shared with this person.
    reader_state["artifact"].update(visibility="instance", owner_user_id="somebody-else")
    client = _session(reader, "viewer1")
    page = client.get(f"/p/{SHARE}/raw", headers=HTML)
    assert page.status_code == 404
    assert page.headers["content-type"].startswith("text/html")
    assert "Nothing to read here" in page.text
    assert "/_signout" in page.text
    api = client.get(f"/p/{SHARE}", headers=JSON)
    assert api.status_code == 404
    assert api.json()["error"] == "not_found"


def test_an_unknown_path_on_the_host_gets_the_hosts_own_page(reader):
    page = reader.get("/no/such/page", headers=HTML)
    assert page.status_code == 404
    assert "Nothing to read here" in page.text
    # Not the main origin's error page: nothing it links exists on this host.
    assert "/static/" not in page.text


# -- 3. signing out of the reader host ---------------------------------------


def test_sign_out_is_a_confirmed_post_and_ends_only_the_reader_session(reader, reader_state):
    reader_state["artifact"].update(visibility="public", owner_user_id=ANALYST)
    client = _session(reader, ADMIN)
    form = client.get(f"/_signout?next=/p/{SHARE}", headers=HTML)
    assert form.status_code == 200
    assert 'action="/_signout"' in form.text
    assert form.headers["referrer-policy"] == "same-origin"
    assert VIEWER_COOKIE in client.cookies  # a GET changes nothing

    refused = client.post("/_signout", data={"csrf_token": "forged"}, headers={**HTML, "Origin": BASE_URL})
    assert refused.status_code == 403
    assert VIEWER_COOKIE in client.cookies

    done = client.post(
        "/_signout",
        data={"csrf_token": client.cookies[CSRF_COOKIE], "next": f"/p/{SHARE}"},
        headers={**HTML, "Origin": BASE_URL},
    )
    assert done.status_code == 200
    assert "You are signed out here" in done.text
    assert f'href="/p/{SHARE}"' in done.text
    assert VIEWER_COOKIE not in client.cookies


def test_sign_out_never_returns_off_the_host(reader):
    form = reader.get("/_signout?next=https://evil.example/", headers=HTML)
    assert "evil.example" not in form.text


def test_sign_out_refuses_origin_null(reader):
    reader.get("/_signout", headers=HTML)
    response = reader.post(
        "/_signout", data={"csrf_token": reader.cookies[CSRF_COOKIE]}, headers={**HTML, "Origin": "null"}
    )
    assert response.status_code == 403


def test_the_reader_menu_tag_still_discloses_signed_in(reader, reader_state):
    """`data-signed-in` still rides the tag (other chrome, and a reader
    inspecting the DOM, may care), but the menu itself no longer builds a
    sign-out row from it (spec §8.5 v2 redesign, product decision): that row
    was retired outright -- `/_signout` remains reachable directly, just not
    linked from inside a document a reader might not trust."""
    from app.artifacts import pages

    assert 'data-signed-in="1"' in pages.reader_menu_script_tag(SHARE, signed_in=True)
    reader_state["artifact"].update(visibility="public", owner_user_id=ANALYST, reader_menu=True)
    assert 'data-signed-in="0"' in reader.get(f"/p/{SHARE}", headers=HTML).text
    assert 'data-signed-in="1"' in _session(reader, ANALYST).get(f"/p/{SHARE}", headers=HTML).text
    js = (STATIC / "reader-menu.js").read_text()
    # Strip comments before asserting on CODE: the header comment above
    # itself names `/_signout` while explaining that the route still works,
    # which would otherwise false-positive this check.
    code = re.sub(r"/\*.*?\*/", "", js, flags=re.DOTALL)
    code = re.sub(r"^\s*//.*$", "", code, flags=re.MULTILINE)
    assert "/_signout" not in code
    assert "Sign out of the reader host" not in code


# -- 4. the unlock form works in a browser ------------------------------------


def test_the_unlock_page_lets_its_own_form_send_an_origin(reader, reader_state):
    reader_state["artifact"].update(password_hash=hash_secret("partner-2027"), password_epoch=1)
    gate = reader.get(f"/p/{SHARE}", headers=HTML)
    assert gate.status_code == 401
    # `no-referrer` makes a browser send `Origin: null` on the form POST,
    # which the host refuses; `same-origin` sends the real origin, to this
    # host only.
    assert gate.headers["referrer-policy"] == "same-origin"
    unlocked = reader.post(
        f"/p/{SHARE}/unlock",
        data={"password": "partner-2027", "csrf_token": reader.cookies[CSRF_COOKIE]},
        headers={**HTML, "Origin": BASE_URL},
        follow_redirects=False,
    )
    assert unlocked.status_code == 303
    assert reader.get(f"/p/{SHARE}", headers=HTML).status_code == 200


def test_a_refused_unlock_renders_the_hosts_page_not_the_main_origins(reader, reader_state):
    reader_state["artifact"].update(password_hash=hash_secret("partner-2027"), password_epoch=1)
    reader.get(f"/p/{SHARE}", headers=HTML)
    refused = reader.post(
        f"/p/{SHARE}/unlock",
        data={"password": "partner-2027", "csrf_token": reader.cookies[CSRF_COOKIE]},
        headers={**HTML, "Origin": "null"},
        follow_redirects=False,
    )
    assert refused.status_code == 403
    assert "/static/" not in refused.text
    assert "This is not open to you" in refused.text


# -- 5. no composer for a reader who may not comment -------------------------


def test_the_review_page_shows_closed_comments_instead_of_the_composer(reader, reader_state, monkeypatch):
    from app.artifacts import access

    reader_state["artifact"].update(visibility="instance", owner_user_id="somebody-else", comments_open=False)
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    page = _session(reader, ANALYST).get(f"/p/{SHARE}/review", headers=HTML).text
    assert '<p class="rv-hint" id="rv-closed">Comments are closed for you on this artifact.</p>' in page
    assert '<p class="rv-hint" id="rv-hint" hidden>' in page


def test_a_view_as_reader_is_told_comments_are_closed(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST, comments_open=True)
    client = _session(reader, ANALYST, view_as=True, viewer=ADMIN)
    page = client.get(f"/p/{SHARE}/review", headers=HTML).text
    assert "read-only: comments are closed" in page
    assert client.get(f"/p/{SHARE}/comments", headers=JSON).json()["may_comment"] is False


def test_a_final_artifact_stays_open_to_comments_on_first_paint(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST, status="final", comments_open=True)
    client = _session(reader, ANALYST)
    page = client.get(f"/p/{SHARE}/review", headers=HTML).text
    assert '<p class="rv-hint" id="rv-closed">' not in page
    assert client.get(f"/p/{SHARE}/comments", headers=JSON).json()["may_comment"] is True



def test_review_js_opens_the_composer_only_for_a_reader_who_may_comment():
    js = (STATIC / "review.js").read_text()
    assert "if (picked && canComment) { openComposer(picked); }" in js
    assert 'show($("rv-hint"), canComment);' in js
