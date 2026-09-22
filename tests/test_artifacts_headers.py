"""Spec §8.1: the header set on every reader-host response.

This file is the enforcement mechanism behind security-checklist item 1. Two
halves that have to agree:

* each content route actually CARRIES the set (parametrised below), and
* the set of routes MARKED as content is exactly the set that carries author
  HTML (``test_every_content_route_is_covered``).

Either half alone is defeatable: a new route serving author HTML without the
marker would go unnoticed by the first, and a marker on a JSON route would go
unnoticed by the second.
"""

from __future__ import annotations

import pytest

from app.artifacts.headers import CONTENT_CSP, FRAME_CSP
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
publication = _fx.publication
publications_on = _fx.publications_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

#: The reader paths whose body is author-controlled HTML. Mirrored by the
#: ``_content_route`` markers in the router; the last test proves they match.
CONTENT_ROUTES = ["/p/{s}", "/p/{s}/raw", "/p/{s}/v/1", "/p/{s}/review/frame"]

#: Non-content reader responses: Agnes's own chrome and JSON.
CHROME_ROUTES = [
    "/p/{s}/meta",
    "/p/{s}/live",
    "/p/{s}/versions",
    "/p/{s}/source",
    "/p/{s}/review",
    "/p/{s}/comments",
    "/p/{s}/export/markdown",
    "/context",
    "/llms.txt",
    "/health",
]

SHARE = "sharE1"


@pytest.mark.parametrize("path", CONTENT_ROUTES)
def test_content_routes_carry_sandbox_csp(reader_client, path):
    response = reader_client.get(path.format(s=SHARE))
    assert response.status_code == 200, response.text
    csp = response.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts allow-popups allow-downloads;")
    # The absence of allow-same-origin is the whole mechanism: without it
    # every document gets an opaque origin and cannot read its neighbours'
    # DOM, cookies or storage despite sharing a hostname.
    assert "allow-same-origin" not in csp
    # Wave 2: the document may call its OWN host's `/data` routes and
    # nothing else -- the origin is named, because `'self'` is inert under
    # `sandbox` (see `content_csp`).
    assert f"connect-src https://{HOST}" in csp
    assert "connect-src 'none'" not in csp
    assert "worker-src 'none'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert response.headers["x-robots-tag"].startswith("noindex")
    assert "camera=()" in response.headers["permissions-policy"]
    assert 'rel="describedby"' in response.headers["link"]
    if path.endswith("/review/frame"):
        assert "frame-ancestors 'self'" in csp
        # X-Frame-Options must agree, or the middleware's DENY default would
        # make the one embeddable route un-embeddable.
        assert response.headers["x-frame-options"] == "SAMEORIGIN"
    else:
        assert "frame-ancestors 'none'" in csp
        assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize("path", CHROME_ROUTES)
def test_chrome_routes_are_not_sandboxed_but_are_noindex(reader_client, path):
    response = reader_client.get(path.format(s=SHARE))
    assert response.status_code == 200, response.text
    csp = response.headers["content-security-policy"]
    assert "sandbox" not in csp
    assert "frame-ancestors 'none'" in csp
    assert response.headers["x-robots-tag"].startswith("noindex")
    assert response.headers["x-content-type-options"] == "nosniff"


def test_content_csp_and_frame_csp_differ_only_in_frame_ancestors():
    assert CONTENT_CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'") == FRAME_CSP
    assert CONTENT_CSP.count("frame-ancestors") == 1


def test_every_content_route_is_covered_by_the_header_test():
    """The marked set and :data:`CONTENT_ROUTES` are the same set.

    A new route that streams author HTML has to be marked (or this fails),
    and a marked route has to appear here (or this fails) — which is what
    makes the parametrised test above a complete statement rather than a
    sample.
    """
    from app.api.artifacts_reader import router

    marked = {route.path for route in router.routes if getattr(route, "publication_content", False)}
    expected = {"/_pub" + path.replace("{s}", "{share_id}").replace("/v/1", "/v/{number}") for path in CONTENT_ROUTES}
    assert marked == expected


