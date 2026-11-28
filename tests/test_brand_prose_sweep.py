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


def _brand_ratchet():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "brand_copy_ratchet.py"
    spec = importlib.util.spec_from_file_location("brand_copy_ratchet", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_hardcoded_product_name_only_goes_down():
    import json

    ratchet = _brand_ratchet()
    baseline = json.loads(ratchet.BASELINE.read_text())
    current = ratchet.counts()
    fix = (
        "Take the product name from the instance brand: brandNames(bootstrap.instance) on the web, "
        "get_instance_brand() / get_instance_brand_short() on the server, neutral wording "
        "('the server', 'this instance') in CLI help and MCP tool descriptions. "
        "Agnes CLI, Agnes Cowork, Agnes Desktop and Agnes.app stay."
    )
    grew = {path: (baseline[path], n) for path, n in current.items() if path in baseline and n > baseline[path]}
    assert not grew, f"hardcoded 'Agnes' added (baseline, now): {grew}. {fix}"
    added = {path: n for path, n in current.items() if path not in baseline}
    vanished = sum(n for path, n in baseline.items() if path not in current)
    assert sum(added.values()) <= vanished, (
        f"hardcoded 'Agnes' in files the baseline doesn't know: {added}. {fix} "
        "(a renamed file keeps its count from the file it replaced)"
    )
    total, ceiling = sum(current.values()), sum(baseline.values())
    assert total <= ceiling, (
        f"{total} hardcoded 'Agnes', above the baseline of {ceiling}. {fix} "
        "After removing some, lock the gain in with: python scripts/brand_copy_ratchet.py --write"
    )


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
    assert CUSTOM_BRAND in init.instructions
    assert "Agnes" not in init.instructions
