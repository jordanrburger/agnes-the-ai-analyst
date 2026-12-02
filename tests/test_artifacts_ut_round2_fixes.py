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

import base64
import zlib
from pathlib import Path
from random import Random
from string import ascii_letters, digits
from urllib.parse import urlencode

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
    gate = js.index('if ((mayComment || showCommentCount) && !isHidden("comment")) {')
    comment_row = js.index('el("a", "pubmenu-action", showCommentCount ?')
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


@pytest.mark.parametrize(
    "suffix",
    [
        "/review?v=2&t=abc",
        "/v/1?"
        + urlencode(
            {
                "space": "parent-share",
                "q": "漢" * 200,
                "space_q": "🌍" * 200,
                "space_offset": 100000,
                "space_limit": 100,
                "space_position": 10000000,
            }
        ),
    ],
)
def test_sign_in_returns_to_the_review_page_with_its_query(shared_app, seeded_app, reader, reader_state, suffix):
    reader_state["artifact"].update(visibility="instance", instance_audience="everyone", owner_user_id=ADMIN)
    destination = f"/p/{SHARE}{suffix}"
    location = _sign_in_through_handoff(shared_app, seeded_app, reader, destination)
    assert location == destination


@pytest.mark.parametrize(
    "payload",
    [
        b"/p/otherShare/review",
        b"https://untrusted.invalid/",
        b"x" * 100000,
        b"\xff",
    ],
)
def test_long_handoff_continuation_invalid_cookie_stays_on_its_artifact(
    shared_app, seeded_app, reader, reader_state, payload, monkeypatch
):
    from app.coordination.factory import coordination

    reader_state["artifact"].update(visibility="instance", instance_audience="everyone", owner_user_id=ADMIN)
    path = f"/p/{SHARE}/v/1?" + urlencode({"space_q": "🌍" * 200})
    with monkeypatch.context() as guard:
        guard.setattr(
            coordination(), "kv_set", lambda *args, **kwargs: pytest.fail("a sign-in challenge wrote KV state")
        )
        challenge = reader.get(path, headers=HTML)
    assert challenge.status_code == 401
    assert all(len(header) < 4096 for header in challenge.headers.get_list("set-cookie"))
    cookie = "z." + base64.urlsafe_b64encode(zlib.compress(payload)).decode("ascii").rstrip("=")
    reader.cookies.set(HANDOFF_RETURN_COOKIE, cookie, domain=HOST)
    assert _mint_and_redeem(shared_app, seeded_app, reader) == f"/p/{SHARE}"


def test_compressed_continuation_is_bounded_and_rejects_malformed_streams():
    from app.artifacts.reader_auth import decode_return_cookie, encode_return_cookie

    query = urlencode(
        {
            "q": "".join(chr(0x10000 + i) for i in range(200)),
            "space_q": "".join(chr(0x1F300 + i) for i in range(200)),
        }
    )
    destination = f"/p/{SHARE}/v/1?space=parent-share&{query}"
    encoded = encode_return_cookie(destination, SHARE)
    assert encoded is not None and len(encoded) <= 3500
    assert decode_return_cookie(encoded, SHARE) == destination
    stream = zlib.compress(destination.encode("ascii"))
    for malformed in (
        "z.!",
        "z." + "A" * 3500,
        "z." + base64.urlsafe_b64encode(stream[:-1]).decode("ascii"),
        "z." + base64.urlsafe_b64encode(stream + b"trailing").decode("ascii"),
    ):
        assert decode_return_cookie(malformed, SHARE) is None
    random_query = "".join(Random(23).choices(ascii_letters + digits, k=8000))
    assert encode_return_cookie(f"/p/{SHARE}?q={random_query}", SHARE) is None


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
        "/p/sharE1?q=" + "a" * 8192,
    ],
)
def test_the_return_path_is_refused_unless_it_stays_in_this_artifact(value):
    assert safe_return_path(value, SHARE) is None


def test_sign_in_returns_to_the_linked_passage(shared_app, seeded_app, reader, reader_state):
    from urllib.parse import quote

    reader_state["artifact"].update(visibility="instance", instance_audience="everyone", owner_user_id=ADMIN)
    assert reader.get(f"/p/{SHARE}/v/1", headers=HTML).status_code == 401
    fragment = "agnes-passage=" + quote('{"exact":"Revenue grew","prefix":"","suffix":""}', safe="")
    reader.cookies.set("__Host-pub_hs_passage", quote(f"{SHARE}|{fragment}", safe=""), domain=HOST)
    assert _mint_and_redeem(shared_app, seeded_app, reader) == f"/p/{SHARE}/v/1#{fragment}"
    assert "__Host-pub_hs_passage" not in reader.cookies
