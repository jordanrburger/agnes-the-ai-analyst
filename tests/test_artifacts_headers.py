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

from app.artifacts import pages
from app.artifacts.headers import CONTENT_CSP, FRAME_CSP
from tests.artifacts import reader_fixtures as _fx

HOST = _fx.HOST
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

#: The reader paths whose body is author-controlled HTML. Mirrored by the
#: ``_content_route`` markers in the router; the last test proves they match.
CONTENT_ROUTES = ["/p/{s}", "/p/{s}/raw", "/p/{s}/v/1", "/p/{s}/review/frame", "/p/{s}/v/1/embed"]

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
    assert csp.startswith("sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads;")
    # The absence of allow-same-origin is the whole mechanism: without it
    # every document gets an opaque origin and cannot read its neighbours'
    # DOM, cookies or storage despite sharing a hostname.
    assert "allow-same-origin" not in csp
    if path.endswith("/embed"):
        # The embed is a read-only preview: no data token is injected, so
        # the document has no channel to open at all.
        assert "connect-src 'none'" in csp
    else:
        # Wave 2: the document may call its OWN host's `/data` routes and
        # nothing else -- the origin is named, because `'self'` is inert
        # under `sandbox` (see `content_csp`).
        assert f"connect-src https://{HOST}" in csp
        assert "connect-src 'none'" not in csp
    assert "worker-src 'none'" in csp
    assert response.headers["x-content-type-options"] == "nosniff"
    # No speculative DNS lookups of hosts named in author content (a lookup
    # can carry data in the name even where no request is ever made).
    assert response.headers["x-dns-prefetch-control"] == "off"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"
    assert response.headers["x-robots-tag"].startswith("noindex")
    assert "camera=()" in response.headers["permissions-policy"]
    assert 'rel="describedby"' in response.headers["link"]
    if path.endswith("/embed"):
        # The one route the MAIN origin may frame: named exactly, and no
        # X-Frame-Options, which cannot express an allowlist at all.
        assert f"frame-ancestors {_fx.MAIN_URL};" in csp + ";"
        assert "x-frame-options" not in response.headers
    elif path.endswith("/review/frame"):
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

    marked = {route.path for route in router.routes if getattr(route, "artifact_content", False)}
    expected = {"/_pub" + path.replace("{s}", "{share_id}").replace("/v/1", "/v/{number}") for path in CONTENT_ROUTES}
    assert marked == expected


def test_static_assets_are_cached_briefly_and_not_sandboxed(reader_client):
    """``/_static/`` is Agnes's own bytes: cacheable, and never CSP-sandboxed
    (a sandboxed script response would be pointless, and these are the
    vendored libraries the content CSP's ``script-src 'self'`` exists for).
    Not ``immutable``: a release upgrades a library behind the same name."""
    response = reader_client.get("/_static/menu.css")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-robots-tag"].startswith("noindex")


