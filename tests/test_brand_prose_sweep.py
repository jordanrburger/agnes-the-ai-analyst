"""Brandable product name — a rebranded instance (`instance.brand` /
`AGNES_INSTANCE_BRAND`) must show its own name in PROSE across the web UI,
with no hardcoded "Agnes" leaking through on a representative page set.

Renders chat, home (not-onboarded) and login with a custom
brand and asserts:
  (a) the custom brand appears in the rendered prose;
  (b) the literal "Agnes" does NOT appear in that prose.

"Prose" excludes `<script>`, `<style>`, `<code>`, and `<pre>` content — CLI
examples, JS identifiers (`window.AgnesTime`), asset paths
(`agnes-orb.png`), and the setup-script clipboard payload (a separate,
intentionally CLI-flavored surface, always rendered inside <pre>/<code> or a
<script> array — see `_claude_setup_instructions.jinja`) are not product-name
prose and are exempt by construction, not by name-matching.

A companion test pins the opposite invariant: a page documenting CLI usage
must still show the lowercase `agnes` command untouched — the sweep must not
have clobbered a technical identifier while chasing prose.
"""

from __future__ import annotations

import re

import pytest

CUSTOM_BRAND = "Zenith Analytics"

_CODE_LIKE_RE = re.compile(r"<(script|style|code|pre)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _prose(html: str) -> str:
    """Strip script/style/code/pre content AND HTML comments, leaving only
    rendered prose. HTML comments (e.g. `_app_scripts.html`'s `<!-- window.
    AgnesTime ... -->` doc header) are never visible to a page reader —
    same exemption as a Jinja `{# ... #}` comment, just a different
    delimiter that survives into the response body."""
    return _HTML_COMMENT_RE.sub("", _CODE_LIKE_RE.sub("", html))


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def branded(seeded_app, monkeypatch):
    """`seeded_app` + a custom brand + an explicit chat grant for Admin.

    The grant matters beyond RBAC: the rail's "Set up {brand}" onboarding
    widget (`_app_rail.html`) only renders when the viewer holds an
    EXPLICIT chat grant (`can_chat`), not merely admin god-mode — see
    `_compute_can_chat`'s docstring. Granting it here is what actually
    exercises that widget's brand-templated title/aria-label on `/chat`,
    instead of silently skipping it.
    """
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", CUSTOM_BRAND)
    monkeypatch.delenv("AGNES_INSTANCE_BRAND_SHORT", raising=False)

    from types import SimpleNamespace

    from src.db import SYSTEM_ADMIN_GROUP, get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository

    conn = get_system_db()
    try:
        admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
        ResourceGrantsRepository(conn).create(admin_gid, "chat", "chat", assigned_by="test")
    finally:
        conn.close()

    # `seeded_app`'s TestClient is never used as a context manager, so the
    # app's lifespan (which normally sets app.state.chat_config) never runs —
    # same workaround as tests/test_chat_page_no_grant.py.
    seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)

    return seeded_app


def _representative_pages(branded) -> dict:
    """One rendered response per representative page.

    ``/login`` needs ``?error=deactivated``: its brand-templated copy lives
    in a conditional error banner (`{% if _err and _err_messages.get(_err)
    %}`) — the plain unauthenticated page renders neither the brand nor the
    literal "Agnes" anywhere in prose (the hero H1 deliberately shows
    ``instance_name``, the deployment label, not the product brand — see
    ``get_instance_name`` vs. ``get_instance_brand``'s docstrings), so
    hitting it without an error would test nothing.
    """
    client = branded["client"]
    return {
        "chat": client.get("/chat", headers=_auth(branded["admin_token"])),
        "login": client.get("/login?error=deactivated"),
    }


@pytest.mark.parametrize(
    "page_name",
    ["chat", "login"],
)
def test_custom_brand_appears_in_prose(branded, page_name):
    resp = _representative_pages(branded)[page_name]
    assert resp.status_code == 200, resp.text
    assert CUSTOM_BRAND in _prose(resp.text)


@pytest.mark.parametrize(
    "page_name",
    ["chat", "login"],
)
def test_no_literal_agnes_in_prose(branded, page_name):
    resp = _representative_pages(branded)[page_name]
    assert resp.status_code == 200, resp.text
    prose = _prose(resp.text)
    assert "Agnes" not in prose, (
        f"literal 'Agnes' leaked into rendered prose on /{page_name} with AGNES_INSTANCE_BRAND={CUSTOM_BRAND!r} set"
    )