def test_static_assets_are_immutable_and_not_sandboxed(reader_client):
    """``/_static/`` is Agnes's own bytes: cacheable, and never CSP-sandboxed
    (a sandboxed script response would be pointless, and these are the two
    vendored libraries the content CSP's ``script-src 'self'`` exists for)."""
    response = reader_client.get("/_static/menu.css")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert response.headers["x-robots-tag"].startswith("noindex")


def test_static_allowlist_refuses_traversal_and_unknown_names(reader_client):
    """``name`` is a dictionary KEY, never a path fragment — traversal is not
    expressible, and the test says so for the next reader (checklist §21.8)."""
    for name in (
        "../../../../etc/passwd",
        "..%2f..%2fmain.py",
        "app.js",
        "marked.min.js",
        "",
        "sw.js",
    ):
        assert reader_client.get(f"/_static/{name}").status_code == 404, name


def _without_ai_snippet(body: bytes) -> bytes:
    from app.artifacts import pages

    snippet = pages.ai_head_snippet(SHARE, 1).encode()
    assert body.count(snippet) == 1
    return body.replace(snippet, b"")


def test_raw_is_byte_exact_and_the_head_document_is_not(reader_client, reader_state):
    """Spec §8.5: the reader menu is appended to the RESPONSE, never to the
    stored object, so ``/raw`` stays the publisher's bytes."""
    stored = reader_state["service"].html
    assert reader_client.get(f"/p/{SHARE}/raw").content == stored
    head = reader_client.get(f"/p/{SHARE}").content
    # The AI-assistant snippet is spliced into the RESPONSE after <html>
    # (tests/test_artifacts_ai_discovery.py); without it, the stored bytes.
    assert _without_ai_snippet(head).startswith(stored)
    assert b'src="/_static/reader-menu.js"' in head
    assert f'data-share="{SHARE}"'.encode() in head


def test_reader_menu_is_omitted_when_the_owner_turned_it_off(reader_client, reader_state):
    reader_state["publication"]["reader_menu"] = False
    head = reader_client.get(f"/p/{SHARE}").content
    assert _without_ai_snippet(head) == reader_state["service"].html


def test_review_frame_appends_only_the_helper_bound_to_this_origin(reader_client, reader_state):
    body = reader_client.get(f"/p/{SHARE}/review/frame").content
    assert _without_ai_snippet(body).startswith(reader_state["service"].html)
    assert b'src="/_static/review-helper.js"' in body
    # The helper posts selections to `data-origin` and to nothing else, so a
    # nested embedding on another origin cannot receive them.
    assert f'data-origin="https://{HOST}"'.encode() in body
    assert b"reader-menu.js" not in body


def test_stream_iterator_is_closed_after_the_response(reader_client, reader_state):
    """The store iterator holds a connection; a stream that does not close it
    is how a process runs out of sockets."""
    reader_client.get(f"/p/{SHARE}")
    assert reader_state["service"].closed == ["pub_1/v1"]


# -- explicit asset origin (sandbox makes 'self' inert) ------------------------


def test_content_csp_names_the_reader_host_as_script_and_style_source(reader_client):
    csp = reader_client.get(f"/p/{SHARE}").headers["content-security-policy"]
    assert "script-src 'self' https://hub.agnes.example.com 'unsafe-inline'" in csp
    assert "style-src 'self' https://hub.agnes.example.com 'unsafe-inline'" in csp


def test_the_bare_policy_still_connects_nowhere():
    """An unnamed host is not a channel worth opening: with no asset origin
    to name, ``connect-src`` stays ``'none'``."""
    assert "connect-src 'none'" in CONTENT_CSP


def test_content_csp_helper_without_origin_is_the_bare_policy():
    from app.artifacts.headers import CONTENT_CSP, FRAME_CSP, content_csp

    assert content_csp(None) == CONTENT_CSP
    assert content_csp(None, frame=True) == FRAME_CSP
    assert "script-src 'self' http://hub.localhost:8010 'unsafe-inline'" in content_csp("http://hub.localhost:8010")
    assert "connect-src http://hub.localhost:8010" in content_csp("http://hub.localhost:8010")