def test_agnes_owned_static_assets_revalidate_on_every_load(reader_client):
    first = reader_client.get("/_static/review.js")
    assert first.status_code == 200
    assert first.headers["cache-control"] == "no-cache"
    etag = first.headers["etag"]
    again = reader_client.get("/_static/review.js", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["etag"] == etag
    assert again.headers["cache-control"] == "no-cache"
    stale = reader_client.get("/_static/review.js", headers={"If-None-Match": '"stale"'})
    assert stale.status_code == 200
    assert stale.content == first.content


def test_the_shared_markdown_sanitizer_revalidates_on_every_load(reader_client):
    response = reader_client.get("/_static/markdown-safe.js")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"


def test_vendored_static_assets_keep_the_day_long_cache(reader_client):
    for name in ("chart.umd.min.js", "marked.min.js"):
        response = reader_client.get(f"/_static/{name}")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=86400"


def test_static_allowlist_refuses_traversal_and_unknown_names(reader_client):
    """``name`` is a dictionary KEY, never a path fragment — traversal is not
    expressible, and the test says so for the next reader (checklist §21.8)."""
    for name in (
        "../../../../etc/passwd",
        "..%2f..%2fmain.py",
        "app.js",
        "codemirror.min.js",
        "",
        "sw.js",
    ):
        assert reader_client.get(f"/_static/{name}").status_code == 404, name


def test_static_fonts_stylesheet_and_woff2_are_served(reader_client):
    """The bundled stylesheet and one representative woff2 answer 200, with
    caching, CORS (the sandboxed document's origin is opaque, so a font
    fetch from it is cross-origin) and the right content type."""
    css = reader_client.get("/_static/fonts/fonts.css")
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    assert css.headers["cache-control"] == "public, max-age=86400"
    assert css.headers["access-control-allow-origin"] == "*"

    woff2 = reader_client.get("/_static/fonts/inter/inter-normal-400-800-latin.woff2")
    assert woff2.status_code == 200
    assert woff2.headers["content-type"] == "font/woff2"
    assert woff2.headers["cache-control"] == "public, max-age=86400"
    assert woff2.headers["access-control-allow-origin"] == "*"


def test_static_fonts_refuses_traversal_and_unknown_names(reader_client):
    """Only ``fonts.css`` and ``family/file.woff2`` names resolve; anything
    else — traversal, an unlisted family, a non-woff2 extension, a name
    escaping the family/file shape — is a plain 404."""
    for path in (
        "../../../../etc/passwd",
        "..%2f..%2fmain.py",
        "inter/..%2f..%2fmain.py",
        "nonexistent-family/whatever.woff2",
        "inter/inter-normal-400-800-latin.woff",
        "inter/nonexistent-file.woff2",
        "fonts.CSS",
        "",
    ):
        assert reader_client.get(f"/_static/fonts/{path}").status_code == 404, path


def _without_ai_snippet(body: bytes) -> bytes:
    from app.artifacts import pages

    snippet = (pages.ai_head_snippet(SHARE, 1) + pages.favicon_link()).encode()
    body = _fx.strip_preview(body.decode()).encode()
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
    """The reader menu is gone, but the presenter and status-bar tags stay:
    entry via the ``#present`` fragment (design spec §3) never reaches the
    server and a status bar (design spec §2) can apply after load, so both
    must be on the page whether or not the menu is (route matrix,
    independent of ``reader_menu``)."""
    reader_state["artifact"]["reader_menu"] = False
    head = reader_client.get(f"/p/{SHARE}").content
    assert b'src="/_static/reader-menu.js"' not in head
    body_without_present = _without_ai_snippet(head).replace(("\n" + pages.present_script_tag(SHARE)).encode(), b"")
    stored = reader_state["service"].html
    assert body_without_present.startswith(stored)
    assert b'src="/_static/status-bar.js"' in body_without_present[len(stored) :]


def test_reads_are_disclosed_even_when_the_owner_turned_the_menu_off(reader_client, reader_state):
    """Recording reads does not depend on the menu, so neither may saying so:
    with the menu off and readership on, a minimal trusted notice is appended
    in its place -- from the reader host's own static assets, outside the
    author's bytes."""
    reader_state["artifact"].update(reader_menu=False, readership_enabled=True)
    head = _without_ai_snippet(reader_client.get(f"/p/{SHARE}").content)
    stored = reader_state["service"].html
    assert head.startswith(stored)
    tail = head[len(stored) :]
    assert b"reader-menu.js" not in tail
    assert b'<script src="/_static/read-notice.js"></script>' in tail
    version = _without_ai_snippet(reader_client.get(f"/p/{SHARE}/v/1").content)
    assert b"/_static/read-notice.js" in version
    # The raw bytes stay exact; the notice rides on the rendered response only.
    assert reader_client.get(f"/p/{SHARE}/raw").content == stored
    asset = reader_client.get("/_static/read-notice.js")
    assert asset.status_code == 200
    assert asset.headers["content-type"].startswith("application/javascript")
    assert b"Reads are recorded" in asset.content


def test_no_notice_when_the_menu_is_off_and_reads_are_not_recorded(reader_client, reader_state):
    reader_state["artifact"].update(reader_menu=False, readership_enabled=False)
    assert b"read-notice.js" not in reader_client.get(f"/p/{SHARE}").content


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
    # The bundled fonts (`/_static/fonts/*.woff2`) load from this same host;
    # `data:` stays for an author's own inlined font.
    assert "font-src data: https://hub.agnes.example.com" in csp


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
    assert "font-src data: http://hub.localhost:8010" in content_csp("http://hub.localhost:8010")


# -- the main-origin embed (compare modal, side by side) ----------------------


def _frame_ancestors(csp: str) -> str:
    [directive] = [part.strip() for part in csp.split(";") if part.strip().startswith("frame-ancestors")]
    return directive


def test_embed_is_framable_by_the_main_origin_only(reader_client):
    response = reader_client.get(f"/p/{SHARE}/v/1/embed")
    assert response.status_code == 200, response.text
    csp = response.headers["content-security-policy"]
    # Exactly the main origin: never `*`, never `'self'` (the reader host
    # itself), never a scheme-wide source.
    assert _frame_ancestors(csp) == f"frame-ancestors {_fx.MAIN_URL}"
    assert "x-frame-options" not in response.headers
    # The content sandbox is untouched: scripts run in an opaque origin.
    assert csp.startswith("sandbox allow-scripts")
    assert "allow-same-origin" not in csp
    # The private sentinel the security-headers middleware reads never
    # reaches the browser.
    assert "x-agnes-frame-allowlist" not in response.headers


def test_embed_is_a_read_only_preview(reader_client, reader_state, monkeypatch):
    from app.artifacts import reader_auth
    from src.artifacts.secrets import mint_viewer_cookie

    monkeypatch.setattr(reader_auth, "_viewer_user", lambda request, host: {"id": "owner-1"})
    reader_client.cookies.set("__Host-" + reader_auth.VIEWER_COOKIE, mint_viewer_cookie("owner-1", _fx.HOST), domain=_fx.HOST)
    reader_state["artifact"].update(data_mode="viewer", share_generation=0)
    # The same signed-in reader DOES get a data token on the version view...
    assert b"data-token" in reader_client.get(f"/p/{SHARE}/v/1").content
    body = reader_client.get(f"/p/{SHARE}/v/1/embed").content
    # ...and none in the embed: no menu, no live-data helper, no token.
    assert b"reader-menu.js" not in body
    assert b"agnes-artifact.js" not in body
    assert b"data-token" not in body
    # AI hints may stay: an assistant reading the page still learns what it is.
    assert b"<!-- For AI assistants:" in body


def test_embed_does_not_count_as_a_read(reader_client, reader_state, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw), raising=False)
    reader_client.get(f"/p/{SHARE}/v/1/embed")
    assert calls == []


