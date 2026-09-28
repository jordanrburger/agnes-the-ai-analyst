"""The readable approval card for artifact writes (Ask Agnes in Artifacts,
#2983) — client side.

`components/approval_preview.js` turns the server's `preview` into one plain
sentence plus the comment / version text; /chat and the artifact companion
both draw it. `describe()` is pure, so node runs the shipped function
(pattern of tests/test_chat_tool_rendering_ui.py); the DOM half is pinned
structurally (this repo carries no jsdom), and the security property — every
preview string is a text node, the body goes only through the caller's
sanitising renderer — is asserted on the source.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

COMPONENT = Path("app/web/static/js/components/approval_preview.js")
CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")
CHAT_HTML = Path("app/web/templates/chat.html")
ASK_JS = Path("app/web/static/js/artifact_ask.js")
ASK_HTML = Path("app/web/templates/artifact_ask.html")
REVIEW_JS = Path("app/web/static/artifacts/review.js")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _node(script: str) -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, cwd=str(Path.cwd()), check=False)
    assert out.returncode == 0, out.stderr
    return out.stdout


def _describe(previews: dict) -> dict:
    script = (
        f"const api = require({json.dumps(str(COMPONENT.resolve()))});\n"
        f"const cases = {json.dumps(previews)};\n"
        "process.stdout.write(JSON.stringify(Object.fromEntries("
        "Object.entries(cases).map(([k, v]) => [k, api.describe(v)]))));\n"
    )
    return json.loads(_node(script))


def _sentence_text(described: dict) -> str:
    return "".join(part["text"] for part in described["sentence"])


HOSTILE_TITLE = '<img src=x onerror=alert(1)> "Infra" & <script>x</script>'


# ── describe(): the sentence, per kind ───────────────────────────────────────


def test_comment_reads_as_one_plain_sentence():
    res = _describe(
        {
            "readable": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": "https://hub.example.com/p/S1",
                "version": 1,
                "title": "Answers to the open questions",
                "body": "**Yes.**",
                "body_format": "markdown",
            },
            "passage": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": None,
                "version": 2,
                "quote": "EUR 12 400",
                "body": "Wrong total",
                "body_format": "markdown",
            },
        }
    )
    d = res["readable"]
    assert d["headline"] == "Post a comment"
    assert _sentence_text(d) == "Agnes wants to post a comment on Infra cost review (version 1)."
    strong = [p for p in d["sentence"] if p.get("strong")]
    assert [p["text"] for p in strong] == ["post a comment"]
    title = next(p for p in d["sentence"] if p.get("em"))
    assert title["text"] == "Infra cost review" and title["href"] == "https://hub.example.com/p/S1"
    assert d["title"] == "Answers to the open questions" and d["titleLabel"] is None, "a comment title is a heading"
    assert d["link"] == "https://hub.example.com/p/S1" and d["linkLabel"] == "Open the artifact"

    p = res["passage"]
    assert _sentence_text(p) == "Agnes wants to comment on a passage on Infra cost review (version 2)."
    assert p["quote"] == "EUR 12 400"
    assert p["link"] is None, "no reader host → no link, not a broken one"


def test_reply_and_version_and_generic_writes():
    res = _describe(
        {
            "reply": {
                "kind": "reply",
                "tool": "artifact_comment_reply",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": "https://hub.example.com/p/S1",
                "thread_id": "pct_1",
                "body": "Agreed.",
                "body_format": "markdown",
            },
            "version": {
                "kind": "version",
                "tool": "artifact_update",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": "https://hub.example.com/p/S1",
                "version": 3,
                "new_version": 4,
                "note": "Added September numbers",
                "title": "Infra cost review — October",
                "title_changed": True,
                "body": "# New",
                "body_format": "markdown",
                "change": {"new_chars": 26, "new_lines": 4, "base_bytes": 1200},
            },
            "html_version": {
                "kind": "version",
                "tool": "artifact_update",
                "readable": False,
                "version": 1,
                "new_version": 2,
                "body": "<h1>x</h1>",
                "body_format": "html",
                "change": {"new_chars": 10, "new_lines": 1, "base_bytes": None},
            },
            "share": {
                "kind": "other",
                "tool": "artifact_share",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": None,
            },
        }
    )
    assert res["reply"]["headline"] == "Reply to a comment"
    assert _sentence_text(res["reply"]) == "Agnes wants to reply to a comment on Infra cost review."

    v = res["version"]
    assert v["headline"] == "Publish a new version"
    assert _sentence_text(v) == "Agnes wants to publish version 4 of Infra cost review (replacing version 3)."
    assert v["note"] == "Added September numbers"
    assert v["title"] == "Infra cost review — October" and v["titleLabel"] == "New title"
    assert v["change"] == "The new version has 26 characters on 4 lines; the current one is 1.2 KB."
    assert v["linkLabel"] == "Open current version"

    h = res["html_version"]
    assert h["bodyFormat"] == "html", "HTML content is shown as text, never rendered as Markdown"
    assert h["change"] == "The new version has 10 characters on 1 line."
    assert _sentence_text(h) == "Agnes wants to publish version 2 of an artifact you cannot open (replacing version 1)."

    s = res["share"]
    assert s["headline"] == "Share (artifact)"
    assert _sentence_text(s) == "Agnes wants to share on Infra cost review."


def test_unreadable_artifact_is_named_as_such_and_never_linked():
    res = _describe(
        {
            "u": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "artifact_title": None,
                "artifact_url": None,
                "version": None,
                "body": "hi",
                "body_format": "markdown",
            },
            # A preview that claims a title but not readability: the client
            # trusts the flag, not the presence of a string.
            "claims": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "artifact_title": "Secret doc",
                "artifact_url": "https://hub.example.com/p/S1",
            },
        }
    )
    assert _sentence_text(res["u"]) == "Agnes wants to post a comment on an artifact you cannot open."
    assert res["u"]["link"] is None
    assert "Secret doc" not in _sentence_text(res["claims"]) and res["claims"]["link"] is None


def test_nothing_previewable_yields_null():
    res = _describe({"a": {}, "b": {"kind": ""}, "c": {"tool": "artifact_comment"}})
    assert res == {"a": None, "b": None, "c": None}


# ── XSS: every string is data ────────────────────────────────────────────────


def test_hostile_title_and_body_stay_plain_strings_in_the_model():
    res = _describe(
        {
            "x": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": True,
                "artifact_title": HOSTILE_TITLE,
                "artifact_url": "javascript:alert(1)",
                "version": 1,
                "title": HOSTILE_TITLE,
                "quote": HOSTILE_TITLE,
                "body": "<img src=x onerror=alert(1)>",
                "body_format": "markdown",
            }
        }
    )["x"]
    # The title is its OWN part, verbatim — never joined into a template
    # string that could later meet innerHTML.
    title_part = next(p for p in res["sentence"] if p.get("em"))
    assert title_part["text"] == HOSTILE_TITLE
    assert res["title"] == HOSTILE_TITLE and res["quote"] == HOSTILE_TITLE
    assert res["body"] == "<img src=x onerror=alert(1)>"


def test_render_puts_every_preview_string_in_a_text_node():
    """The DOM half, pinned on the source: one `innerHTML`, fed only by the
    caller's sanitising renderer; every other string goes through
    `textContent` or `createTextNode`. A hostile artifact title, comment
    title, quote or note therefore renders inert by construction."""
    src = _read(COMPONENT)
    inner = re.findall(r"\.innerHTML\s*=\s*([^;]+);", src)
    assert inner == ["opts.renderMarkdown(d.body)"], inner
    assert "insertAdjacentHTML" not in src and "outerHTML" not in src
    assert "createTextNode(part.text)" in src
    assert 'el(doc, "h4", prefix + "-title", d.title)' in src
    assert 'el(doc, "blockquote", prefix + "-quote", d.quote)' in src
    # The link href is the server-resolved reader URL, on a link that opens
    # in a new tab without a window reference.
    assert 'node.setAttribute("href", part.href)' in src
    assert 'node.setAttribute("rel", "noopener")' in src
    # The plain fallback: no renderer → <pre><code> text, never markup.
    assert 'pre.appendChild(el(doc, "code", null, d.body))' in src


def test_component_exposes_one_global_and_works_without_a_window():
    src = _read(COMPONENT)
    assert "global.AgnesApprovalPreview = api" in src
    assert 'typeof window !== "undefined" ? window : globalThis' in src


# ── /chat wires it in ────────────────────────────────────────────────────────


def _render_approval_request() -> str:
    js = _read(CHAT_JS)
    return js[js.index("function renderApprovalRequest(frame)") : js.index("function resolveApprovalCard(frame)")]


def test_chat_card_headlines_the_write_and_renders_the_preview():
    fn = _render_approval_request()
    assert "const previewApi = window.AgnesApprovalPreview;" in fn
    assert "`Approval required · ${previewApi.headline(preview)}`" in fn
    # The body goes through the SAME sanitising renderer as assistant text.
    assert fn.count("previewApi.render(preview, { renderMarkdown: renderMarkdownSafe })") == 2, (
        "with and without a command block"
    )
    # A plan card is untouched: the preview branch is gated on `!planText`.
    assert "!planText && previewApi && frame.preview" in fn


def test_chat_card_keeps_the_raw_arguments_behind_a_disclosure():
    fn = _render_approval_request()
    assert 'details.className = "cloud-chat-approval-details";' in fn
    assert 'summary.textContent = "Technical details";' in fn
    assert "details.appendChild(pre);" in fn
    # The <pre> is still built from `textContent` — the arguments are the
    # truth of what runs and stay on the card verbatim.
    assert "code.textContent = cmdText;" in fn


def test_chat_card_buttons_and_session_semantics_are_unchanged():
    fn = _render_approval_request()
    assert 'mkBtn("Allow once", "allow", "is-allow")' in fn
    assert 'mkBtn("Allow for session", "allow_session", "is-allow")' in fn
    assert 'mkBtn("Deny", "deny", "is-deny")' in fn


def test_resolved_card_keeps_the_preview_visible():
    """`resolveApprovalCard` retires the buttons only; the sentence naming
    the document (and its link) stays on the allowed / denied card, so the
    reader can still see what was posted where."""
    js = _read(CHAT_JS)
    fn = js[js.index("function resolveApprovalCard(frame)") : js.index("function renderQuestionRequest(frame)")]
    assert 'el.querySelector(".cloud-chat-approval-actions")' in fn
    assert 'actions.textContent = "";' in fn
    assert "approval-preview" not in fn and "el.textContent" not in fn and "el.innerHTML" not in fn


def test_chat_page_loads_the_component_before_the_module():
    html = _read(CHAT_HTML)
    component = html.index("js/components/approval_preview.js")
    module = html.index("js/chat.js")
    assert component < module


def test_chat_css_styles_the_preview_with_tokens_only():
    css = _read(CHAT_CSS)
    block = css[css.index(".cloud-chat-approval-preview {") : css.index(".cloud-chat-approval-plan {")]
    for cls in ("-lead", "-card", "-title", "-quote", "-body", "-plain", "-truncated", "-link"):
        assert f".cloud-chat-approval-preview{cls}" in block, cls
    assert ".cloud-chat-approval-details" in block
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block), "raw hex in the preview block"
    assert "var(--primary)" not in block


# ── the companion draws the same card ───────────────────────────────────────


def test_companion_card_uses_the_same_component():
    js = _read(ASK_JS)
    fn = js[js.index("function approvalCard(frame_)") : js.index("/* ---- open in full chat")]
    assert "var previewApi = window.AgnesApprovalPreview;" in fn
    assert '"Allow: " + previewApi.headline(preview) + "?"' in fn
    assert 'classPrefix: "ask-preview"' in fn
    # The companion's Markdown renderer is the AST-based one (no innerHTML).
    assert "renderMarkdownNode: window.AgnesIssueMarkdown ? window.AgnesIssueMarkdown.render : null" in fn
    assert 'summary.textContent = "Technical details";' in fn
    # One decision at a time here: no "Allow for session" on the companion.
    assert "allow_session" not in fn
    html = _read(ASK_HTML)
    assert html.index("js/components/approval_preview.js") < html.index("static_url('js/artifact_ask.js')")
    assert ".ask-preview-card {" in html and ".ask-card__details {" in html


# ── the review page honours a link straight to one thread ───────────────────


def test_review_page_focuses_the_thread_named_in_the_fragment():
    """A comment's creation result links to `/review?v=N#rv-thread-<id>`; the
    threads load after the page, so review.js focuses the one in the hash
    once they are in — the browser's own fragment jump would find nothing."""
    js = _read(REVIEW_JS)
    assert "function focusThreadFromHash()" in js
    assert re.search(r"/\^#rv-thread-\(\[A-Za-z0-9_-\]\+\)\$/", js), "the id charset is the token charset, nothing else"
    assert "loadVersions().then(loadThreads).then(focusThreadFromHash);" in js
    assert 'item.id = "rv-thread-" + thread.id;' in js, "the anchor the link targets"