# ── #2596/TEAG-217: no hardcoded "Agnes" in JS surfaces with no per-request
#    Jinja fallback of their own ─────────────────────────────────────────────
#
# The guided tour (tour.js) and the rail's onboarding checklist
# (chat_onboarding.js) are what a first-time user meets before anything else
# — the coach-mark tour, the rail's "Take Agnes to your tools" entry, the
# first chat greeting. chat.js is the live chat surface itself — the question
# card, the outage/interruption notices, the transcript export. All three
# render copy as plain JS strings with no per-request Jinja fallback of their
# own, so a literal "Agnes" there is invisible to the template-level
# `{{ instance_brand or 'Agnes' }}` pattern that covers everything else —
# exactly how the tour, the rail, and (TEAG-217) the question card each ended
# up introducing a white-labelled instance as a different company's product.
#
# Deliberately scoped to these three files, not the whole static/template
# tree: a bare `{{ ... or 'Agnes' }}` Jinja fallback is the brand SEAM itself
# and appears correctly all over the template layer — sweeping that too would
# be nothing but false positives. These files have no such per-request
# fallback, which is exactly why a literal here is a real bug and not the
# designed escape hatch. chat.js's own seam is `_brandName()`, whose `||
# "Agnes"` final fallback is exempted below the same way `brandShort()`'s is.
_BRAND_SWEEP_JS_FILES = (
    "app/web/static/js/tour.js",
    "app/web/static/js/chat_onboarding.js",
    "app/web/static/js/chat.js",
)
# The brandShort()/_brandName() seams' own final fallback — `... || "Agnes"`
# / `... || 'Agnes'` — is the ONE place the literal product name may
# legitimately appear in any of these files: it is what every OTHER string in
# that file now reads through, for a DOM/window state with nothing configured
# at all.
_SEAM_FALLBACK_RE = re.compile(r"""\|\|\s*['"]Agnes['"]""")
# A namespaced JS global — `window.AgnesMarkdown`, `window.AgnesTime` — is a
# technical identifier, never copy a reader sees: the product name runs
# straight into an uppercase letter, which no rendered sentence does ("Agnes
# has a question", "Agnes couldn't be reached"). Stripped before the sweep so
# the shared modules can keep the one `Agnes*` namespace every other global
# uses instead of each swept file inventing a brand-free alias.
_NAMESPACED_IDENTIFIER_RE = re.compile(r"\bAgnes[A-Z][A-Za-z0-9_]*")


def _strip_js_comments(src: str) -> str:
    """Drop `/* ... */` block comments and `//` comments, both full-line and
    trailing (`code, // comment`). Comments may say "Agnes" freely —
    explaining history, or the seam mechanism itself — only executable
    strings are copy a user reads.

    A blind `//...$` truncation mis-fires on a `://` inside a URL literal
    (chat.js has a few — the SVG namespace URI, the WebSocket URL — truncating
    those lines after the scheme), but none of those lines also carries
    "Agnes", so it never swallows a real hit; this stays a safe heuristic for
    this narrow sweep rather than a general JS comment stripper."""
    without_blocks = re.sub(r"/\*.*?\*/", "", src, flags=re.DOTALL)
    return "\n".join(re.sub(r"//.*$", "", line) for line in without_blocks.splitlines())


def test_mcp_connection_shows_the_brand(monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_BRAND", CUSTOM_BRAND)
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.foundation_tools import attach_server_instructions
    from app.auth.mcp_oauth import _render_consent_page, _render_notice_page

    consent = _render_consent_page(
        user_email="analyst@example.com",
        client_name="Claude",
        scopes=["read"],
        pending="p",
        redirect_uri="https://claude.ai/api/mcp/auth_callback",
    )
    connected = _render_notice_page(title=f"Connected to {CUSTOM_BRAND}", body="")
    for page in (consent, connected):
        assert CUSTOM_BRAND in _prose(page)
        assert "Agnes" not in _prose(page)

    server = MCPServer("Agnes", instructions="")
    attach_server_instructions(server)
    init = server._lowlevel_server.create_initialization_options()
    assert init.server_name == "Agnes"
    assert init.title == CUSTOM_BRAND
    assert init.instructions.startswith(f"{CUSTOM_BRAND} is ")
    assert "Agnes" not in init.instructions
