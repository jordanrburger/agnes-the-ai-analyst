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