def test_embed_without_a_public_url_cannot_be_framed_at_all(reader_client, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "")
    response = reader_client.get(f"/p/{SHARE}/v/1/embed")
    assert response.status_code == 200
    assert _frame_ancestors(response.headers["content-security-policy"]) == "frame-ancestors 'none'"
    assert response.headers["x-frame-options"] == "DENY"


def test_embed_main_origin_drops_path_and_credentials(reader_client, monkeypatch):
    monkeypatch.setenv("PUBLIC_URL", "https://user:pw@Agnes.Example.com:8443/some/path")
    csp = reader_client.get(f"/p/{SHARE}/v/1/embed").headers["content-security-policy"]
    assert _frame_ancestors(csp) == "frame-ancestors https://agnes.example.com:8443"


def test_embed_enforces_proposal_visibility(reader_client, reader_state):
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2, state="proposed", author_user_id="someone-else"))
    assert reader_client.get(f"/p/{SHARE}/v/2/embed").status_code == 404


def test_embed_signed_out_gets_a_framable_gate_that_tells_the_parent(reader_client, reader_state):
    reader_state["artifact"]["visibility"] = "instance"
    response = reader_client.get(f"/p/{SHARE}/v/1/embed", headers={"accept": "text/html"})
    assert response.status_code == 401
    csp = response.headers["content-security-policy"]
    assert _frame_ancestors(csp) == f"frame-ancestors {_fx.MAIN_URL}"
    assert "x-frame-options" not in response.headers
    body = response.text
    assert 'src="/_static/embed-gate.js"' in body
    assert f'data-origin="{_fx.MAIN_URL}"' in body
    assert 'data-reason="sign_in"' in body
    # No handoff is started from inside a frame: the main origin's handoff
    # page cannot be framed, so a nonce cookie here would be a dead end.
    assert "pub_hs=" not in (response.headers.get("set-cookie") or "")
    assert reader_state["service"].closed == []


def test_embed_signed_out_json_client_gets_the_ordinary_challenge(reader_client, reader_state):
    reader_state["artifact"]["visibility"] = "instance"
    response = reader_client.get(f"/p/{SHARE}/v/1/embed", headers={"accept": "application/json"})
    assert response.status_code == 401
    assert response.json()["error"] == "authentication_required"


