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
PREVIEW_CSS = Path("app/web/static/css/approval_preview.css")
AGENTS_HTML = Path("app/web/templates/agents.html")
BUILDER_JS = Path("app/web/static/js/components/builder_shell.js")
BUILDER_CSS = Path("app/web/static/css/builder.css")
CHAT_HTML = Path("app/web/templates/chat.html")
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
                "version": 5,
                "new_version": 6,
                "base_version": 3,
                "base_stale": True,
                "note": "Added September numbers",
                "title": "Infra cost review — October",
                "title_changed": True,
                "body": "# New",
                "body_format": "markdown",
                "change": {
                    "new_html_bytes": 3000,
                    "new_source_bytes": 1200,
                    "base_html_bytes": 2800,
                    "base_source_bytes": 1100,
                },
            },
            "html_version": {
                "kind": "version",
                "tool": "artifact_update",
                "readable": False,
                "version": 1,
                "new_version": 2,
                "body": "<h1>x</h1>",
                "body_format": "html",
                "change": {
                    "new_html_bytes": 10,
                    "new_source_bytes": None,
                    "base_html_bytes": None,
                    "base_source_bytes": None,
                },
            },
        }
    )
    assert res["reply"]["headline"] == "Reply to a comment"
    assert _sentence_text(res["reply"]) == "Agnes wants to reply to a comment on Infra cost review."
    named = _describe(
        {
            "r": {
                "kind": "reply",
                "tool": "artifact_comment_reply",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": None,
                "thread_id": "pct_1",
                "thread_label": "Round 1 <b>x</b>",
                "body": "Agreed.",
                "body_format": "markdown",
            }
        }
    )["r"]
    assert _sentence_text(named) == "Agnes wants to reply to the comment “Round 1 <b>x</b>” on Infra cost review."
    label = next(p for p in named["sentence"] if p.get("quote"))
    assert label["text"] == "Round 1 <b>x</b>", "the thread label is its own text part, never markup"

    v = res["version"]
    assert v["headline"] == "Publish a new version"
    assert _sentence_text(v) == "Agnes wants to publish version 6 of Infra cost review (replacing version 5)."
    assert v["sourceNote"] is None
    assert v["baseNote"] == "Built on version 3; the current version is 5.", "a stale base is said, not hidden"
    assert v["note"] == "Added September numbers"
    assert v["title"] == "Infra cost review — October" and v["titleLabel"] == "New title"
    assert (
        v["change"]
        == "The new version's page is 2.9 KB; the current one's is 2.7 KB. Its Markdown source is 1.2 KB; the current one's is 1.1 KB."
    )
    assert v["linkLabel"] == "Open current version"

    h = res["html_version"]
    assert h["bodyFormat"] == "html", "HTML content is shown as text, never rendered as Markdown"
    assert h["change"] == "The new version's page is 10 B."
    assert h["baseNote"] is None
    assert _sentence_text(h) == "Agnes wants to publish version 2 of an artifact you cannot open (replacing version 1)."

    # Only the three kinds the server emits are drawn; anything else falls
    # back to the plain card rather than a made-up sentence.
    assert _describe({"o": {"kind": "other", "tool": "artifact_share", "readable": True}}) == {"o": None}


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
    assert "global.ArtifactApprovalPreview = api" in src
    assert 'typeof window !== "undefined" ? window : globalThis' in src


# ── /chat wires it in ────────────────────────────────────────────────────────


def _render_approval_request() -> str:
    js = _read(CHAT_JS)
    return js[js.index("function renderApprovalRequest(frame)") : js.index("function resolveApprovalCard(frame)")]


def test_chat_card_headlines_the_write_and_renders_the_preview():
    fn = _render_approval_request()
    assert "const previewApi = window.ArtifactApprovalPreview;" in fn
    assert "`Approval required · ${previewApi.headline(preview)}`" in fn
    # The body goes through the SAME sanitising renderer as assistant text.
    assert fn.count("previewApi.render(preview, { renderMarkdown: renderMarkdownSafe, brand: _brandName() })") == 2, (
        "with and without a command block; the brand comes from chat.js's own seam"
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


def test_the_preview_has_its_own_sheet_styled_with_tokens_only():
    """The readable body is shared by /chat and the agent builder, so its
    rules live in approval_preview.css, not in either page's sheet."""
    block = _read(PREVIEW_CSS)
    for cls in ("-lead", "-card", "-title", "-quote", "-body", "-plain", "-truncated", "-link", "-facts", "-warning"):
        assert f".cloud-chat-approval-preview{cls}" in block, cls
    assert ".cloud-chat-approval-preview" not in _read(CHAT_CSS), "preview rules duplicated in chat.css"
    assert ".cloud-chat-approval-details" in _read(CHAT_CSS)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", block), "raw hex in the preview block"
    assert "var(--primary)" not in block
    assert "css/approval_preview.css" in _read(CHAT_HTML)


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


# ── a long body: say plainly what is not shown ──────────────────────────────


def test_truncated_body_says_how_much_cannot_be_previewed():
    """`command` is cut at 2 000 chars by both providers and the manager
    strips `arguments`, so a body over the preview bound is inspectable
    NOWHERE on the card. The notice must say so, with the count — not point
    at a disclosure that does not hold it."""
    res = _describe(
        {
            "t": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "body": "x" * 100,
                "body_format": "markdown",
                "body_truncated": True,
                "body_total_chars": 20_145,
            },
            "whole": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "body": "x" * 100,
                "body_format": "markdown",
                "body_truncated": False,
                "body_total_chars": 100,
            },
        }
    )
    assert res["t"]["truncated"] is True
    assert res["t"]["truncatedNotice"] == (
        "The comment is longer than shown here; the remaining 20,045 characters are not shown and cannot be "
        "inspected on this card."
    )
    assert res["whole"]["truncatedNotice"] is None
    src = _read(COMPONENT)
    code = src[src.index("(function (global)") :]
    assert "Technical details" not in code, "the component never promises the disclosure holds the rest"
    assert 'el(doc, "p", prefix + "-truncated", d.truncatedNotice)' in code


