"""Artifacts: three defects an automated user test found.

1. The reader menu offered "Comment on this document" to every reader,
   including one who may not comment (Reader role with comments closed, a
   Final artifact, a read-only view-as session). It is now offered only when
   the review page itself would open the composer — the same rule
   (``_may_comment_now``) drives both.
2. Signing in on the reader host landed on ``/p/<id>`` whatever deeper path
   (and query) the reader had opened. The original path now rides the
   handoff in a host-only cookie and is re-validated before the redirect.
3. People & access labelled a group added in the current session
   "Read / Contribute / Manage" while saved groups read
   "Reader / Commenter / Editor".
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.artifacts.reader_auth import HANDOFF_NONCE_COOKIE, HANDOFF_RETURN_COOKIE, VIEWER_COOKIE, safe_return_path
from src.artifacts.secrets import mint_viewer_cookie, nonce_hash
from tests.artifacts import reader_fixtures as _fx

# The reader host is served over https in these tests, where every reader-host
# cookie travels under its `__Host-` name (see reader_auth.cookie_name).
HANDOFF_NONCE_COOKIE = "__Host-" + HANDOFF_NONCE_COOKIE
HANDOFF_RETURN_COOKIE = "__Host-" + HANDOFF_RETURN_COOKIE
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
ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "web" / "static"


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


# -- 1. the menu offers commenting only to a reader who may comment ----------


def test_the_menu_tag_carries_may_comment():
    from app.artifacts import pages

    assert 'data-may-comment="0"' in pages.reader_menu_script_tag(SHARE)
    assert 'data-may-comment="1"' in pages.reader_menu_script_tag(SHARE, may_comment=True)


def test_a_commenter_is_offered_commenting(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST, reader_menu=True, comments_open=True)
    page = _session(reader, ANALYST).get(f"/p/{SHARE}", headers=HTML).text
    assert 'data-may-comment="1"' in page


def test_a_reader_with_comments_closed_is_not(reader, reader_state, monkeypatch):
    from app.artifacts import access

    reader_state["artifact"].update(
        visibility="instance", owner_user_id="somebody-else", reader_menu=True, comments_open=False
    )
    monkeypatch.setattr(access, "effective_level", lambda user, artifact: "read")
    page = _session(reader, ANALYST).get(f"/p/{SHARE}", headers=HTML).text
    assert 'data-may-comment="0"' in page


def test_a_final_artifact_is_still_offered_commenting(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST, reader_menu=True, status="final")
    page = _session(reader, ANALYST).get(f"/p/{SHARE}", headers=HTML).text
    assert 'data-may-comment="1"' in page



def test_a_view_as_session_is_not(reader, reader_state):
    reader_state["artifact"].update(visibility="instance", owner_user_id=ANALYST, reader_menu=True, comments_open=True)
    page = _session(reader, ANALYST, view_as=True, viewer=ADMIN).get(f"/p/{SHARE}", headers=HTML).text
    assert 'data-may-comment="0"' in page


def test_the_menu_script_gates_the_comment_row_on_may_comment():
    """Redesign (spec §8.5 v2): "Comment" is now a primary-actions button,
    not the old "Comment on this document" row -- still gated on
    `mayComment`, and it renders before the "Read" group's rows (which now
    say "Version history", not "Versions and history")."""
    js = (STATIC / "artifacts" / "reader-menu.js").read_text()
    assert 'var mayComment = script.getAttribute("data-may-comment") === "1";' in js
    gate = js.index('if (mayComment && !isHidden("comment")) {')
    comment_row = js.index('el("a", "pubmenu-action", "Comment")')
    # `js.index("Version history", gate)`: the header comment names "Version
    # history" too (as part of describing the "Read" group), well before the
    # code that builds the row -- only the CODE occurrence matters here.
    version_row = js.index('el("a", "pubmenu-row-title", "Version history")', gate)
    assert gate < comment_row < version_row


# -- 2. sign-in returns to the path the reader opened -------------------------


def _mint_and_redeem(shared_app, seeded_app, reader: TestClient) -> str:
    main = TestClient(shared_app, base_url=MAIN_URL, cookies={"access_token": seeded_app["analyst_token"]})
    minted = main.get(
        f"/artifacts/handoff?share={SHARE}&n={nonce_hash(reader.cookies[HANDOFF_NONCE_COOKIE])}",
        follow_redirects=False,
    )
    assert minted.status_code == 302, minted.text
    redeemed = reader.get(minted.headers["location"].split(HOST, 1)[1], follow_redirects=False)
    assert redeemed.status_code == 302, redeemed.text
    assert HANDOFF_RETURN_COOKIE not in reader.cookies  # spent with the nonce
    return redeemed.headers["location"]


def _sign_in_through_handoff(shared_app, seeded_app, reader: TestClient, path: str) -> str:
    """Open ``path`` signed out, run the main-origin half, redeem; return
    where the reader host sends the browser."""
    assert reader.get(path, headers=HTML).status_code == 401
    return _mint_and_redeem(shared_app, seeded_app, reader)


def test_sign_in_returns_to_the_review_page_with_its_query(shared_app, seeded_app, reader, reader_state):
    reader_state["artifact"].update(visibility="instance", instance_audience="everyone", owner_user_id=ADMIN)
    location = _sign_in_through_handoff(shared_app, seeded_app, reader, f"/p/{SHARE}/review?v=2&t=abc")
    assert location == f"/p/{SHARE}/review?v=2&t=abc"


def test_sign_in_on_the_document_itself_still_lands_there(shared_app, seeded_app, reader, reader_state):
    reader_state["artifact"].update(visibility="instance", instance_audience="everyone", owner_user_id=ADMIN)
    assert _sign_in_through_handoff(shared_app, seeded_app, reader, f"/p/{SHARE}") == f"/p/{SHARE}"


def test_a_planted_return_cookie_cannot_leave_the_artifact(shared_app, seeded_app, reader, reader_state):
    reader_state["artifact"].update(visibility="instance", instance_audience="everyone", owner_user_id=ADMIN)
    assert reader.get(f"/p/{SHARE}", headers=HTML).status_code == 401
    # Author content on this host could set a cookie; the redemption must
    # still refuse anything outside this artifact.
    reader.cookies.set(HANDOFF_RETURN_COOKIE, "/p/otherShare/review", domain=HOST)
    assert _mint_and_redeem(shared_app, seeded_app, reader) == f"/p/{SHARE}"


@pytest.mark.parametrize(
    "value",
    [
        "",
        "https://evil.example/p/sharE1",
        "//evil.example/p/sharE1",
        "/p/sharE10",
        "/p/sharE1x/review",
        "/p/other/review",
        "/p/sharE1/../../evil",
        "/p/sharE1/%2e%2e/evil",
        "/p/sharE1/./review",
        "/p/sharE1//evil.example",
        "/p/sharE1/review\\evil",
        "/p/sharE1/review#frag",
        "/p/sharE1/re view",
        "/p/sharE1/review?next=https://evil.example",
        "/p/sharE1/review\r\nLocation: https://evil.example",
        "/p/sharE1/" + "a" * 2048,
    ],
)
def test_the_return_path_is_refused_unless_it_stays_in_this_artifact(value):
    assert safe_return_path(value, SHARE) is None


@pytest.mark.parametrize(
    "value",
    ["/p/sharE1", "/p/sharE1/review", "/p/sharE1/review?v=2&t=abc", "/p/sharE1/versions?format=html", "/p/sharE1?v=3"],
)
def test_a_path_inside_the_artifact_is_accepted(value):
    assert safe_return_path(value, SHARE) == value


# -- 3. one role vocabulary in People & access --------------------------------


def test_a_newly_added_group_uses_the_same_role_labels():
    js = (STATIC / "js" / "artifacts.js").read_text()
    assert 'const LEVEL_LABELS = { read: "Reader", contribute: "Commenter", manage: "Editor" };' in js
    assert "opt.textContent = LEVEL_LABELS[lv];" in js
    assert "lv.charAt(0).toUpperCase()" not in js
    template = (ROOT / "app" / "web" / "templates" / "artifact_detail.html").read_text()
    assert "'read': 'Reader', 'contribute': 'Commenter', 'manage': 'Editor'" in template