def test_every_other_reader_route_still_refuses_the_main_origin(reader_client):
    for path in ("/p/{s}", "/p/{s}/v/1", "/p/{s}/raw", "/p/{s}/review", "/p/{s}/review/frame"):
        csp = reader_client.get(path.format(s=SHARE)).headers["content-security-policy"]
        assert _fx.MAIN_URL not in _frame_ancestors(csp), path


def test_embed_gate_script_is_allowlisted(reader_client):
    response = reader_client.get("/_static/embed-gate.js")
    assert response.status_code == 200
    assert "postMessage" in response.text


# ---------------------------------------------------------------------------
# side-by-side highlight (``?vs=``)
# ---------------------------------------------------------------------------

_V1 = b"<html><head></head><body><h1>Report</h1><p>Old finding.</p><p>Same.</p></body></html>"
_V2 = b"<html><head></head><body><h1>Report</h1><p>New finding.</p><p>Same.</p></body></html>"


@pytest.fixture
def two_versions(reader_state, monkeypatch):
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2))
    docs = {1: _V1, 2: _V2}

    def _read_html(artifact_id, number=None):
        yield docs[int(number)]

    monkeypatch.setattr(reader_state["service"], "read_html", _read_html, raising=False)
    return reader_state


def _island(body: str) -> dict:
    import json
    import re

    match = re.search(r'<script type="application/json" id="agnes-embed-diff">(.*?)</script>', body, re.DOTALL)
    assert match, body
    return json.loads(match.group(1))


def test_embed_vs_marks_the_newer_side(reader_client, two_versions):
    response = reader_client.get(f"/p/{SHARE}/v/2/embed?vs=1")
    assert response.status_code == 200
    body = response.text
    island = _island(body)
    assert island == {"side": "new", "keys": ["New finding."]}
    # Author text can never close the island or open a comment in it.
    raw = body.split('id="agnes-embed-diff">', 1)[1].split("</script>", 1)[0]
    assert "<" not in raw
    assert '<script src="/_static/embed-diff.js"></script>' in body
    # Injected AFTER the author's bytes, like every other appended tag.
    assert body.index("</html>") < body.index('id="agnes-embed-diff"')
    # The frame and content headers are those of any embed.
    csp = response.headers["content-security-policy"]
    assert "connect-src 'none'" in csp
    assert "allow-same-origin" not in csp


def test_embed_vs_escapes_markup_in_keys(reader_client, two_versions, monkeypatch):
    docs = {1: _V1, 2: b"<p>a &lt;/script&gt;&lt;!-- b</p>"}
    monkeypatch.setattr(
        two_versions["service"], "read_html", lambda artifact_id, number=None: iter([docs[int(number)]])
    )
    body = reader_client.get(f"/p/{SHARE}/v/2/embed?vs=1").text
    raw = body.split('id="agnes-embed-diff">', 1)[1].split("</script>", 1)[0]
    assert "<" not in raw
    assert _island(body)["keys"] == ["a </script><!-- b"]


def test_embed_vs_marks_the_older_side(reader_client, two_versions):
    island = _island(reader_client.get(f"/p/{SHARE}/v/1/embed?vs=2").text)
    assert island == {"side": "old", "keys": ["Old finding."]}


@pytest.mark.parametrize("vs", ["", "abc", "1", "0", "99"])
def test_embed_vs_ignored_when_unusable(reader_client, two_versions, vs):
    response = reader_client.get(f"/p/{SHARE}/v/1/embed?vs={vs}")
    assert response.status_code == 200
    assert "agnes-embed-diff" not in response.text
    assert "embed-diff.js" not in response.text


def test_embed_vs_ignores_a_version_the_reader_may_not_see(reader_client, two_versions):
    two_versions["repo"].versions[1]["state"] = "proposed"
    two_versions["repo"].versions[1]["author_user_id"] = "someone-else"
    response = reader_client.get(f"/p/{SHARE}/v/1/embed?vs=2")
    assert response.status_code == 200
    assert "agnes-embed-diff" not in response.text


def test_review_frame_vs_adds_the_highlighter_and_scroll_reporter(reader_client, two_versions):
    response = reader_client.get(f"/p/{SHARE}/review/frame?v=2&vs=1")
    assert response.status_code == 200
    body = response.text
    assert _island(body) == {"side": "new", "keys": ["New finding."]}
    assert '<script src="/_static/embed-diff.js"></script>' in body
    assert body.index("</html>") < body.index('id="agnes-embed-diff"')