def test_a_cut_title_or_quote_is_said_never_silent():
    """The server's title / quote caps are the routes' own input limits, so
    a cut means the run will refuse the write — but the card must still say
    the field is not shown whole rather than present the head as the whole
    (review finding #4)."""
    res = _describe(
        {
            "title": {
                "kind": "version",
                "tool": "artifact_update",
                "readable": False,
                "title": "t" * 500,
                "title_truncated": True,
                "body": "x",
                "body_format": "markdown",
            },
            "quote": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "quote": "q" * 2000,
                "quote_truncated": True,
                "body": "x",
                "body_format": "markdown",
            },
            "both": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "title": "t" * 500,
                "title_truncated": True,
                "quote": "q" * 2000,
                "quote_truncated": True,
                "body": "x",
                "body_format": "markdown",
            },
            "whole": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "title": "short",
                "title_truncated": False,
                "quote": "q",
                "quote_truncated": False,
                "body": "x",
                "body_format": "markdown",
            },
        }
    )
    assert res["title"]["fieldNotice"] == "The title is longer than shown here; the rest cannot be previewed."
    assert res["quote"]["fieldNotice"] == "The quoted passage is longer than shown here; the rest cannot be previewed."
    assert res["both"]["fieldNotice"] == (
        "The title and the quoted passage are longer than shown here; the rest cannot be previewed."
    )
    assert res["whole"]["fieldNotice"] is None
    src = _read(COMPONENT)
    code = src[src.index("(function (global)") :]
    assert 'el(doc, "p", prefix + "-truncated", d.fieldNotice)' in code


_DOM_STUB = r"""
function makeNode(tag) {
  return {
    tagName: String(tag).toLowerCase(), children: [], attrs: {}, listeners: {},
    className: "", textContent: "", type: "", innerHTML: "",
    appendChild: function (c) { this.children.push(c); return c; },
    setAttribute: function (k, v) { this.attrs[k] = v; },
    addEventListener: function (ev, fn) { (this.listeners[ev] = this.listeners[ev] || []).push(fn); },
    click: function () { (this.listeners.click || []).forEach(function (f) { f(); }); },
  };
}
globalThis.window = globalThis;
globalThis.document = { createElement: makeNode, createTextNode: function (t) { return { text: String(t) }; } };
function buttons(node, out) {
  out = out || [];
  if (node.tagName === "button") { out.push(node); }
  (node.children || []).forEach(function (c) { buttons(c, out); });
  return out;
}
"""


# ── render(): executed under node with a DOM shim, hostile input ─────────────


def test_render_executes_with_hostile_input_and_only_text_nodes():
    """The DOM half, RUN (adversarial review, #11): a hostile artifact title,
    comment title, quote, note and body go in; every string comes out as a
    text node (`textContent` on an element, or a `createTextNode`), the ONE
    `innerHTML` assignment carries exactly the sanitiser's output for the
    body, and with no renderer the body is text inside <pre><code>."""
    hostile = HOSTILE_TITLE
    preview = {
        "kind": "comment",
        "tool": "artifact_comment",
        "readable": True,
        "artifact_title": hostile,
        "artifact_url": "https://hub.example.com/p/S1",
        "version": 1,
        "title": hostile,
        "quote": hostile,
        "note": hostile,
        "body": "<img src=x onerror=alert(1)>",
        "body_format": "markdown",
        "body_truncated": True,
        "body_total_chars": 999,
    }
    script = (
        _DOM_STUB
        + f"const api = require({json.dumps(str(COMPONENT.resolve()))});\n"
        + f"const preview = {json.dumps(preview)};\n"
        + "function walk(node, out) { out.push(node); (node.children || []).forEach(function (c) { walk(c, out); }); return out; }\n"
        + "function strings(nodes) { return nodes.map(function (n) { return n.text !== undefined ? n.text : n.textContent; }).filter(Boolean); }\n"
        + "const withRenderer = api.render(preview, { renderMarkdown: function (md) { return '<b>SANITISED:' + md.length + '</b>'; } });\n"
        + "const nodesA = walk(withRenderer, []);\n"
        + "const plain = api.render(preview, {});\n"
        + "const nodesB = walk(plain, []);\n"
        + "process.stdout.write(JSON.stringify({\n"
        + "  a_strings: strings(nodesA),\n"
        + "  a_inner: nodesA.filter(function (n) { return n.innerHTML; }).map(function (n) { return [n.className, n.innerHTML]; }),\n"
        + "  a_hrefs: nodesA.filter(function (n) { return n.attrs && n.attrs.href; }).map(function (n) { return n.attrs.href; }),\n"
        + "  b_inner: nodesB.filter(function (n) { return n.innerHTML; }).length,\n"
        + "  b_pre: nodesB.filter(function (n) { return n.tagName === 'code'; }).map(function (n) { return n.textContent; }),\n"
        + "}));\n"
    )
    res = json.loads(_node(script))
    # Every hostile string arrived as a text node, verbatim (4 places: the
    # sentence's title part, the note, the comment title, the quote).
    assert res["a_strings"].count(hostile) == 4, res["a_strings"]
    # The body never reached a text node in rendered mode — and the single
    # innerHTML holds the sanitiser's output, nothing of the raw body.
    assert "<img src=x onerror=alert(1)>" not in res["a_strings"]
    assert res["a_inner"] == [["cloud-chat-approval-preview-body", "<b>SANITISED:28</b>"]]
    assert res["a_hrefs"] == ["https://hub.example.com/p/S1", "https://hub.example.com/p/S1"]
    assert any(
        s.startswith("The comment is longer than shown here; the remaining 971 characters") for s in res["a_strings"]
    )
    # No renderer: no innerHTML at all; the body is text inside <pre><code>.
    assert res["b_inner"] == 0
    assert res["b_pre"] == ["<img src=x onerror=alert(1)>"]


