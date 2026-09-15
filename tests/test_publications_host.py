"""The publications-host middleware and the ``/_pub`` reachability rule.

Two properties, and they are the foundation everything else in the reader
rests on: a request on ``publications.host`` is tagged and rewritten, and the
internal prefix is NOT a second door into the reader from the main origin.
"""

from __future__ import annotations

import asyncio

import pytest

from app.publications.host_middleware import INTERNAL_PREFIX, PublicationsHostMiddleware
from tests.publications import reader_fixtures as _fx

# Re-exported by ASSIGNMENT, not by `from … import`: pytest finds a fixture as
# a module attribute either way, and an imported name that a test then takes
# as a parameter is what ruff reports as F811. Same shape in every
# reader-host test file.
HOST = _fx.HOST
publication = _fx.publication
publications_on = _fx.publications_on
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
        "app.instance_config.publications_config",
        lambda: {"enabled": True, "host": HOST},
    )


def test_host_match_rewrites_path(configured):
    mw = PublicationsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", f"{HOST}:443".encode()))
    assert seen["path"] == f"{INTERNAL_PREFIX}/p/abc"
    assert seen["agnes_publications_host"] is True
    # The visitor's own path is preserved: the rewrite is not reversible
    # downstream (a publication route could itself start with /_pub).
    assert seen["agnes_publications_original_path"] == "/p/abc"


def test_host_match_is_case_and_dot_insensitive(configured):
    mw = PublicationsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", f"{HOST.upper()}.:8443".encode()))
    assert seen["path"] == f"{INTERNAL_PREFIX}/p/abc"


def test_other_host_passes_through_untouched(configured):
    mw = PublicationsHostMiddleware(None)
    seen = _run(mw, _scope("/admin", b"agnes.example.com"))
    assert seen["path"] == "/admin"
    assert "agnes_publications_host" not in seen


def test_unconfigured_host_is_inert(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": False, "host": ""})
    mw = PublicationsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", f"{HOST}:443".encode()))
    assert seen["path"] == "/p/abc"
    assert "agnes_publications_host" not in seen


def test_websocket_scope_is_rewritten_too(configured):
    """The reader has no WebSocket routes today, and the tag still has to be
    set: a future one must not become reachable on the main origin just
    because this middleware skipped its scope type."""
    mw = PublicationsHostMiddleware(None)
    seen = _run(mw, _scope("/p/abc", HOST.encode(), kind="websocket"))
    assert seen["path"] == f"{INTERNAL_PREFIX}/p/abc"
    assert seen["agnes_publications_host"] is True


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
        "/_pub/_handoff?c=x",
    ):
        assert main_client.get(path).status_code == 404, path


def test_reader_host_serves_the_publication(reader_client):
    response = reader_client.get("/p/sharE1")
    assert response.status_code == 200
    assert b"Hello world" in response.content


def test_reader_host_does_not_serve_the_main_dashboard(reader_client):
    """Only the reader router answers on this host; everything else is 404.

    That is what makes "no main-origin session lives here" enforceable: the
    login flow and the API are not reachable to put one there.
    """
    assert reader_client.get("/admin").status_code == 404
    assert reader_client.get("/api/publications").status_code == 404


def test_every_reader_route_is_gated_by_the_host_scope(shared_app):
    """A new reader route cannot forget the gate.

    Checked over the router's own dependency list rather than by calling each
    route: a route that omitted ``_require_host_scope`` would be reachable on
    the main origin, which is the one mistake this file exists to prevent.
    """
    from app.api.publications_reader import _require_host_scope, router

    missing = []
    for route in router.routes:
        dependencies = [getattr(d, "dependency", None) for d in getattr(route, "dependencies", [])]
        if _require_host_scope not in dependencies:
            missing.append(f"{sorted(route.methods or set())} {route.path}")
    assert not missing, (
        "reader routes missing Depends(_require_host_scope) — they would answer on the main origin: " + str(missing)
    )
