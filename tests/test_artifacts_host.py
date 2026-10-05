"""The artifacts-host middleware and the ``/_pub`` reachability rule.

Two properties, and they are the foundation everything else in the reader
rests on: a request on ``artifacts.host`` is tagged and rewritten, and the
internal prefix is NOT a second door into the reader from the main origin.
"""

from __future__ import annotations

import asyncio

from pathlib import Path

import pytest

from app.artifacts.host_middleware import INTERNAL_PREFIX, ArtifactsHostMiddleware
from tests.artifacts import reader_fixtures as _fx

# Re-exported by ASSIGNMENT, not by `from … import`: pytest finds a fixture as
# a module attribute either way, and an imported name that a test then takes
# as a parameter is what ruff reports as F811. Same shape in every
# reader-host test file.
HOST = _fx.HOST
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client
main_client = _fx.main_client


def _run(mw, scope):
    seen: dict = {}

    async def inner(inner_scope, receive, send):
        seen.update(inner_scope)

    mw.app = inner
    asyncio.run(mw(scope, None, None))
    return seen


def _scope(path: str, host: bytes, kind: str = "http") -> dict:
    return {"type": kind, "path": path, "headers": [(b"host", host)]}


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"enabled": True, "host": HOST},
    )


def test_host_match_rewrites_path(configured):
    mw = ArtifactsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", f"{HOST}:443".encode()))
    assert seen["path"] == f"{INTERNAL_PREFIX}/p/abc"
    assert seen["agnes_artifacts_host"] is True
    # The visitor's own path is preserved: the rewrite is not reversible
    # downstream (an artifact route could itself start with /_pub).
    assert seen["agnes_artifacts_original_path"] == "/p/abc"


def test_host_match_is_case_and_dot_insensitive(configured):
    mw = ArtifactsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", f"{HOST.upper()}.:8443".encode()))
    assert seen["path"] == f"{INTERNAL_PREFIX}/p/abc"


def test_other_host_passes_through_untouched(configured):
    mw = ArtifactsHostMiddleware(None)
    seen = _run(mw, _scope("/admin", b"agnes.example.com"))
    assert seen["path"] == "/admin"
    assert "agnes_artifacts_host" not in seen