# ── brand seam, pinned head, HTML + source ──────────────────────────────────


def test_sentence_uses_the_instance_brand():
    script = (
        f"const api = require({json.dumps(str(COMPONENT.resolve()))});\n"
        "const p = {kind: 'comment', tool: 'artifact_comment', readable: false, version: 1};\n"
        "process.stdout.write(JSON.stringify([api.describe(p, {brand: 'Zenith Analytics'}).sentence[0].text, "
        "api.describe(p, {}).sentence[0].text, api.describe(p, {brand: ''}).sentence[0].text]));\n"
    )
    assert json.loads(_node(script)) == ["Zenith Analytics wants to ", "Agnes wants to ", "Agnes wants to "]
    src = _read(COMPONENT)
    assert "global.ArtifactApprovalPreview = api" in src and "AgnesApprovalPreview" not in src
    assert "AgnesApprovalPreview" not in _read(CHAT_JS)


def test_pinned_head_and_markdown_source_are_said():
    res = _describe(
        {
            "pinned": {
                "kind": "version",
                "tool": "artifact_update",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": None,
                "version": 3,
                "new_version": 6,
                "head_pinned": True,
                "base_version": 3,
                "base_stale": False,
                "body": "x",
                "body_format": "markdown",
            },
            "html": {
                "kind": "version",
                "tool": "artifact_update",
                "readable": True,
                "artifact_title": "Infra cost review",
                "artifact_url": None,
                "version": 5,
                "new_version": 6,
                "head_pinned": False,
                "body": "<h1>x</h1>",
                "body_format": "html",
                "markdown_source_provided": True,
            },
        }
    )
    assert _sentence_text(res["pinned"]) == (
        "Agnes wants to publish version 6 of Infra cost review (readers keep seeing pinned version 3)."
    )
    assert _sentence_text(res["html"]) == "Agnes wants to publish version 6 of Infra cost review (replacing version 5)."
    assert res["html"]["sourceNote"] == "HTML page; the Markdown source is kept alongside it."
    assert res["html"]["bodyFormat"] == "html"


# ── live data, the design system, an HTML-only head (review round 2) ─────────


def _version(**over):
    base = {
        "kind": "version",
        "tool": "artifact_update",
        "readable": True,
        "artifact_title": "Infra cost review",
        "artifact_url": None,
        "version": 5,
        "new_version": 6,
        "body": "# x",
        "body_format": "markdown",
    }
    base.update(over)
    return base


def test_change_line_says_the_stored_sizes():
    """The sizes are what the write will STORE — the builder's page bytes
    and the retained source — against the head's stored bytes; an HTML-only
    head (no source) is said as keeping none, never as 0 B."""
    res = _describe(
        {
            "md": _version(
                change={
                    "new_html_bytes": 3000,
                    "new_source_bytes": 1200,
                    "base_html_bytes": 2800,
                    "base_source_bytes": 1100,
                }
            ),
            "md_over_html": _version(
                change={
                    "new_html_bytes": 3000,
                    "new_source_bytes": 1200,
                    "base_html_bytes": 4096,
                    "base_source_bytes": 0,
                }
            ),
            "html": _version(
                body="<p>x</p>",
                body_format="html",
                change={"new_html_bytes": 8, "new_source_bytes": None, "base_html_bytes": 4096, "base_source_bytes": 0},
            ),
            "first": _version(
                change={
                    "new_html_bytes": 3000,
                    "new_source_bytes": 1200,
                    "base_html_bytes": None,
                    "base_source_bytes": None,
                }
            ),
            "refused": _version(change=None),
        }
    )
    assert res["md"]["change"] == (
        "The new version's page is 2.9 KB; the current one's is 2.7 KB. Its Markdown source is 1.2 KB; the current one's is 1.1 KB."
    )
    assert res["md_over_html"]["change"] == (
        "The new version's page is 2.9 KB; the current one's is 4.0 KB. Its Markdown source is 1.2 KB (the current version keeps none)."
    )
    assert res["html"]["change"] == "The new version's page is 8 B; the current one's is 4.0 KB."
    assert (
        res["first"]["change"]
        == "The new version's page is 2.9 KB. Its Markdown source is 1.2 KB (the current version keeps none)."
    )
    assert res["refused"]["change"] is None


