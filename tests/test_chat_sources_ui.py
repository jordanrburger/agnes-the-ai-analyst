"""The rendering half of the sources block, and mermaid's collision with the sanitizer.

`tests/test_chat_sources_verdict.py` covers what the server concludes. This
covers what the reader ends up looking at, and the two decisions that are easy
to undo by accident:

1. **The raw ```sources fence never reaches the screen, but never leaves the
   clipboard.** It is a wire format between the agent and the renderer. kai-agent
   strips its own mandated trailer (`next_actions`) from both — correct there,
   because suggestions are chrome. Provenance is not: a copied transcript is
   exactly what someone sends when they doubt a number, and dropping the
   sources from it removes the part that answers them.

2. **Mermaid output must NOT go through `renderMarkdownSafe`.** Its SVG carries
   a `<style>` block that every one of its colours depends on, and `style` is
   in `_DANGEROUS_TAGS`. Sanitizing it would leave a grey skeleton — a failure
   that looks like a mermaid bug rather than ours. The untrusted input is the
   diagram *source*, and `securityLevel: 'strict'` is what handles it.

Verified against the rendered page, not inferred: with the fence hidden, the
chips drawn from a server verdict, mermaid's `<style>` block intact in the
output, and the two contrast/size defects that measuring turned up (the
`SOURCES` label at 3.93:1, the `UNVERIFIED` flag at 8.5px) corrected.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")
CHAT_HTML = Path("app/web/templates/chat.html")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _code_only(text: str) -> str:
    """Source with comments removed.

    Every "X must not appear here" assertion below has to run against code, not
    prose — the comment explaining why `--ds-text-muted` is wrong necessarily
    contains `--ds-text-muted`, and a naive containment check fails on the
    explanation rather than on the rule. Handles `/* … */` and `//` line
    comments; neither file contains a string literal with those sequences in
    it, which is what makes this safe here rather than in general.
    """
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)


# ── the fence: hidden from the eye, kept in the record ──────────────────────


# ── mermaid ─────────────────────────────────────────────────────────────────


def test_mermaid_treats_the_diagram_source_as_untrusted():
    js = _read(CHAT_JS)
    assert 'securityLevel: "strict"' in js


# ── the two defects measuring found ─────────────────────────────────────────


# ── prompt contract ─────────────────────────────────────────────────────────


# ── executable ──────────────────────────────────────────────────────────────


def test_the_fence_regex_removes_the_block_and_nothing_else():
    """Run the shipped regex, not a copy: a fence that survives puts the wire
    format on screen, and one that over-matches eats the answer."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    open_decl = re.search(r"const _SOURCES_OPEN_RE = .*?;", js)
    close_decl = re.search(r"const _SOURCES_CLOSE = .*?;", js)
    assert open_decl and close_decl, "the fence constants moved — re-point this guard"
    decl = type("D", (), {"group": lambda self, _n: open_decl.group(0) + "\n" + close_decl.group(0)})()
    fn = js[js.index("function stripSourcesFence") : js.index("const _CLAIM_LABEL")]
    cases = {
        "with_block": "MRR is $1.\n\n```sources\ntable: mrr\n```\n",
        "no_block": "MRR is $1.",
        "code_block_kept": "See:\n\n```sql\nSELECT 1\n```\n\n```sources\ntable: mrr\n```\n",
        # Two blocks: the earlier non-global pattern left the second on screen.
        "two_blocks": "a\n\n```sources\ntable: x\n```\n\nb\n\n```sources\ntable: y\n```\n",
        # Unterminated: not a block. Stripping to end-of-string would eat the
        # answer, and the loop must terminate.
        "unterminated_kept": "MRR is $1.\n\n```sources\ntable: mrr",
    }
    script = (
        decl.group(0)
        + "\n"
        + fn
        + f"\nprocess.stdout.write(JSON.stringify(Object.fromEntries(Object.entries({json.dumps(cases)}).map(([k,v]) => [k, stripSourcesFence(v)]))));\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["with_block"] == "MRR is $1."
    assert res["no_block"] == "MRR is $1."
    assert "```sql" in res["code_block_kept"], "an ordinary code block must survive"
    assert "table: mrr" not in res["code_block_kept"]
    assert res["two_blocks"] == "a\n\n\n\nb", res["two_blocks"]
    assert "```sources" not in res["two_blocks"], "a second block stayed on screen"
    assert res["unterminated_kept"] == "MRR is $1.\n\n```sources\ntable: mrr", (
        "an unterminated opener is not a block — stripping it would eat the answer"
    )


def _chat_js() -> str:
    import pathlib

    return (pathlib.Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "chat.js").read_text(
        encoding="utf-8"
    )


class TestEveryProvenanceBlockIsRemoved:
    """Devin Review on #1239: the pattern was not global.

    An answer that emits two provenance blocks had only the first removed,
    leaving the second on screen as a raw code fence — the wire format shown
    to the reader, which is the one thing `stripSourcesFence` exists to
    prevent.
    """

    def test_the_body_is_not_matched_with_a_regex(self):
        """The browser half of the linear-time fix.

        `[\\s\\S]*?```` rescans to end-of-string for every unterminated
        opener, so a long reply full of half-written markers cost work
        proportional to openers x length — in the reader's browser, on every
        message. Same trap fixed server-side in `app/chat/sources.py`.
        """
        js = _chat_js()
        assert "_SOURCES_FENCE_RE" not in js, "the non-greedy fence pattern is back"
        assert "_SOURCES_OPEN_RE" in js and "indexOf(_SOURCES_CLOSE" in js

    def test_every_block_is_still_removed(self):
        """The loop must not stop after the first — that was the earlier bug."""
        js = _chat_js()
        fn = js[js.index("function stripSourcesFence") : js.index("const _CLAIM_LABEL")]
        assert "for (;;)" in fn or "while" in fn, "only one block would be stripped"

    def test_an_unterminated_opener_stops_the_loop(self):
        """Otherwise a truncated answer swallows everything after it — and the
        loop would never terminate."""
        js = _chat_js()
        fn = js[js.index("function stripSourcesFence") : js.index("const _CLAIM_LABEL")]
        assert "=== -1) break" in fn


class TestAnUnsourcedFigureIsNotSilent:
    """Devin Review on #1239: the chip row bailed on the case it exists for.

    Staying silent when nothing is declared is right for a greeting — but the
    server cannot tell a figure from a sentence, which is why the row was
    silent for both. This runs after the body is in the DOM, so the client
    can tell.
    """

    def test_the_bail_out_is_conditioned_on_there_being_no_figure(self):
        js = _chat_js()
        assert "_bubbleHasFigure(bubble)" in js
        bail = [ln for ln in js.splitlines() if "!verdict.declared && claims.length === 0" in ln]
        assert bail, "the bail-out moved — re-point this guard"
        assert all("_bubbleHasFigure" in ln for ln in bail), (
            "an answer that rendered a figure with no declared source is shown as an ordinary answer"
        )

    def test_chrome_does_not_count_as_a_figure(self):
        """Every code block gets a copy BUTTON with an icon in it. A bare
        `svg, img` query matched that, so a plain answer containing a snippet
        — a greeting included — grew a "none declared" row. (Devin Review.)"""
        js = _chat_js()
        fn = js[js.index("function _bubbleHasFigure") : js.index("function renderSourcesChips")]
        assert ".msg-body" in fn, "the query must be scoped to the rendered answer"
        assert 'closest("button' in fn, "an icon inside a control still counts as a figure"

    def test_the_figure_check_covers_both_mermaid_forms(self):
        """Mermaid rendering is async — at chip time it may still be its <pre>.

        Both names matter and NEITHER is `mermaid`: the sanitized fence is
        `<pre><code class="language-mermaid">` and the rendered figure is
        `.msg-mermaid`. The check used to name `pre.mermaid` / `.mermaid`,
        which match neither, so the pre-render form this test exists to cover
        was never actually covered — a diagram-only answer read as having no
        figure at all."""
        js = _chat_js()
        fn = js[js.index("function _bubbleHasFigure") : js.index("function renderSourcesChips")]
        for sel in ("table", "svg", "code.language-mermaid", ".msg-mermaid"):
            assert sel in fn, f"figure check misses {sel}"
        assert "pre.mermaid" not in fn, "a selector that matches nothing is not coverage"


# ── the chip is the link ───────────────────────────────────────────────────
# Checking a number means opening the thing it came from, and the chip that
# names that thing rendered as a dead label — the answer's most obvious next
# click went nowhere (#1974).


def test_table_and_metric_chips_link_to_the_thing_they_name():
    """The workspace prompt asks for the REGISTRY ID on a `table:` line and the
    canonical `family/name` on a `metric:` one, which is what these two
    destinations take. An `assumption:` names nothing to open and stays a
    label."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    fn = js[js.index("function _claimHref") : js.index("function renderSourcesChips")]
    script = (
        fn
        + """
process.stdout.write(JSON.stringify({
  table: _claimHref({kind: 'table', ref: 'hr_headcount'}),
  metric: _claimHref({kind: 'metric', ref: 'headcount/active'}),
  assumption: _claimHref({kind: 'assumption', ref: 'contractors excluded'}),
  empty: _claimHref({kind: 'table', ref: ''}),
  escaped: _claimHref({kind: 'table', ref: 'a b/c?d&e'}),
}));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["table"] == "/catalog/t/hr_headcount"
    assert res["metric"] == "/semantic-layer?tab=all_metrics&q=headcount%2Factive"
    assert res["assumption"] == "", "an assumption has nothing to open"
    assert res["empty"] == ""
    assert res["escaped"] == "/catalog/t/a%20b%2Fc%3Fd%26e", (
        "the ref is model output landing in a URL — encoded, never pasted"
    )


def test_a_linked_chip_is_an_anchor_and_keeps_its_verification_state():
    js = _read(CHAT_JS)
    fn = js[js.index("function renderSourcesChips") : js.index("// ---------- Next-actions block")]
    assert 'document.createElement(href ? "a" : opensPanel ? "button" : "span")' in fn, (
        "a chip with somewhere to go is an <a> — not a span with a click handler; "
        "one with nowhere to go is a button, never an <a> with no href"
    )
    assert 'chip.className = `msg-source-chip ${state}${href ? " is-link" : ""}`' in fn, (
        "the state class must survive the link class, or the verified/unverified signal is lost"
    )
    css = _read(CHAT_CSS)
    block = css[css.index("a.msg-source-chip.is-link {") :]
    block = block[: block.index("}")]
    # NO colour declaration at all. `color: inherit` looked like the way to keep
    # the state ink and did the opposite: this selector is (0,2,1) against
    # `.msg-source-chip.is-ok`'s (0,2,0), so it won and every linked chip took
    # the surrounding text colour. The state rules are author-level and already
    # outrank the UA's anchor blue, so there is nothing to say here.
    # (Copilot review on #1985.)
    assert "color" not in block, (
        "the chip keeps its own state colour — anything said about colour here outranks the "
        "state rules and erases the verified/unverified signal"
    )


# ── assumptions: origin + why (TCRD-289) ───────────────────────────────────
# Six `assumes …` chips under one SOURCES label, and the reader could not tell
# where any of them came from or why it was made. The server now hands the
# client an `origin` (closed vocabulary) and a `why` per assumption; the
# client draws assumptions on their own row, each with an origin badge and the
# rationale underneath. These run the real renderer in node over a minimal
# DOM, so they test what is drawn — not what the source text contains.

_MINI_DOM = r"""
class El {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = "";
    this.textContent = ""; this.title = ""; this.href = ""; this.nodeType = 1;
  }
  appendChild(c) { this.children.push(c); return c; }
  // Chips that open the definition panel carry a click handler; the harness
  // records WHICH events were wired so a test can assert the handler exists
  // without a browser.
  addEventListener(type, fn) { (this.on = this.on || {})[type] = fn; }
  insertBefore(c, ref) { const i = this.children.indexOf(ref); this.children.splice(i < 0 ? this.children.length : i, 0, c); return c; }
  replaceChildren(...c) { this.children = []; c.forEach((x) => this.appendChild(x)); }
  setAttribute(k, v) { this.attrs = this.attrs || {}; this.attrs[k] = String(v); }
  getAttribute(k) { return (this.attrs || {})[k] ?? null; }
  // The collapsed assumptions row reads its own state back off the DOM
  // rather than closing over a `let`, so the harness has to answer both.
  get classList() {
    const self = this;
    const words = () => self.className.split(/\s+/).filter(Boolean);
    const write = (w) => { self.className = w.join(" "); };
    return {
      contains: (c) => words().includes(c),
      add: (c) => { if (!words().includes(c)) write([...words(), c]); },
      remove: (c) => write(words().filter((x) => x !== c)),
      toggle: (c, force) => {
        const want = force === undefined ? !words().includes(c) : force;
        want ? write([...new Set([...words(), c])]) : write(words().filter((x) => x !== c));
        return want;
      },
    };
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  closest() { return null; }
  get text() {
    return this.nodeType === 3 ? this.textContent
      : (this.children.length ? this.children.map((c) => c.text).join(" ") : this.textContent);
  }
  toJSON() {
    if (this.nodeType === 3) return { text: this.textContent };
    return { tag: this.tagName, cls: this.className, title: this.title, href: this.href,
             attrs: this.attrs || {}, hidden: !!this.hidden, on: Object.keys(this.on || {}),
             text: this.text, children: this.children.map((c) => c.toJSON()) };
  }
}
const document = {
  createElement: (t) => new El(t),
  createTextNode: (s) => { const n = new El("#text"); n.nodeType = 3; n.textContent = String(s); return n; },
};
// The chip's category glyph and the row's "+N more" control come from the
// shared helpers, which live outside the slice this harness evals. Stubbed to
// the shape the renderer uses: an icon element, and the [meta, button] pair.
function iconEl(name) { const i = new El("svg"); i.className = "icon-" + name; return i; }
// The citation panel lives in its own module (chat_citation_panel.js) and is
// imported, so the slice this harness evals does not carry it. Stubbed to the
// shape renderSourcesChips uses: the kind set it asks, and an opener that
// reports it accepted the claim.
const CITATION_PANEL_KINDS = new Set(["table", "metric", "glossary", "document"]);
const _panelOpened = [];
function openCitationPanel(claim) { _panelOpened.push(claim); return true; }
function _expandInPlace({ paint, expandLabel }) {
  paint(false);
  const b = new El("button");
  b.className = "msg-source-more";
  b.textContent = expandLabel;
  return [null, b];
}
"""


def _render(verdict: dict) -> list[dict]:
    """Run renderSourcesChips over a fake bubble; return the rows it appended."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    fn = js[js.index("const _CLAIM_LABEL") : js.index("// ---------- Next-actions block")]
    script = (
        _MINI_DOM
        + fn
        + f"""
const bubble = new El("div");
renderSourcesChips(bubble, {json.dumps(verdict)});
process.stdout.write(JSON.stringify(bubble.children.map((c) => c.toJSON())));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _find(node: dict, cls: str) -> list[dict]:
    """Every descendant carrying `cls`, depth-first.

    Recursive rather than one-level because both rows nest, and differently:
    the provenance row wraps its chips in `.msg-sources-list` so the
    cap/"+N more" control can repaint them without disturbing the label, and
    the assumptions row wraps its LABEL in the toggle button it became when
    the row started life collapsed. A helper that knew either shape would
    have to be re-taught by the next one."""
    out = []
    for c in node.get("children", []):
        if cls in c.get("cls", ""):
            out.append(c)
        else:
            out.extend(_find(c, cls))
    return out


def _chips(row: dict) -> list[dict]:
    """Every chip in a row. Chips never nest, so recursion cannot double."""
    return _find(row, "msg-source-chip")


_ASSUMPTION = {
    "kind": "assumption",
    "ref": "signed date proxied by OPPORTUNITY_CLOSE_DATE",
    "verified": None,
    "origin": "data",
    "why": "no executed-SOW date exists in the CRM",
}


@pytest.mark.parametrize(
    ("origin", "label"),
    [
        ("user", "from your question"),
        ("definition", "from a definition"),
        ("data", "data gap"),
        ("judgment", "own judgment"),
    ],
)
def test_every_origin_in_the_vocabulary_has_reader_facing_copy(origin, label):
    (row,) = _render({"declared": True, "claims": [{**_ASSUMPTION, "origin": origin}]})
    (chip,) = _chips(row)
    badge = next(c for c in chip["children"] if "msg-source-origin" in c["cls"])
    assert badge["text"] == label
    assert f"is-origin-{origin}" in badge["cls"]


def test_the_client_vocabulary_is_the_servers():
    """`_ASSUMPTION_ORIGIN` in chat.js and `ASSUMPTION_ORIGINS` in
    app/chat/sources.py are one contract written twice. The server normalizes,
    the client labels; a value one knows and the other does not is a badge
    that never appears or a badge with no copy."""
    from app.chat.sources import ASSUMPTION_ORIGINS

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    fn = js[js.index("const _ASSUMPTION_ORIGIN = {") : js.index("const _ASSUMPTION_ORIGIN_UNSTATED")]
    out = subprocess.run(
        [node, "-e", fn + "process.stdout.write(JSON.stringify(Object.keys(_ASSUMPTION_ORIGIN)));"],
        capture_output=True,
        text=True,
    )
    assert out.returncode == 0, out.stderr
    assert sorted(json.loads(out.stdout)) == sorted(ASSUMPTION_ORIGINS)


# ── documents are provenance, not assumptions ──────────────────────────────
# The reader's half of the same fix: with `document:` in the vocabulary, a
# fact-graph answer's citations belong in the row headed "Sources" — the row
# that was saying "none declared" directly above five named PDFs, because
# provenance was judged on tables and metrics and the model's only legal slot
# for a filename was `assumption:`.

_DOCUMENT = {"kind": "document", "ref": "Q3_Board_Review.pdf", "verified": True}


def test_an_answer_citing_only_documents_does_not_say_none_declared():
    """The defect verbatim: five cited PDFs under the words "none declared".
    A document is a declared source, so the empty state must not fire."""
    rows = _render({"declared": True, "claims": [_DOCUMENT, {"kind": "document", "ref": "b.docx", "verified": True}]})
    texts = [c["text"].strip() for c in _chips(rows[0])]
    assert "none declared" not in texts
    assert texts == ["Q3_Board_Review.pdf", "b.docx"]


def test_an_unresolved_document_chip_is_a_button_not_a_dead_link():
    """#1974's rule is that a chip links when its ref identifies a page. A
    bare filename does not — document detail is `/library/{slug}/f/{file_id}`,
    and the client knows neither the collection slug nor the file id. Server
    resolution (`app/chat/document_links.py`) is what can turn a `document:`
    citation into one of those; absent a `url` from the server, the chip must
    never become a link to a guess.

    It is no longer a dead LABEL either (#2258). A reader was left with a chip
    that did nothing and no reason why; the citation panel can now say the
    reason ("either nothing here is named that, or the name matches more than
    one file"), so the chip is a button — something to press, with no href
    pretending it goes somewhere."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    fn = js[js.index("function _claimHref") : js.index("function renderSourcesChips")]
    script = (
        fn
        + """
process.stdout.write(JSON.stringify({
  document: _claimHref({kind: 'document', ref: 'Q3_Board_Review.pdf'}),
  table: _claimHref({kind: 'table', ref: 'orders'}),
}));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["document"] == "", "an unresolved filename does not identify a page"
    assert res["table"] == "/catalog/t/orders", "the kinds that DO resolve still link"

    rows = _render({"declared": True, "claims": [_DOCUMENT]})
    (chip,) = _chips(rows[0])
    assert chip["tag"] == "button" and not chip["href"], "pressable, but never a link to a guess"
    assert "is-link" not in chip["cls"]
    assert "click" in chip["on"], "the panel is the only thing that can explain a chip with no destination"


def test_the_client_knows_every_kind_the_server_can_send():
    """`_CLAIM_LABEL` is what the aria-label is built from — a kind missing
    from it renders its raw wire word to a screen reader. Pinned against the
    server's vocabulary so neither can gain a kind the other never heard of,
    the same contract `test_the_client_vocabulary_is_the_servers` keeps for
    assumption origins."""
    import re as _re

    from app.chat.sources import CLAIM_KINDS, DERIVED_KINDS, RECORD_KINDS, VERIFIABLE_KINDS

    js = _read(CHAT_JS)
    label = _re.search(r"const _CLAIM_LABEL = \{(.*?)\};", js, _re.DOTALL)
    assert label
    client_kinds = set(_re.findall(r"(\w+):", label.group(1)))
    assert set(CLAIM_KINDS) == client_kinds, "the client's claim vocabulary and the server's have drifted"
    # Every checkable or derived kind also needs a glyph; assumptions
    # deliberately have none.
    icon = _re.search(r"const _CLAIM_ICON = \{(.*?)\};", js, _re.DOTALL)
    assert icon
    assert set(_re.findall(r"(\w+):", icon.group(1))) == set(VERIFIABLE_KINDS | DERIVED_KINDS | RECORD_KINDS)


# ── the assumptions row opens closed ───────────────────────────────────────
# An assumption is what you check when you doubt the number, not something you
# read on the way past it. Expanded it was the tallest thing under the answer —
# five full-width pills at 43px, mono, filled — which put the method caveats
# above the answer's own provenance in the reading order. So the row starts
# collapsed, and the label is the control that opens it.


def test_the_hidden_list_can_actually_be_hidden():
    """The half a DOM test cannot see, and the one that shipped broken.

    The JS sets `hidden` correctly either way, so every structural test above
    passes whether or not the row actually collapses — only real CSS decides.
    Two ways it can be defeated, and both were live at some point here:

    1. The list borrowing `.msg-sources-list`, which is `display: contents`.
       An element that generates no box has no box to hide, so `hidden` is
       inert on it.
    2. Any author `display` on the list at all. It beats the UA stylesheet's
       `[hidden] { display: none }` on cascade ORIGIN — no specificity on the
       author rule changes that — so the row opens expanded with `hidden`
       set and ignored.

    So: the list must not carry the shared class, and the `[hidden]`
    companion rule must be present to survive a later `display:` being added.
    """
    js = _read(CHAT_JS)
    assert 'alist.className = "msg-assumptions-list";' in js, (
        "the assumptions list must not borrow `msg-sources-list` — that class is "
        "`display: contents`, which `hidden` cannot suppress"
    )
    css = _code_only(_read(CHAT_CSS))
    shared = re.search(r"\.msg-sources-list \{(.*?)\}", css, re.DOTALL)
    assert shared and "display: contents" in shared.group(1), "re-point this guard"
    own = re.search(r"\.msg-assumptions-list \{(.*?)\}", css, re.DOTALL)
    assert own and "display" not in own.group(1), (
        "an author `display` here outranks the UA [hidden] rule on cascade origin"
    )
    assert re.search(r"\.msg-assumptions-list\[hidden\] \{\s*display: none", css), (
        "without an explicit `.msg-assumptions-list[hidden] { display: none }` a later "
        "`display:` on the rule above silently re-breaks the collapse"
    )


# ── a glossary term is a citation, not a caveat (#2258) ────────────────────
# The vocabulary had no word for a governed business term, so a term the
# answer leaned on could only surface as `assumption: … | origin: definition`
# — a citation filed as a caveat about method, which is the category error
# the prompt already warns about for a file. These run the real server parser
# into the real renderer: the block goes in, a chip comes out.


def test_every_reference_chip_opens_beside_the_answer_and_keeps_its_link():
    """#2258: checking what a number was measured by — or what is actually in
    the table it came from — used to cost the reader their place in the
    conversation. Every REFERENCE chip now opens the thing it names in a panel
    (tests/test_chat_citation_panel.py covers what it reads and renders); an
    `assumption:` is not a reference, names nothing to open, and stays a plain
    label with no handler on it.

    Asserted on the rendered chips, not on the source: the handler is what
    makes the difference, and every reference chip is an <a> either way.
    """
    rows = _render(
        {
            "declared": True,
            "claims": [
                {"kind": "metric", "ref": "headcount/active", "verified": True},
                {"kind": "glossary", "ref": "Full-time equivalent", "verified": True},
                {"kind": "table", "ref": "hr_headcount", "verified": True},
                {"kind": "document", "ref": "Q3.pdf", "verified": True, "url": "/library/board/f/cf_1"},
                _ASSUMPTION,
            ],
        }
    )
    opens = {c["text"].strip(): c for c in _chips(rows[0])}
    for ref in ("headcount/active", "Full-time equivalent", "hr_headcount", "Q3.pdf"):
        chip = opens[ref]
        assert chip["tag"] == "a" and chip["href"], "the href stays — cmd-click must still open the page"
        assert "click" in chip["on"], f"{ref} must open beside the answer"
    (assumption,) = _chips(rows[1])
    assert assumption["tag"] == "span" and "click" not in assumption["on"]


# ── artifacts (#2983) ─────────────────────────────────────────────────────
# An answer built from a dashboard sat under "none declared" and named the
# dashboard by its opaque id in inline code. The server now derives an
# `artifact` claim from the turn's own artifact_read / artifact_query calls
# (app/chat/artifact_sources.py) — title, reader link, version, and for live
# data the query and its "data as of" — and the client draws it as a link
# with the TITLE on its face. The title is author text: a text node, never
# markup.

_ARTIFACT = {
    "kind": "artifact",
    "ref": "PuPZvpKxgXUJ6EZCa7TnM3O5",
    "verified": True,
    "title": "Infra cost, last 6 months",
    "url": "https://artifacts.example.com/p/shr_1",
    "share_id": "shr_1",
    "version": 2,
    "query": None,
    "refreshed_at": None,
}


def test_a_hostile_title_is_text_never_markup():
    hostile = dict(_ARTIFACT, title='<img src=x onerror=alert(1)> "Proposal"')
    rows = _render({"declared": False, "claims": [hostile]})
    (chip,) = _chips(rows[0])
    text_nodes = [c for c in chip["children"] if "text" in c and "tag" not in c]
    assert text_nodes[0]["text"] == '<img src=x onerror=alert(1)> "Proposal"'
    assert not any(c.get("tag") == "img" for c in chip["children"])


def test_a_link_that_is_not_http_is_dropped():
    """The URL is server-built, but the chip still refuses anything that is
    not an absolute http(s) link — the same rule the Discussing line keeps."""
    rows = _render({"declared": False, "claims": [dict(_ARTIFACT, url="javascript:alert(1)")]})
    (chip,) = _chips(rows[0])
    assert chip["tag"] == "span" and not chip["href"]


def test_the_artifact_role_vocabulary_is_the_servers():
    """`_ARTIFACT_ROLE` in chat.js and `_ROLE_ORDER` in
    app/chat/artifact_sources.py are one contract written twice."""
    from app.chat import artifact_sources as mod

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    fn = js[js.index("const _ARTIFACT_ROLE = {") : js.index("function _artifactRow")]
    out = subprocess.run(
        [node, "-e", fn + "process.stdout.write(JSON.stringify(Object.keys(_ARTIFACT_ROLE)));"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    assert sorted(json.loads(out.stdout)) == sorted(mod._ROLE_ORDER)


# The safety net for the answer TEXT: a bare id in inline code that IS one of
# this turn's artifact sources becomes a link carrying the title. Run against
# a bubble that answers querySelectorAll, since the shared mini-DOM does not.


# ── the "Artifacts in this conversation" strip ────────────────────────────

_STRIP_DOM = r"""
function _showBesideChatButton() { return null; }
class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.className = ""; this.textContent = ""; this.hidden = false; this.attrs = {}; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...c) { this.children = c.slice(); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  get text() { return this.children.length ? this.children.map((c) => c.text).join(" ") : this.textContent; }
  toJSON() { return { tag: this.tagName, cls: this.className, href: this.href, target: this.target, rel: this.rel, text: this.text, hidden: this.hidden, attrs: this.attrs, children: this.children.map((c) => c.toJSON()) }; }
}
const IDS = { "chat-artifacts": new El("div"), "chat-artifacts-list": new El("span"), "chat-artifacts-more": new El("button") };
IDS["chat-artifacts"].hidden = true; IDS["chat-artifacts-more"].hidden = true;
const $ = (id) => IDS[id];
const document = { createElement: (t) => new El(t) };
const SUBJECT_TITLE_MAX = 120;
"""


def _run_strip(items, *, click: int = 0) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    fn = js[js.index("const _ARTIFACTS_VISIBLE") : js.index("// ---------- end artifacts strip")]
    fn += js[js.index("function _artifactHref") : js.index("function _artifactName")]
    script = (
        _STRIP_DOM
        + fn
        + f"""
_syncArtifactsStrip({json.dumps(items)});
for (let i = 0; i < {click}; i++) IDS["chat-artifacts-more"].onclick();
process.stdout.write(JSON.stringify({{ strip: IDS["chat-artifacts"].toJSON(), list: IDS["chat-artifacts-list"].toJSON(), more: IDS["chat-artifacts-more"].toJSON() }}));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_ROW = {
    "artifact_id": "art2",
    "share_id": "shr_2",
    "title": "<img src=x onerror=alert(1)> Proposal",
    "url": "https://artifacts.example.com/p/shr_2",
    "version": 5,
    "roles": ["commented", "read"],
    "new_version": None,
    "comment_url": "https://artifacts.example.com/p/shr_2/review",
}


def test_the_strip_lists_each_artifact_with_its_title_version_and_roles():
    out = _run_strip(
        [
            _ROW,
            dict(
                _ROW,
                artifact_id="art1",
                title="Infra cost",
                url="https://artifacts.example.com/p/shr_1",
                roles=["discussed", "read"],
                version=2,
                comment_url=None,
            ),
        ]
    )
    assert out["strip"]["hidden"] is False and out["more"]["hidden"] is True
    first, second = out["list"]["children"]
    title = first["children"][0]
    assert title["tag"] == "a" and title["href"] == "https://artifacts.example.com/p/shr_2"
    assert title["text"] == "<img src=x onerror=alert(1)> Proposal", "the title is a text node"
    assert not any(c["tag"] == "img" for c in first["children"])
    assert first["children"][1]["text"] == "v5"
    roles = [c for c in first["children"] if "cloud-chat-artifact-role" in c["cls"]]
    assert [r["text"] for r in roles] == ["commented", "read"]
    assert roles[0]["tag"] == "a" and roles[0]["href"] == "https://artifacts.example.com/p/shr_2/review"
    assert [r["text"] for r in second["children"] if "cloud-chat-artifact-role" in r["cls"]] == ["discussed", "read"]


def test_an_explicit_empty_list_clears_a_drawn_strip_and_the_live_frame_applies_it():
    """Review on #3017: when the last artifact use leaves the window the
    server now stamps `[]` on the final assistant frame; the client must
    treat that as "clear", not "leave alone" — the strip drawn by the
    previous answer goes, as a reload would show."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    js = _read(CHAT_JS)
    fn = js[js.index("const _ARTIFACTS_VISIBLE") : js.index("// ---------- end artifacts strip")]
    fn += js[js.index("function _artifactHref") : js.index("function _artifactName")]
    script = (
        _STRIP_DOM
        + fn
        + f"""
_syncArtifactsStrip({json.dumps([_ROW, dict(_ROW, artifact_id="a3", title="Three"), dict(_ROW, artifact_id="a4", title="Four")])});
const drawn = {{ hidden: IDS["chat-artifacts"].hidden, rows: IDS["chat-artifacts-list"].toJSON().children.length, more: IDS["chat-artifacts-more"].hidden }};
_syncArtifactsStrip([]);
const cleared = {{ hidden: IDS["chat-artifacts"].hidden, rows: IDS["chat-artifacts-list"].toJSON().children.length, more: IDS["chat-artifacts-more"].hidden }};
process.stdout.write(JSON.stringify({{ drawn, cleared }}));
"""
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["drawn"] == {"hidden": False, "rows": 2, "more": False}
    assert res["cleared"] == {"hidden": True, "rows": 0, "more": True}
    # The live `assistant_message` handler hands ANY array to the strip —
    # an empty one included; only a frame WITHOUT the field leaves it alone.
    assert "if (frame && Array.isArray(frame.artifacts)) _syncArtifactsStrip(frame.artifacts);" in js
    assert "frame.artifacts.length" not in js, "an empty list is a clear, never skipped for being empty"


def test_a_non_http_link_leaves_the_title_unlinked():
    out = _run_strip([dict(_ROW, url="javascript:alert(1)", comment_url="data:text/html,x")])
    (row,) = out["list"]["children"]
    assert row["children"][0]["tag"] == "span"
    roles = [c for c in row["children"] if "cloud-chat-artifact-role" in c["cls"]]
    assert roles[0]["tag"] == "span"


def test_the_strip_says_which_window_it_covers():
    """review on #3017: the strip covers the conversation's newest
    ARTIFACTS_WINDOW messages, not necessarily all of it — the label's
    tooltip says so, pinned to the server's number."""
    from app.api.chat import ARTIFACTS_WINDOW

    html = _read(CHAT_HTML)
    label = re.search(r'<span class="cloud-chat-artifacts-label"[^>]*title="([^"]+)"', html)
    assert label, "the strip label carries a tooltip"
    assert f"most recent {ARTIFACTS_WINDOW} messages" in label.group(1)


def test_a_text_answer_with_no_source_shows_no_sources_row():
    """A "Sources · none declared" row under a plain text answer read as jargon. The
    absence is still said under a figure, the case it exists for."""
    rows = _render({"declared": True, "claims": [_ASSUMPTION]})
    assert [r["cls"] for r in rows] == ["msg-sources is-assumptions is-collapsed"]
    assert not _find({"children": rows}, "is-none")
