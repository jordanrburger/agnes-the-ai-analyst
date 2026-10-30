"""The builder that authored a skill can reopen it.

Editing used to live somewhere else and could not touch the one thing the
builder produced. `/marketplace/flea/{id}/edit` edits the listing — title,
tagline, category, cover photo — and takes a replacement `.zip`; the document
itself was unreachable from every surface. So an author who wanted to change
one sentence of their own skill had to rebuild a bundle by hand, in a form
that shares no vocabulary, layout or assistant with the page that wrote it.

These guards pin the two halves of the fix: the API can hand a document back
and take a new one, and the page opens in an edit mode that cannot quietly
turn into a second publish.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DETAIL = ROOT / "web" / "src" / "features" / "marketplace-detail" / "page.tsx"


def test_the_edit_endpoints_are_the_publish_pipeline():
    """Both halves delegate rather than reimplement: the read returns what is
    on disk, and the write goes through `update_entity`, so versioning,
    guardrails, review and the block-while-pending rule apply by construction
    instead of by being copied."""
    src = (ROOT / "app" / "api" / "store.py").read_text(encoding="utf-8")
    assert '@router.get("/entities/{entity_id}/markdown"' in src
    assert '@router.put("/entities/{entity_id}/from-markdown"' in src
    body = re.search(r"async def update_entity_from_markdown\(.*?\n\n\n", src, re.DOTALL)
    assert body, "update_entity_from_markdown moved — re-point this guard"
    assert "await update_entity(" in body.group(0), (
        "the edit path writes files itself instead of delegating, so guardrails and "
        "versioning are now two implementations that can disagree"
    )


def test_reading_a_document_back_is_owner_only():
    src = (ROOT / "app" / "api" / "store.py").read_text(encoding="utf-8")
    body = re.search(r"async def get_entity_markdown\(.*?\n\n\n", src, re.DOTALL).group(0)
    assert 'is_user_admin(user["id"], conn)' in body and "entity_not_found" in body, (
        "the editing read is not owner-gated, or it leaks the row's existence to a stranger"
    )


def test_the_detail_page_sends_a_document_to_the_builder():
    src = DETAIL.read_text(encoding="utf-8")
    assert "href: `/skills?edit=${id}`" in src, "Edit no longer opens the builder for authored items"
    assert "viewer.type === 'skill' || viewer.type === 'agent'" in src, (
        "the builder is being offered for bundles too, which have no single document behind them"
    )
    assert "'Edit listing'" in src, "the listing fields (photo, tagline, video) lost their entry point"


# ── The other three builders ────────────────────────────────────────────────
#
# Same rule, different surfaces: whatever a builder creates, that builder
# edits. /agents already worked this way — the page IS the editor, every field
# change writes back — which is why it appears nowhere below.

MCP_JS = ROOT / "app" / "web" / "static" / "js" / "components" / "mcp_builder.js"
ROUTER = ROOT / "app" / "web" / "router.py"


def test_the_mcp_edit_page_refuses_an_id_that_is_not_a_row():
    """An edit page pointed at nothing renders an empty builder — and an empty
    builder CREATES on save. The route checks before rendering."""
    src = ROUTER.read_text(encoding="utf-8")
    body = re.search(r"(?:async )?def admin_mcp_builder_edit\(.*?\n\n\n", src, re.DOTALL)
    assert body, "admin_mcp_builder_edit moved — re-point this guard"
    assert "mcp_source_not_found" in body.group(0), "the builder renders for an id that does not exist"


def test_the_mcp_edit_saves_a_difference_not_a_repost():
    """The create path posts everything. Applied to an existing source that
    would duplicate its tools and could never remove one, so the tool toggle
    and the group picker would be decoration."""
    src = MCP_JS.read_text(encoding="utf-8")
    body = re.search(r"function saveEdit\(\) \{(.*?)\n  \}", src, re.DOTALL)
    assert body, "saveEdit moved — re-point this guard"
    b = body.group(1)
    assert "method: 'DELETE'" in b and "TOOLS_API" in b, "a tool turned off is never deleted"
    assert "/grants/'" in b, "a group unpicked is never revoked"
    save = re.search(r"function save\(\) \{(.*?)\n  \}", src, re.DOTALL).group(1)
    assert "if (editing) return saveEdit();" in save, "editing falls through to the create path"