def test_live_data_changes_are_said_by_query_name_and_the_sql_is_listed():
    ld = {
        "submitted": 3,
        "current": 3,
        "comparable": True,
        "added": ["new_one"],
        "removed": ["gone"],
        "changed": [{"name": "churn", "sql": True, "description": False, "max_rows": None}],
        "queries": [
            {"name": "revenue", "sql": "SELECT 1", "sql_truncated": False, "max_rows": 10, "description": "Revenue"},
            {"name": "churn", "sql": "SELECT 2", "sql_truncated": True, "max_rows": 5000, "description": None},
            {"name": "new_one", "sql": "SELECT 9", "sql_truncated": False, "max_rows": 50000, "description": None},
        ],
        "queries_omitted": 0,
    }
    res = _describe(
        {
            "none": _version(live_data=None),
            "diff": _version(live_data=ld),
            "same": _version(live_data={**ld, "added": [], "removed": [], "changed": []}),
            "adds": _version(
                live_data={**ld, "current": 0, "added": ["a", "b"], "removed": [], "changed": [], "submitted": 2}
            ),
            "removes": _version(
                live_data={
                    **ld,
                    "submitted": 0,
                    "queries": [],
                    "added": [],
                    "changed": [],
                    "removed": ["churn", "gone", "revenue"],
                }
            ),
            "omitted": _version(live_data={**ld, "submitted": 24, "queries_omitted": 21}),
            "unchecked": _version(
                live_data={**ld, "current": None, "comparable": False, "added": [], "removed": [], "changed": []}
            ),
            "maybe_removed": _version(
                live_data={
                    "submitted": 0,
                    "current": None,
                    "comparable": False,
                    "added": [],
                    "removed": [],
                    "changed": [],
                    "queries": [],
                    "queries_omitted": 0,
                }
            ),
        }
    )
    assert res["none"]["liveDataNote"] is None and res["none"]["queries"] == []
    assert res["diff"]["liveDataNote"] == (
        "Changes live data: adds the query new_one; removes gone; changes churn (SQL changed). "
        "The version carries 3 queries; the current one has 3."
    )
    assert res["same"]["liveDataNote"] == "Live data is unchanged: the same 3 queries as the current version."
    assert res["adds"]["liveDataNote"] == "Adds live data: 2 queries (a, b); the current version has none."
    assert res["removes"]["liveDataNote"] == (
        "Removes live data: the current version's 3 queries (churn, gone, revenue) are not carried by this one."
    )
    assert res["omitted"]["queriesOmittedNote"] == "21 more queries are not shown here."
    assert res["diff"]["queriesOmittedNote"] is None
    assert res["unchecked"]["liveDataNote"] == (
        "Changes live data: 3 queries; the current version's queries could not be compared — review them before allowing."
    )
    assert res["maybe_removed"]["liveDataNote"] == (
        "May change live data: this version carries no queries and the current version's could not be checked — review before allowing."
    )
    assert res["diff"]["queries"] == [
        {"name": "revenue", "sql": "SELECT 1", "truncated": False, "limit": "Up to 10 rows", "description": "Revenue"},
        {"name": "churn", "sql": "SELECT 2", "truncated": True, "limit": "Up to 5,000 rows", "description": None},
        {"name": "new_one", "sql": "SELECT 9", "truncated": False, "limit": "Up to 50,000 rows", "description": None},
    ]


def test_a_changed_row_limit_or_description_is_said_per_query():
    """A query whose SQL is the same but whose row limit or description
    changed is a change (review round 3): the sentence says which field,
    with the limit's old and new value."""
    base = {
        "submitted": 2,
        "current": 2,
        "comparable": True,
        "added": [],
        "removed": [],
        "queries": [],
        "queries_omitted": 0,
    }
    res = _describe(
        {
            "limit": _version(
                live_data={
                    **base,
                    "changed": [
                        {"name": "revenue", "sql": False, "description": False, "max_rows": {"from": 10, "to": 50000}}
                    ],
                }
            ),
            "all": _version(
                live_data={
                    **base,
                    "changed": [
                        {"name": "churn", "sql": True, "description": True, "max_rows": {"from": 5000, "to": 50}},
                        {"name": "revenue", "sql": False, "description": True, "max_rows": None},
                    ],
                }
            ),
        }
    )
    assert res["limit"]["liveDataNote"] == (
        "Changes live data: changes revenue (row limit 10 → 50,000). The version carries 2 queries; the current one has 2."
    )
    assert res["all"]["liveDataNote"] == (
        "Changes live data: changes churn (SQL changed, description changed, row limit 5,000 → 50) and revenue "
        "(description changed). The version carries 2 queries; the current one has 2."
    )


def test_the_design_system_is_said_as_inherited_replaced_or_cleared():
    def ds(change, new, current, base=None, changed=True):
        return {"change": change, "new": new, "current": current, "base": base, "changed": changed}

    res = _describe(
        {
            "none": _version(design_system=None),
            "swap": _version(design_system=ds("replaced", "acme@3", "acme@2", "acme@2")),
            "same": _version(design_system=ds("replaced", "acme@2", "acme@2", "acme@2", changed=False)),
            "adds": _version(design_system=ds("replaced", "acme@1", None)),
            "unknown": _version(readable=False, design_system=ds("replaced", "acme@1", None, changed=None)),
            "kept": _version(design_system=ds("inherited", "acme@2", "acme@2", "acme@2", changed=False)),
            "kept_none": _version(design_system=ds("inherited", None, "acme@2", None)),
            "kept_nothing": _version(design_system=ds("inherited", None, None, None)),
            "kept_unread": _version(design_system={**ds("inherited", None, "acme@2", None), "verified": False}),
            "unverified": _version(design_system={**ds("replaced", "acme@3", "acme@2"), "verified": False}),
            "clears": _version(design_system=ds("cleared", None, "acme@2", "acme@1")),
            "clears_head": _version(design_system=ds("cleared", None, "acme@2")),
        }
    )
    assert res["none"]["designSystemNote"] is None
    assert res["swap"]["designSystemNote"] == "Design system: acme@3 (the current version uses acme@2)."
    assert res["same"]["designSystemNote"] == "Design system: acme@2 (unchanged)."
    assert res["adds"]["designSystemNote"] == "Design system: acme@1 (the current version has none)."
    assert res["unknown"]["designSystemNote"] == "Design system: acme@1."
    assert res["kept"]["designSystemNote"] == "Design system: acme@2 (kept from the base version)."
    assert res["kept_none"]["designSystemNote"] == (
        "Design system: none (the base version has none); the current version uses acme@2."
    )
    assert res["kept_nothing"]["designSystemNote"] is None
    assert res["kept_unread"]["designSystemNote"] == (
        "Design system: kept from the base version, which could not be read here to name it."
    )
    assert res["unverified"]["designSystemNote"] == (
        "Design system: acme@3 (the current version uses acme@2). It could not be verified here."
    )
    assert res["clears"]["designSystemNote"] == "Design system: none — this version removes acme@1."
    assert res["clears_head"]["designSystemNote"] == "Design system: none — this version removes acme@2."