def test_unconfigured_host_is_inert(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": False, "host": ""})
    mw = ArtifactsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", f"{HOST}:443".encode()))
    assert seen["path"] == "/p/abc"
    assert "agnes_artifacts_host" not in seen


def test_websocket_scope_is_rewritten_too(configured):
    """The reader has no WebSocket routes today, and the tag still has to be
    set: a future one must not become reachable on the main origin just
    because this middleware skipped its scope type."""
    mw = ArtifactsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", HOST.encode(), kind="websocket"))
    assert seen["path"] == f"{INTERNAL_PREFIX}/p/abc"
    assert seen["agnes_artifacts_host"] is True


def test_internal_prefix_on_main_host_is_404(main_client):
    """Typing the internal prefix on the main origin reaches nothing.

    Every reader route depends on ``_require_host_scope``, which only the
    middleware can satisfy — so this holds for the whole prefix, not just the
    paths this test names.
    """
    for path in (
        "/_pub/p/sharE1",
        "/_pub/p/sharE1/raw",
        "/_pub/context",
        "/_pub/health",
        "/_pub/_static/menu.css",
        "/_pub/favicon.ico",
        "/_pub/_handoff?c=x",
    ):
        assert main_client.get(path).status_code == 404, path


def test_reader_host_serves_the_artifact(reader_client):
    response = reader_client.get("/p/sharE1")
    assert response.status_code == 200
    assert b"Hello world" in response.content


def test_reader_host_answers_404_for_an_existing_share_once_the_switch_is_off(reader_client, artifacts_on):
    assert reader_client.get("/p/sharE1").status_code == 200

    artifacts_on["enabled"] = False
    for path in ("/p/sharE1", "/p/sharE1/raw", "/p/sharE1/meta", "/p/sharE1/versions", "/context", "/favicon.ico"):
        assert reader_client.get(path).status_code == 404, path
    posted = reader_client.post("/p/sharE1/comments", json={"body": "hi"}, headers={"origin": f"https://{HOST}"})
    assert posted.status_code == 404

    artifacts_on["enabled"] = True
    assert reader_client.get("/p/sharE1").status_code == 200


def test_reader_host_health_stays_up_while_the_switch_is_off(reader_client, artifacts_on):
    artifacts_on["enabled"] = False
    assert reader_client.get("/health").status_code == 200


def test_reader_host_disabled_answer_is_the_readers_own_error_page(reader_client, artifacts_on):
    artifacts_on["enabled"] = False
    response = reader_client.get("/p/sharE1", headers={"accept": "text/html"})
    assert response.status_code == 404
    assert "content-security-policy" in response.headers


def test_reader_host_serves_the_instance_favicon(reader_client, monkeypatch):
    monkeypatch.delenv("AGNES_INSTANCE_FAVICON", raising=False)
    response = reader_client.get("/favicon.ico")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    orb = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "img" / "agnes-orb.png"
    assert response.content == orb.read_bytes()
    assert response.headers["cache-control"] == "public, max-age=300"


def test_reader_host_favicon_follows_an_external_instance_favicon(reader_client, monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_FAVICON", "https://cdn.example.com/icon.png")
    response = reader_client.get("/favicon.ico", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "https://cdn.example.com/icon.png"


def test_reader_host_favicon_never_leaves_the_static_root(reader_client, monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_FAVICON", "../../main.py")
    response = reader_client.get("/favicon.ico")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"


def test_served_document_carries_an_inline_favicon(reader_client, monkeypatch):
    monkeypatch.delenv("AGNES_INSTANCE_FAVICON", raising=False)
    body = reader_client.get("/p/sharE1").content
    assert b'<link rel="icon" href="data:image/png;base64,' in body
    assert body.index(b'rel="icon"') < body.index(b"Hello world")


def test_inline_favicon_uses_a_data_uri_instance_favicon(monkeypatch):
    from app.artifacts import pages

    monkeypatch.setenv("AGNES_INSTANCE_FAVICON", "data:image/svg+xml;base64,PHN2Zy8+")
    assert pages.favicon_link() == '<link rel="icon" href="data:image/svg+xml;base64,PHN2Zy8+">\n'


def test_inline_favicon_falls_back_to_the_small_orb_for_an_external_url(monkeypatch):
    from app.artifacts import pages

    monkeypatch.setenv("AGNES_INSTANCE_FAVICON", "https://cdn.example.com/icon.png")
    link = pages.favicon_link()
    assert link.startswith('<link rel="icon" href="data:image/png;base64,')
    assert "cdn.example.com" not in link


def test_served_pages_inline_a_configured_static_favicon(reader_client, monkeypatch):
    import base64

    static = Path(__file__).resolve().parent.parent / "app" / "web" / "static"
    icon = static / "favicon.svg"
    monkeypatch.setenv("AGNES_INSTANCE_FAVICON", "favicon.svg")
    expected = b"data:image/svg+xml;base64," + base64.b64encode(icon.read_bytes())
    assert expected in reader_client.get("/p/sharE1").content
    review = reader_client.get("/p/sharE1/review")
    assert review.status_code == 200
    assert expected in review.content


def test_oversized_configured_favicon_falls_back_to_the_small_orb(monkeypatch):
    from app.artifacts import pages

    static = Path(__file__).resolve().parent.parent / "app" / "web" / "static"
    big = next(p for p in sorted((static / "img").glob("*.png")) if p.stat().st_size > 16 * 1024)
    monkeypatch.setenv("AGNES_INSTANCE_FAVICON", f"img/{big.name}")
    orb = (static / "img" / "agnes-orb-32.png").read_bytes()
    import base64

    assert base64.b64encode(orb).decode() in pages.favicon_link()


def test_reader_host_does_not_serve_the_main_dashboard(reader_client):
    """Only the reader router answers on this host; everything else is 404.

    That is what makes "no main-origin session lives here" enforceable: the
    login flow and the API are not reachable to put one there.
    """
    assert reader_client.get("/admin").status_code == 404
    assert reader_client.get("/api/artifacts").status_code == 404


def test_every_reader_route_is_gated_by_the_host_scope(shared_app):
    """A new reader route cannot forget the gate.

    Checked over the router's own dependency list rather than by calling each
    route: a route that omitted ``_require_host_scope`` would be reachable on
    the main origin, which is the one mistake this file exists to prevent.
    """
    from app.api.artifacts_reader import _require_host_scope, router

    missing = []
    for route in router.routes:
        dependencies = [getattr(d, "dependency", None) for d in getattr(route, "dependencies", [])]
        if _require_host_scope not in dependencies:
            missing.append(f"{sorted(route.methods or set())} {route.path}")
    assert not missing, (
        "reader routes missing Depends(_require_host_scope) — they would answer on the main origin: " + str(missing)
    )


# -- the status bar (design spec §2, route/injection matrix) ---------------

SHARE = "sharE1"


class _FakeUsers:
    """Just enough of ``users_repo()`` for the owner name/email lookup."""

    def __init__(self, row: dict | None) -> None:
        self.row = row

    def get_by_id(self, user_id: str) -> dict | None:
        return self.row


def test_status_bar_tag_on_the_route_matrix(reader_client, reader_state, monkeypatch):
    """Spec §2's route matrix: the status-bar script rides every route the
    presenter does, and stays off the byte-exact ones and the embed."""
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"id": "owner-1", "name": "Ada Lovelace", "email": "ada@example.com"}),
    )
    for path in (f"/p/{SHARE}", f"/p/{SHARE}/v/1", f"/p/{SHARE}/review/frame"):
        body = reader_client.get(path).content
        assert b'src="/_static/status-bar.js"' in body, path

    for path in (f"/p/{SHARE}/raw", f"/p/{SHARE}/v/1?raw=1"):
        body = reader_client.get(path).content
        assert b"status-bar.js" not in body, path

    embed = reader_client.get(f"/p/{SHARE}/v/1/embed").content
    assert b"status-bar.js" not in embed

    # The route matrix (design spec §2/§8.4): the review frame is still no
    # data route -- `_status_tail` rides it, `_data_tail` never does.
    review_body = reader_client.get(f"/p/{SHARE}/review/frame").content
    assert b"agnes-artifact.js" not in review_body
    assert b"data-token" not in review_body


def test_status_bar_draft_attrs_name_owner(reader_client, reader_state, monkeypatch):
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"id": "owner-1", "name": "Ada Lovelace", "email": "ada@example.com"}),
    )
    reader_state["artifact"]["status"] = "draft"
    body = reader_client.get(f"/p/{SHARE}").text
    assert 'data-status="draft"' in body
    assert 'data-owner-name="Ada Lovelace"' in body