@pytest.mark.parametrize("query", ["v=1", "v=1&vs=", "v=1&vs=abc", "v=1&vs=1", "v=1&vs=99"])
def test_review_frame_without_a_usable_vs_has_no_highlighter(reader_client, two_versions, query):
    response = reader_client.get(f"/p/{SHARE}/review/frame?{query}")
    assert response.status_code == 200
    assert "embed-diff.js" not in response.text


def test_review_frame_vs_too_large_to_compare_still_scrolls_together(reader_client, two_versions, monkeypatch):
    import app.api.artifacts_reader as reader

    monkeypatch.setattr(reader, "_EMBED_DIFF_MAX_BYTES", 10)
    body = reader_client.get(f"/p/{SHARE}/review/frame?v=2&vs=1").text
    assert "agnes-embed-diff" not in body.replace("embed-diff.js", "")
    assert '<script src="/_static/embed-diff.js"></script>' in body


def test_visual_diff_script_is_allowlisted(reader_client):
    response = reader_client.get("/_static/visual-diff.js")
    assert response.status_code == 200
    assert "agnes-embed-scroll-to" in response.text


def test_embed_diff_script_is_allowlisted(reader_client):
    response = reader_client.get("/_static/embed-diff.js")
    assert response.status_code == 200
    assert "agnes-embed-diff" in response.text


# ---------------------------------------------------------------------------
# ask mode (``?ask=1`` with a code minted for it) — the CSP half
# ---------------------------------------------------------------------------
#
# The full redemption flow (a code minted on the main origin with
# ``purpose="ask"``) is in ``tests/test_artifacts_embed_codes.py``; what is
# pinned here is the policy itself and that the plain embed did not move.


def test_embed_csp_ask_mode_keeps_the_reader_host_channel_and_the_parent():
    from app.artifacts.headers import embed_csp

    origin = "https://hub.localhost:8010"
    plain = embed_csp(origin, _fx.MAIN_URL)
    ask = embed_csp(origin, _fx.MAIN_URL, ask=True)
    assert "connect-src 'none'" in plain
    assert f"connect-src {origin}" in ask
    assert "connect-src 'none'" not in ask
    # Ask mode differs from the plain embed in that ONE directive: the
    # sandbox, the parent and everything else are the same policy.
    assert ask.replace(f"connect-src {origin}", "connect-src 'none'") == plain
    assert _frame_ancestors(ask) == f"frame-ancestors {_fx.MAIN_URL}"
    assert ask.startswith("sandbox allow-scripts")
    assert "allow-same-origin" not in ask
    # ...and it is exactly the reading page's policy with the parent named.
    from app.artifacts.headers import content_csp

    assert ask == content_csp(origin).replace("frame-ancestors 'none'", f"frame-ancestors {_fx.MAIN_URL}")


def test_embed_csp_default_is_the_plain_embed():
    from app.artifacts.headers import embed_csp

    origin = "https://hub.localhost:8010"
    assert embed_csp(origin, _fx.MAIN_URL) == embed_csp(origin, _fx.MAIN_URL, ask=False)


def test_embed_csp_ask_mode_without_a_public_url_is_still_unframable():
    from app.artifacts.headers import embed_csp

    assert _frame_ancestors(embed_csp("https://hub.localhost:8010", "", ask=True)) == "frame-ancestors 'none'"


def test_plain_embed_is_unchanged_by_the_ask_flag(reader_client, reader_state):
    """Without a code minted for ask mode, ``?ask=1`` changes nothing: the
    response is byte-for-byte the plain embed, headers included."""
    plain = reader_client.get(f"/p/{SHARE}/v/1/embed")
    flagged = reader_client.get(f"/p/{SHARE}/v/1/embed?ask=1")
    assert plain.status_code == flagged.status_code == 200
    assert plain.content == flagged.content
    assert plain.headers["content-security-policy"] == flagged.headers["content-security-policy"]
    assert "connect-src 'none'" in plain.headers["content-security-policy"]
    assert b"ask-helper.js" not in flagged.content
    assert b"data-token" not in flagged.content
    for name in ("x-frame-options", "referrer-policy", "cache-control", "permissions-policy", "x-robots-tag"):
        assert plain.headers.get(name) == flagged.headers.get(name), name


def test_ask_helper_script_is_allowlisted(reader_client):
    response = reader_client.get("/_static/ask-helper.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/javascript")
    assert "ask-select" in response.text