def test_the_writing_style_is_said_like_the_content_system():
    def ref(change, new, current, base=None):
        return {"change": change, "new": new, "current": current, "base": base, "changed": True, "verified": True}

    res = _describe(
        {
            "none": _version(writing_style=None),
            "swap": _version(writing_style=ref("replaced", "agnes/plain@1", None)),
            "kept": _version(writing_style=ref("inherited", "agnes/plain@1", "agnes/plain@1", "agnes/plain@1")),
            "clears": _version(writing_style=ref("cleared", None, "agnes/plain@1", "agnes/plain@1")),
        }
    )
    assert res["none"]["writingStyleNote"] is None
    assert res["swap"]["writingStyleNote"] == "Writing style: agnes/plain@1."
    assert res["kept"]["writingStyleNote"] == "Writing style: agnes/plain@1 (kept from the base version)."
    assert res["clears"]["writingStyleNote"] == "Writing style: none — this version removes agnes/plain@1."


def test_render_puts_query_names_and_sql_in_text_nodes():
    hostile = HOSTILE_TITLE
    preview = _version(
        live_data={
            "submitted": 1,
            "current": 0,
            "comparable": True,
            "added": [hostile],
            "removed": [],
            "changed": [],
            "queries": [
                {
                    "name": hostile,
                    "sql": "SELECT '" + hostile + "'",
                    "sql_truncated": True,
                    "max_rows": 500,
                    "description": "About " + hostile,
                }
            ],
            "queries_omitted": 2,
        },
        design_system={"change": "replaced", "new": hostile, "current": None, "base": None, "changed": True},
    )
    script = (
        _DOM_STUB
        + f"const api = require({json.dumps(str(COMPONENT.resolve()))});\n"
        + f"const preview = {json.dumps(preview)};\n"
        + "function walk(node, out) { out.push(node); (node.children || []).forEach(function (c) { walk(c, out); }); return out; }\n"
        + "const nodes = walk(api.render(preview, { renderMarkdown: function (md) { return '<b>S</b>'; } }), []);\n"
        + "process.stdout.write(JSON.stringify({\n"
        + "  strings: nodes.map(function (n) { return n.text !== undefined ? n.text : n.textContent; }).filter(Boolean),\n"
        + "  inner: nodes.filter(function (n) { return n.innerHTML; }).map(function (n) { return n.innerHTML; }),\n"
        + "  classes: nodes.map(function (n) { return n.className; }).filter(Boolean),\n"
        + "}));\n"
    )
    res = json.loads(_node(script))
    assert res["inner"] == ["<b>S</b>"], "the body is the only innerHTML; queries and notes are text"
    assert res["strings"].count(hostile) == 1, "the query name heading is its own text node"
    assert "SELECT '" + hostile + "'" in res["strings"], "the SQL is a text node inside <pre><code>"
    assert any(s.startswith("Adds live data: 1 query (") for s in res["strings"])
    assert any(s.startswith("Design system: ") and hostile in s for s in res["strings"])
    assert "2 more queries are not shown here." in res["strings"]
    assert "Up to 500 rows" in res["strings"] and ("About " + hostile) in res["strings"]
    assert "The query is longer than shown here; the rest cannot be previewed." in res["strings"]
    for cls in (
        "cloud-chat-approval-preview-queries",
        "cloud-chat-approval-preview-query",
        "cloud-chat-approval-preview-query-name",
        "cloud-chat-approval-preview-plain",
    ):
        assert cls in res["classes"], cls
    for cls in ("-queries", "-query", "-query-name"):
        assert f".cloud-chat-approval-preview{cls}" in _read(PREVIEW_CSS), cls


# ── every argument is on the card (review round 4) ───────────────────────────


def test_markdown_source_listing_context_and_generic_arguments_are_described():
    res = _describe(
        {
            "full": _version(
                body="<h1>Approved</h1>",
                body_format="html",
                markdown_source_provided=True,
                markdown_source="# Different budget",
                markdown_source_truncated=True,
                markdown_source_total_chars=25_000,
                summary="Internal draft",
                summary_truncated=False,
                keywords=["budget", "q3"],
                keywords_omitted=0,
                extra=[{"name": "future_flag", "value": '{"deep": true}', "truncated": False}],
            ),
            "cut": _version(
                summary="s" * 20,
                summary_truncated=True,
                keywords=["a"],
                keywords_omitted=3,
                extra=[{"name": "blob", "value": "x" * 10, "truncated": True}],
            ),
            "none": _version(summary=None, keywords=[], extra=[]),
            "comment": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "body": "b",
                "body_format": "markdown",
                "quote": "the total",
                "quote_prefix": "Note that ",
                "quote_suffix": " is wrong",
            },
        }
    )
    full = res["full"]
    assert full["markdownSource"] == "# Different budget"
    assert full["markdownSourceNote"] == (
        "The Markdown export is longer than shown here; the remaining 24,982 characters are not shown and cannot "
        "be inspected on this card."
    )
    assert full["listing"] == "Listing: summary “Internal draft” · keywords budget, q3"
    assert full["listingNote"] is None
    assert full["extras"] == ['Also sets future_flag: {"deep": true}']
    cut = res["cut"]
    assert cut["listing"] == "Listing: summary “" + "s" * 20 + "” · keywords a"
    assert cut["listingNote"] == "The summary is longer than shown here, and 3 more keywords are not shown."
    assert cut["extras"] == ["Also sets blob: xxxxxxxxxx… (cut)"]
    assert res["none"]["listing"] is None and res["none"]["extras"] == [] and res["none"]["markdownSource"] is None
    ignored = _describe(
        {
            "one": _version(ignored=[{"name": "markdown_source", "reason": "not used for a Markdown version"}]),
            "none": _version(ignored=[]),
        }
    )
    assert ignored["one"]["ignored"] == ["Ignored: markdown_source (not used for a Markdown version)."]
    assert ignored["none"]["ignored"] == []
    assert res["comment"]["quoteContext"] == "Found after “Note that ” and before “ is wrong”."
    assert res["full"]["quoteContext"] is None