def test_status_bar_anonymous_gets_no_owner_email_no_finalize(reader_client, reader_state, monkeypatch):
    """No draft "Mark as final" action and no author email beyond what the
    owner already exposes, for an anonymous public-link reader (Review Focus
    item 5)."""
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"id": "owner-1", "name": "Ada Lovelace", "email": "ada@example.com"}),
    )
    body = reader_client.get(f"/p/{SHARE}").text
    assert "data-owner-email" not in body
    assert 'data-may-finalize="0"' in body


def test_status_bar_anonymous_with_a_nameless_owner_never_sees_the_email(reader_client, reader_state, monkeypatch):
    """A user row with no ``name`` used to fall back to ``email`` for
    ``owner_name`` unconditionally, leaking it to an anonymous reader through
    ``data-owner-name`` even though ``data-owner-email`` was correctly
    withheld. The fallback is now signed-in-only, like the attribute itself."""
    monkeypatch.setattr(
        "src.repositories.users_repo",
        lambda: _FakeUsers({"id": "owner-1", "name": None, "email": "ada@example.com"}),
    )
    body = reader_client.get(f"/p/{SHARE}").text
    assert "data-owner-email" not in body
    assert "ada@example.com" not in body
    assert 'data-owner-name="the owner"' in body


def test_status_bar_final_without_expiry_tag_present_but_inert(reader_client, reader_state, monkeypatch):
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers(None))
    reader_state["artifact"]["status"] = "final"
    body = reader_client.get(f"/p/{SHARE}").text
    assert 'src="/_static/status-bar.js"' in body
    assert 'data-status="final"' in body
    assert "data-expires-at" not in body


