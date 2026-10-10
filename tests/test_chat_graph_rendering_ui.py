"""Node-graph tool rendering in the web chat (design doc §13.2 "Chat").

Follows the pattern of tests/test_chat_tool_rendering_ui.py: node-executed
tests run the SHIPPED pure functions (no copies), content assertions pin
the DOM-building call shapes that are easy to undo by accident. Functions
that build DOM (`_renderFactClaimsPreview`, `renderFactsScopeLine`) are not
node-executable without a DOM (this repo carries no jsdom dependency), so
those are pinned structurally instead — same trade-off the pre-existing
suite already makes for `_buildToolCard`/`renderSourcesChips`/etc.
"""

from __future__ import annotations
from pathlib import Path

CHAT_JS = Path("app/web/static/js/chat.js")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


# ── tool head: raw id -> human head, the glossary_search precedent ──────────


# ── evidence tally: pure Set bookkeeping, fully node-executable ─────────────


# ── _asToolResultObject: the runner-collapsed-string gap _unwrapMcpEnvelope
#    alone leaves open (see its own docstring / test_mcp_envelope_unwraps_to_
#    its_payload's `json_string_not_envelope` case) ─────────────────────────


# ── graph_claims preview: structural pins (no jsdom in this repo) ────────────


def test_fact_claims_preview_quote_is_sanitized_never_raw_innerhtml():
    """Verbatim document quotes are untrusted extracted text — the security
    playbook's non-negotiable: renderMarkdownSafe, never raw innerHTML."""
    js = _read(CHAT_JS)
    fn = js[js.index("function _renderFactClaimsPreview") : js.index("/** Build the preview block for a tool result.")]
    assert "quote.innerHTML = renderMarkdownSafe(" in fn
    assert "marked.parse(" not in fn, "must not bypass the sanitizer"
    assert '.quote) || ""' in fn, "an absent quote must not throw"


def test_fact_claims_preview_source_link_gated_by_the_safe_scheme_regex():
    """open-in-source link only when source_url is present — AND only when
    it passes the same URL-scheme allowlist every other rendered link uses,
    since `document.source_url` is server data a caller does not control the
    display of but the crawler pipeline does populate from external input."""
    js = _read(CHAT_JS)
    fn = js[js.index("function _renderFactClaimsPreview") : js.index("/** Build the preview block for a tool result.")]
    assert "claim.document.source_url" in fn
    assert "window.AgnesMarkdown.isSafeUrl(sourceUrl)" in fn, "the shared allowlist, not a local copy"
    assert 'link.rel = "noopener noreferrer"' in fn
    assert "Open in source" in fn


# ── end-of-turn scope line ───────────────────────────────────────────────


def test_finalize_renders_the_scope_line_on_every_exit_path():
    """Same three exit points renderSourcesChips/renderNextActions already
    cover — the footer is chrome bolted onto the SAME bubble, not a fourth
    code path."""
    js = _read(CHAT_JS)
    fin = js[js.index("function finalizeAssistantMessage") : js.index("// ---------- Inline tool-call blocks")]
    assert fin.count("renderFactsScopeLine(") == 3, (
        "segmented-empty-tail branch, main branch, and the tokenless-turn fallback"
    )


# ── CSS: ds tokens only, same voice as the existing sources trailer ────────