def test_render_puts_the_markdown_source_listing_and_generic_lines_in_text_nodes():
    hostile = HOSTILE_TITLE
    preview = _version(
        body="<h1>x</h1>",
        body_format="html",
        markdown_source_provided=True,
        markdown_source="# " + hostile,
        markdown_source_truncated=False,
        summary="Sum " + hostile,
        keywords=[hostile],
        extra=[{"name": "flag " + hostile, "value": "val " + hostile, "truncated": False}],
        ignored=[{"name": "prefix " + hostile, "reason": "no quote to anchor to"}],
    )
    script = (
        _DOM_STUB
        + f"const api = require({json.dumps(str(COMPONENT.resolve()))});\n"
        + f"const preview = {json.dumps(preview)};\n"
        + "function walk(node, out) { out.push(node); (node.children || []).forEach(function (c) { walk(c, out); }); return out; }\n"
        + "const nodes = walk(api.render(preview, { renderMarkdown: function (md) { return '<b>S</b>'; } }), []);\n"
        + "process.stdout.write(JSON.stringify({\n"
        + "  strings: nodes.map(function (n) { return n.text !== undefined ? n.text : n.textContent; }).filter(Boolean),\n"
        + "  inner: nodes.filter(function (n) { return n.innerHTML; }).map(function (n) { return n.innerHTML; }),\n"
        + "  classes: nodes.map(function (n) { return n.className; }).filter(Boolean),\n"
        + "}));\n"
    )
    res = json.loads(_node(script))
    assert res["inner"] == [], "an HTML body is text; the Markdown source is text too — never rendered"
    assert ("# " + hostile) in res["strings"], "the source is a text node inside <pre><code>"
    assert "Markdown export" in res["strings"]
    assert any(s.startswith("Listing: summary “Sum ") and hostile in s for s in res["strings"])
    assert any(s.startswith("Also sets flag ") and ("val " + hostile) in s for s in res["strings"])
    assert ("Ignored: prefix " + hostile + " (no quote to anchor to).") in res["strings"]
    assert "cloud-chat-approval-preview-source" in res["classes"]
    assert ".cloud-chat-approval-preview-source" in _read(PREVIEW_CSS)


# ── a refused write is said; every cut field is said (review round 6) ────────


def test_every_truncation_flag_and_a_refusal_are_said():
    res = _describe(
        {
            "context": {
                "kind": "comment",
                "tool": "artifact_comment",
                "readable": False,
                "body": "b",
                "body_format": "markdown",
                "quote": "q",
                "quote_prefix": "p" * 512,
                "quote_prefix_truncated": True,
                "quote_suffix": "s",
                "quote_suffix_truncated": True,
                "refusals": ["the text around the quote is longer than 512 characters"],
            },
            "note": _version(note="n" * 500, note_truncated=True, refusals=["the note is longer than 500 characters"]),
            "two": {
                "kind": "reply",
                "tool": "artifact_comment_reply",
                "readable": False,
                "body": "b",
                "body_format": "markdown",
                "refusals": ["the reply is empty", "something else"],
            },
            "fine": _version(refusals=[]),
        }
    )
    assert res["context"]["fieldNotice"] == (
        "The text around the quote is longer than shown here; the rest cannot be previewed."
    )
    assert res["context"]["refusal"] == (
        "This comment will be refused: the text around the quote is longer than 512 characters."
    )
    assert res["note"]["fieldNotice"] == "The note is longer than shown here; the rest cannot be previewed."
    assert res["note"]["refusal"] == "This version will be refused: the note is longer than 500 characters."
    assert res["two"]["refusal"] == "This reply will be refused: the reply is empty; something else."
    assert res["fine"]["refusal"] is None and res["fine"]["fieldNotice"] is None


def test_the_markdown_export_block_is_labelled_when_it_equals_the_page():
    res = _describe(
        {
            "same": _version(
                body="Report",
                body_format="html",
                markdown_source_provided=True,
                markdown_source="Report",
                markdown_source_same_as_page=True,
            ),
            "other": _version(
                body="<p>x</p>",
                body_format="html",
                markdown_source_provided=True,
                markdown_source="# x",
                markdown_source_same_as_page=False,
            ),
        }
    )
    assert res["same"]["markdownSource"] == "Report"
    assert res["same"]["markdownSourceLabel"] == "Markdown export (same text as the page)"
    assert res["other"]["markdownSourceLabel"] == "Markdown export"


def test_render_puts_the_refusal_and_export_label_in_text_nodes():
    hostile = HOSTILE_TITLE
    preview = _version(
        body="Report",
        body_format="html",
        markdown_source_provided=True,
        markdown_source="Report",
        markdown_source_same_as_page=True,
        refusals=["the note is longer than 500 characters " + hostile],
    )
    script = (
        _DOM_STUB
        + f"const api = require({json.dumps(str(COMPONENT.resolve()))});\n"
        + f"const preview = {json.dumps(preview)};\n"
        + "function walk(node, out) { out.push(node); (node.children || []).forEach(function (c) { walk(c, out); }); return out; }\n"
        + "const nodes = walk(api.render(preview, {}), []);\n"
        + "process.stdout.write(JSON.stringify({\n"
        + "  strings: nodes.map(function (n) { return n.text !== undefined ? n.text : n.textContent; }).filter(Boolean),\n"
        + "  inner: nodes.filter(function (n) { return n.innerHTML; }).length,\n"
        + "  classes: nodes.map(function (n) { return n.className; }).filter(Boolean),\n"
        + "}));\n"
    )
    res = json.loads(_node(script))
    assert res["inner"] == 0
    assert "Markdown export (same text as the page)" in res["strings"]
    assert ("This version will be refused: the note is longer than 500 characters " + hostile + ".") in res["strings"]
    assert "cloud-chat-approval-preview-refused" in res["classes"]
    assert ".cloud-chat-approval-preview-refused" in _read(PREVIEW_CSS)


# ── #3020 folded in: require_head and the carried-forward bundle ─────────────