def test_status_bar_held_attrs_only_for_signed_in_viewer_mode(reader_client, reader_state, monkeypatch):
    """The held bar never appears for an anonymous reader: there is no
    viewer-mode data for one to hold in the first place (Review Focus item 5)."""
    from app.artifacts import reader_auth
    from src.artifacts.secrets import mint_viewer_cookie

    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers(None))
    reader_state["artifact"]["data_mode"] = "viewer"
    hold = {
        "state": "pending",
        "error": "code_review_pending",
        "message": "Live data appears after the automatic security check of this version.",
    }
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *a, **k: hold)

    anon_body = reader_client.get(f"/p/{SHARE}").text
    assert "data-hold-state" not in anon_body

    monkeypatch.setattr(reader_auth, "_viewer_user", lambda request, host: {"id": "reader-1"})
    reader_client.cookies.set("__Host-" + reader_auth.VIEWER_COOKIE, mint_viewer_cookie("reader-1", HOST), domain=HOST)
    signed_body = reader_client.get(f"/p/{SHARE}").text
    assert 'data-hold-state="pending"' in signed_body
    assert "data-hold-message=" in signed_body


def test_status_bar_hold_lookup_never_schedules_a_review(reader_client, reader_state, monkeypatch):
    """Rendering the status tail is part of a document GET, and a GET never
    mutates (PR review round 4): the hold lookup must be the read-only
    variant, so it can never queue a code review."""
    from app.artifacts import reader_auth
    from src.artifacts.secrets import mint_viewer_cookie

    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers(None))
    reader_state["artifact"]["data_mode"] = "viewer"
    calls: list[dict] = []

    def fake_hold(*args, **kwargs) -> dict | None:
        calls.append(kwargs)
        return None  # no hold: the lookup itself is what is asserted

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", fake_hold)
    monkeypatch.setattr(
        "src.artifacts.code_review.request_review", lambda *a, **k: pytest.fail("a document GET queued a review")
    )
    monkeypatch.setattr(reader_auth, "_viewer_user", lambda request, host: {"id": "reader-1"})
    reader_client.cookies.set("__Host-" + reader_auth.VIEWER_COOKIE, mint_viewer_cookie("reader-1", HOST), domain=HOST)
    for path in (f"/p/{SHARE}", f"/p/{SHARE}/v/1"):
        reader_client.get(path)
    assert calls, "the status tail never looked the hold up"
    assert all(kw.get("schedule") is False for kw in calls)


def test_presentation_start_auto_starts_only_on_the_head_route(reader_client, reader_state, monkeypatch):
    """``presentation="start"`` enters presentation mode on load, but only on
    the head route ``/p/{s}`` (PR review round 4): a numbered version link
    ``/v/{n}`` is read as a document, with the menu item and ``#present``
    still available; ``off`` stays ``off`` everywhere."""
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers(None))
    import re

    def present_mode(body: str) -> str:
        # Only present.js acts on "start"; the reader menu reads just "off".
        match = re.search(r'src="/_static/present\.js"[^>]*data-presentation="([a-z]+)"', body)
        assert match, "no present.js tag"
        return match.group(1)

    reader_state["artifact"]["presentation"] = "start"
    assert present_mode(reader_client.get(f"/p/{SHARE}").text) == "start"
    assert present_mode(reader_client.get(f"/p/{SHARE}/v/1").text) == "available"

    reader_state["artifact"]["presentation"] = "off"
    assert present_mode(reader_client.get(f"/p/{SHARE}/v/1").text) == "off"


def test_status_bar_static_files_registered():
    from app.api.artifacts_reader import _STATIC_FILES

    assert _STATIC_FILES["status-bar.js"][0] == "artifacts/status-bar.js"
    assert _STATIC_FILES["status-bar.css"][0] == "artifacts/status-bar.css"