def test_require_head_and_a_carried_forward_bundle_are_said():
    ld = {
        "submitted": 2,
        "current": 2,
        "comparable": True,
        "added": [],
        "removed": [],
        "changed": [],
        "queries": [],
        "queries_omitted": 0,
        "inherited_from": 5,
    }
    res = _describe(
        {
            "guarded": _version(base_version=5, require_head=True),
            "unguarded": _version(base_version=5, require_head=False),
            "carried": _version(live_data=ld),
            "carried_from_older": _version(live_data={**ld, "inherited_from": 3, "current": 3, "removed": ["x"]}),
        }
    )
    assert res["guarded"]["requireHeadNote"] == (
        "Publishes only if version 5 is still the latest; otherwise the write is refused."
    )
    assert res["unguarded"]["requireHeadNote"] is None
    assert res["carried"]["liveDataNote"] == (
        "Live data is carried forward from version 5: the same 2 queries as the current version."
    )
    assert res["carried_from_older"]["liveDataNote"] == (
        "Live data is carried forward from version 3: removes x. The version carries 2 queries; the current one has 3."
    )
    changed_sql = _describe(
        {
            "c": _version(
                live_data={
                    **ld,
                    "inherited_from": 3,
                    "submitted": 1,
                    "current": 1,
                    "changed": [{"name": "revenue", "sql": True, "description": False, "max_rows": None}],
                }
            )
        }
    )["c"]
    assert changed_sql["liveDataNote"] == (
        "Live data is carried forward from version 3: changes revenue (SQL changed). "
        "The version carries 1 query; the current one has 1."
    )
    src = _read(COMPONENT)
    assert 'el(doc, "p", prefix + "-meta", d.requireHeadNote)' in src


# ── action cards: every other artifact tool (TEAG-374) ──────────────────────

ACTION_PREVIEW = {
    "kind": "action",
    "tool": "artifact_share",
    "headline": "Share an artifact",
    "readable": True,
    "artifact_title": "Q3 board deck",
    "artifact_url": "https://hub.example.com/p/S1",
    "sentence": [
        {"text": "share", "strong": True},
        {"text": " "},
        {"text": "Q3 board deck", "em": True, "href": "https://hub.example.com/p/S1"},
        {"text": " with dana@example.com as Editor."},
    ],
    "facts": [
        {"label": "People", "value": "dana@example.com"},
        {"label": "Role", "value": "Editor (can also publish versions, change settings and moderate comments)"},
    ],
    "warnings": [],
    "notes": [],
    "body": None,
    "body_format": None,
    "body_truncated": False,
    "body_total_chars": None,
}


def test_action_card_reads_as_a_sentence_with_labelled_facts():
    res = _describe({"a": ACTION_PREVIEW, "no_headline": {**ACTION_PREVIEW, "headline": ""}})
    d = res["a"]
    assert d["headline"] == "Share an artifact"
    assert _sentence_text(d) == "Agnes wants to share Q3 board deck with dana@example.com as Editor."
    assert d["facts"][0] == {"label": "People", "value": "dana@example.com"}
    assert d["link"] == "https://hub.example.com/p/S1"
    # Without the server's wording there is nothing readable to show: the
    # plain card, never a made-up sentence.
    assert res["no_headline"] is None


def test_action_card_drops_malformed_parts_and_non_http_links():
    preview = {
        **ACTION_PREVIEW,
        "sentence": [
            {"text": "trash", "strong": True},
            {"text": " "},
            {"text": "Doc", "em": True, "href": "javascript:alert(1)"},
            {"nope": 1},
            "string part",
            {"text": "."},
        ],
        "facts": [{"label": "Ok", "value": "v"}, {"label": "Bad", "value": 3}, None],
        "warnings": ["This can't be undone.", 5],
    }
    d = _describe({"x": preview})["x"]
    assert _sentence_text(d) == "Agnes wants to trash Doc."
    assert all(p.get("href") is None for p in d["sentence"])
    assert d["facts"] == [{"label": "Ok", "value": "v"}]
    assert d["warnings"] == ["This can't be undone."]


def test_action_card_render_keeps_every_string_a_text_node():
    hostile = HOSTILE_TITLE
    preview = {
        **ACTION_PREVIEW,
        "artifact_title": hostile,
        "sentence": [{"text": "share", "strong": True}, {"text": hostile, "em": True, "href": "https://h/p"}],
        "facts": [{"label": hostile, "value": hostile}],
        "warnings": [hostile],
        "notes": [hostile],
        "body": "<img src=x onerror=alert(1)>",
        "body_format": "html",
    }
    script = (
        _DOM_STUB
        + f"const api = require({json.dumps(str(COMPONENT.resolve()))});\n"
        + f"const preview = {json.dumps(preview)};\n"
        + "function walk(node, out) { out.push(node); (node.children || []).forEach(function (c) { walk(c, out); }); return out; }\n"
        + "const root = api.render(preview, { brand: 'Acme', renderMarkdown: function () { return 'SANITISED'; } });\n"
        + "const nodes = walk(root, []);\n"
        + "process.stdout.write(JSON.stringify({\n"
        + "  strings: nodes.map(function (n) { return n.text !== undefined ? n.text : n.textContent; }).filter(Boolean),\n"
        + "  inner: nodes.filter(function (n) { return n.innerHTML; }).length,\n"
        + "  tags: nodes.map(function (n) { return n.tagName; }).filter(Boolean),\n"
        + "  kind: root.attrs['data-approval-preview-kind'],\n"
        + "}));\n"
    )
    res = json.loads(_node(script))
    assert res["kind"] == "action"
    # title, fact label, fact value, warning, note — all verbatim text.
    assert res["strings"].count(hostile) == 5, res["strings"]
    assert "Acme wants to " in res["strings"]
    # An HTML body is never handed to the Markdown renderer: no innerHTML.
    assert res["inner"] == 0
    assert "<img src=x onerror=alert(1)>" in res["strings"]
    assert {"dl", "dt", "dd"} <= set(res["tags"])


def test_chat_css_styles_the_action_facts():
    css = _read(PREVIEW_CSS)
    assert ".cloud-chat-approval-preview-facts {" in css
    assert ".cloud-chat-approval-preview-facts dd" in css


def test_action_card_says_a_dead_call_will_fail_and_styles_risk_apart():
    preview = {
        **ACTION_PREVIEW,
        "warnings": ["This can't be undone."],
        "refusals": ["it doesn't confirm the permanent delete"],
    }
    d = _describe({"x": preview})["x"]
    assert d["refusal"] == (
        "This request will fail even if you allow it: it doesn't confirm the permanent delete. "
        "Deny it and ask Agnes again."
    )
    src = _read(COMPONENT)
    assert 'el(doc, "p", prefix + "-warning", w)' in src
    assert ".cloud-chat-approval-preview-warning {" in _read(PREVIEW_CSS)


# ── the agent builder's preview pane draws the same body (TEAG-374) ─────────


def test_agents_page_loads_the_shared_component_and_sheet_before_the_shell():
    html = _read(AGENTS_HTML)
    assert "css/approval_preview.css" in html
    component = html.index("js/components/approval_preview.js")
    assert html.index("js/components/markdown_safe.js") < component < html.index("js/components/builder_shell.js")


def test_builder_approval_card_uses_the_shared_body_with_details_behind_a_disclosure():
    """Run the real BuilderShell.approval under node with a DOM shim: a
    frame with a preview gets the readable body and the raw command behind
    "Technical details"; one without keeps the plain card."""
    stub = (
        _DOM_STUB
        + r"""
function serialise(n) {
  if (n.text !== undefined) return n.text.replace(/&/g, "&amp;").replace(/</g, "&lt;");
  const attrs = Object.entries(n.attrs).map(([k, v]) => ` ${k}="${v}"`).join("");
  const cls = n.className ? ` class="${n.className}"` : "";
  const inner = n.innerHTML || (n.textContent ? n.textContent.replace(/&/g, "&amp;").replace(/</g, "&lt;") : "") +
    n.children.map(serialise).join("");
  return `<${n.tagName}${cls}${attrs}>${inner}</${n.tagName}>`;
}
document.addEventListener = function () {};
const _make = document.createElement;
document.createElement = function (t) { const n = _make(t); Object.defineProperty(n, "outerHTML", { get() { return serialise(n); } }); return n; };
"""
    )
    hostile = {**ACTION_PREVIEW, "facts": [{"label": "People", "value": "<img src=x onerror=alert(1)>"}]}
    frame = {
        "request_id": "r1",
        "tool": "mcp__host__artifact_share",
        "command": '{"level": "editor"}',
        "reason": "Nothing changes until you allow it.",
        "preview": hostile,
    }
    script = (
        stub
        + f"require({json.dumps(str(COMPONENT.resolve()))});\n"
        + f"require({json.dumps(str(BUILDER_JS.resolve()))});\n"
        + f"const withPreview = window.BuilderShell.approval({json.dumps(frame)});\n"
        + "const plain = window.BuilderShell.approval({request_id: 'r2', tool: 'mcp__host__x', command: 'x()', reason: 'why'});\n"
        + "process.stdout.write(JSON.stringify({withPreview, plain}));\n"
    )
    res = json.loads(_node(script))
    card = res["withPreview"]
    assert '<div class="ag-q-head">Share an artifact</div>' in card
    assert "The assistant wants to " in card and "cloud-chat-approval-preview-facts" in card
    assert '<details class="ag-appr-details"><summary>Technical details</summary>' in card
    assert "<img src=x" not in card and "&lt;img src=x" in card
    assert card.count('data-ag-approve="') == 3
    assert res["plain"].startswith('<div class="ag-appr" data-ag-appr="r2"')
    assert "Allow mcp__host__x?" in res["plain"] and "ag-appr-details" not in res["plain"]


def test_builder_css_styles_the_details_disclosure():
    assert ".ag-appr-details {" in _read(BUILDER_CSS)


def test_long_unbroken_text_wraps_inside_every_part_of_the_card():
    """A title, email, address or document line with no spaces must wrap
    inside the card on every surface, never run past its edge (TEAG-374:
    measured with stress values at 760/560/360 px in the card gallery)."""
    preview = _read(PREVIEW_CSS)
    root = preview[preview.index(".cloud-chat-approval-preview {") :]
    root = root[: root.index("}")]
    assert "overflow-wrap: anywhere" in root and "min-width: 0" in root
    assert ".cloud-chat-approval-preview-body :is(code, pre)" in preview
    chat = _read(CHAT_CSS)
    for rule in (
        ".cloud-chat-approval .cloud-chat-tool-name {",
        ".cloud-chat-approval .cloud-chat-tool-summary {",
        ".cloud-chat-approval-details .cloud-chat-approval-cmd code {",
    ):
        block = chat[chat.index(rule) :]
        block = block[: block.index("}")]
        assert "overflow-wrap: anywhere" in block or "white-space: normal" in block, rule


def test_action_card_renders_queries_the_export_and_a_plain_bundle():
    preview = {
        **ACTION_PREVIEW,
        "queries": [{"name": "revenue", "sql": "select 1", "max_rows": 10}],
        "markdown_source": "# Export",
        "body": '{"color": {}}',
        "body_format": "text",
        "body_label": "The bundle",
        "body_truncated": True,
        "body_total_chars": 50,
    }
    d = _describe({"x": preview})["x"]
    assert d["queries"][0]["name"] == "revenue" and d["queries"][0]["sql"] == "select 1"
    assert d["markdownSource"] == "# Export" and d["markdownSourceLabel"] == "Markdown export"
    assert d["bodyFormat"] == "plain" and d["truncatedNotice"].startswith("The bundle is longer than shown")
