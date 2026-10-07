"""`js/issue_markdown.js` — the comment-thread markdown renderer on
/me/issues and /admin/issues.

These are BEHAVIOURAL tests, not source-shape ones: the shipped file is
loaded into node against a ~40-line stand-in for the four DOM calls it makes
(`createElement`, `createTextNode`, `createDocumentFragment`, `appendChild`,
`setAttribute`, `textContent`), rendered, and the resulting node tree
serialized to JSON. That matters more here than anywhere else in this page's
suite — a grep can tell you the word "javascript" appears in a guard, it
cannot tell you a `javascript:` URL never reaches an `href`. The repo carries
no jsdom, hence the stand-in; the node-executes-the-shipped-source pattern
itself is tests/test_tour_pure_functions.py's.

The one thing still asserted on source text is the absence of `innerHTML`,
which is a property of the FILE rather than of any single render.
"""

from __future__ import annotations

import functools
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests.helpers.unsafe_urls import UNSAFE_DESTINATIONS

ROOT = Path(__file__).resolve().parents[1]
MARKDOWN_JS = ROOT / "app" / "web" / "static" / "js" / "issue_markdown.js"
PAGES_JS = ROOT / "app" / "web" / "static" / "js" / "issue_pages.js"
PAGES_CSS = ROOT / "app" / "web" / "static" / "css" / "issue_pages.css"

# Exactly the DOM surface issue_markdown.js and issue_pages.js's `el()` touch,
# and nothing else — a richer fake would let the renderer lean on something a
# browser gives it for free and this suite would never notice.
#
# Deliberately NOT tests/fixtures/dom_shim.js, which is the full-fat fake for
# modules that need classList, events and querySelector. It also implements an
# `innerHTML` setter, and a file whose central claim is that it never touches
# innerHTML should not be tested against a DOM that offers one.
DOM_SHIM = """
function Txt(value) { this.nodeType = 3; this.data = String(value); }
function Frag() { this.nodeType = 11; this.childNodes = []; }
function Elem(tag) { this.nodeType = 1; this.tagName = String(tag).toUpperCase();
                     this.attrs = {}; this.childNodes = []; }

function adopt(parent, node) {
  if (node instanceof Frag) {
    node.childNodes.forEach(function (c) { parent.childNodes.push(c); });
    node.childNodes = [];
    return node;
  }
  parent.childNodes.push(node);
  return node;
}
Frag.prototype.appendChild = function (n) { return adopt(this, n); };
Elem.prototype.appendChild = function (n) { return adopt(this, n); };
Elem.prototype.setAttribute = function (k, v) { this.attrs[String(k)] = String(v); };
Elem.prototype.getAttribute = function (k) {
  return Object.prototype.hasOwnProperty.call(this.attrs, String(k)) ? this.attrs[String(k)] : null;
};
Elem.prototype.replaceChild = function (n, old) {
  var at = this.childNodes.indexOf(old);
  if (at < 0) throw new Error("replaceChild: not a child");
  this.childNodes[at] = n;
  return old;
};
// Kept, not invoked, so a test can fire the handler the renderer registers —
// which is the only way to see the attachment fallback without a network.
Elem.prototype.addEventListener = function (type, fn) {
  (this.listeners = this.listeners || {})[String(type)] = fn;
};
Object.defineProperty(Elem.prototype, "textContent", {
  get: function () { return flatten(this); },
  // The empty string leaves ZERO children, which is what the spec says and
  // what `.iss-detail-body:empty::before` depends on — a stand-in that left
  // an empty text node behind would answer the empty-state question wrong.
  set: function (v) { this.childNodes = String(v) === "" ? [] : [new Txt(v)]; },
});
// Reflected onto the `class` attribute, as a real element does — the shim
// also stands in for issue_pages.js's `el()`, which sets `className`.
Object.defineProperty(Elem.prototype, "className", {
  get: function () { return this.attrs["class"] || ""; },
  set: function (v) { this.attrs["class"] = String(v); },
});

function flatten(node) {
  if (node.nodeType === 3) return node.data;
  return node.childNodes.map(flatten).join("");
}

globalThis.document = {
  createElement: function (t) { return new Elem(t); },
  createTextNode: function (v) { return new Txt(v); },
  createDocumentFragment: function () { return new Frag(); },
};

function tree(node) {
  if (node.nodeType === 3) return node.data;
  var out = {
    tag: node.nodeType === 11 ? "#fragment" : node.tagName.toLowerCase(),
    children: node.childNodes.map(tree),
  };
  if (node.attrs && Object.keys(node.attrs).length) out.attrs = node.attrs;
  return out;
}
"""


def _node_run(script: str, timeout_s: float | None = None) -> str:
    """Run `script` on node and return its stdout.

    The script goes in a FILE, never `node -e`. `-e` puts the whole thing in
    the process arguments, and Linux caps a single argument at 128 KB
    (MAX_ARG_STRLEN) — the hostile-input corpus below is larger than that, so
    `-e` failed on CI with "Argument list too long" while passing locally on
    macOS, whose limit is higher."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "run.js"
        path.write_text(script, encoding="utf-8")
        out = subprocess.run([node, str(path)], capture_output=True, text=True, check=False, timeout=timeout_s)
    assert out.returncode == 0, out.stderr
    return out.stdout


def render(source: str) -> dict:
    """The shipped renderer's output for `source`, as a JSON node tree."""
    script = (
        DOM_SHIM
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "\nvar out = globalThis.AgnesIssueMarkdown.render("
        + json.dumps(source)
        + ");\nprocess.stdout.write(JSON.stringify(tree(out)));\n"
    )
    return json.loads(_node_run(script))


def walk(node):
    """Every ELEMENT in the tree, in document order (the fragment aside)."""
    if isinstance(node, str):
        return
    if node["tag"] != "#fragment":
        yield node
    for child in node["children"]:
        yield from walk(child)


def tags(node) -> list[str]:
    return [element["tag"] for element in walk(node)]


def elements(node, tag: str) -> list[dict]:
    return [element for element in walk(node) if element["tag"] == tag]


def text_of(node) -> str:
    """All text in the tree, concatenated — what a reader actually sees."""
    if isinstance(node, str):
        return node
    return "".join(text_of(child) for child in node["children"])


# ── Each supported element renders to the right node type ─────────────────


def test_a_link_becomes_an_anchor_carrying_its_destination():
    tree_ = render("See [our docs](https://example.com/docs) for more.")
    anchors = elements(tree_, "a")
    assert len(anchors) == 1
    assert anchors[0]["attrs"]["href"] == "https://example.com/docs"
    assert text_of(anchors[0]) == "our docs"
    assert text_of(tree_) == "See our docs for more."


def test_links_open_in_a_new_tab_and_cannot_reach_back():
    """Decided, not inherited: the drawer holds an unsent reply in a
    textarea, and a same-tab navigation throws it away. `noopener` denies the
    opened page `window.opener`; `noreferrer` keeps this instance's own URL
    off the wire when the destination was chosen by someone outside it."""
    anchor = elements(render("[x](https://example.com/)"), "a")[0]
    assert anchor["attrs"]["target"] == "_blank"
    assert set(anchor["attrs"]["rel"].split()) == {"noopener", "noreferrer"}


def test_bold_italic_and_inline_code_get_their_own_elements():
    tree_ = render("A **bold** and *italic* and `code` line.")
    assert tags(tree_) == ["p", "strong", "em", "code"]
    assert text_of(elements(tree_, "strong")[0]) == "bold"
    assert text_of(elements(tree_, "em")[0]) == "italic"
    assert text_of(elements(tree_, "code")[0]) == "code"


def test_underscores_are_emphasis_but_not_inside_a_word():
    assert tags(render("an _emphasised_ word")) == ["p", "em"]
    assert tags(render("snake_case_name stays")) == ["p"]


def test_a_fenced_block_becomes_pre_code_with_its_body_intact():
    tree_ = render("Try:\n\n```sh\nagnes pull --all\nagnes query 'SELECT 1'\n```")
    assert tags(tree_) == ["p", "pre", "code"]
    assert text_of(elements(tree_, "pre")[0]) == "agnes pull --all\nagnes query 'SELECT 1'"


def test_bullets_and_numbers_become_ul_and_ol_with_one_li_each():
    assert tags(render("- one\n- two\n- three")) == ["ul", "li", "li", "li"]
    assert tags(render("1. one\n2. two")) == ["ol", "li", "li"]


def test_an_indented_bullet_nests_rather_than_flattening():
    tree_ = render("- one\n- two\n  - nested\n- three")
    outer = elements(tree_, "ul")[0]
    assert len(outer["children"]) == 3, "the nested item must not become a fourth sibling"
    assert tags(outer["children"][1]) == ["li", "ul", "li"]


def test_a_soft_line_break_stays_a_newline_in_the_text():
    """Not a <br>: `.iss-comment-body` is `white-space: pre-wrap`, which is
    what renders the newline — and what keeps the degraded path (renderer
    absent, body set as plain textContent) looking identical."""
    tree_ = render("first line\nsecond line")
    assert tags(tree_) == ["p"]
    assert text_of(tree_) == "first line\nsecond line"
    assert "white-space: pre-wrap" in PAGES_CSS.read_text(encoding="utf-8")


# ── The dialect table, one fixture per construct ──────────────────────────
#
# docs/superpowers/specs/2026-09-21-issue-comment-formatting-design.md is the
# contract, and this is the renderer's half of it: markdown in, DOM out, one
# case per tier-1 row. The emitter on the other side of the push asserts the
# same table against its own output, and neither side asserts anything about
# the other's code — which is what makes the two agreeing a fact rather than a
# hope. A row added there without a case here is the drift the table exists to
# stop.


def test_a_heading_of_any_level_is_one_visual_step():
    """Six scales inside a comment card would put page-scale type in a drawer,
    and the level the agent picked in the tracker carries nothing the reporter
    needs. h4 and not h1 is also the right outline: the drawer is h2 (the
    report title) then h3 (Comments), so a comment's heading sits one step
    under the section holding it."""
    for source in ("# One", "## Two", "###### Six"):
        tree_ = render(source)
        assert tags(tree_) == ["h4"], source
    assert text_of(render("## Steps to reproduce")) == "Steps to reproduce"


def test_a_closing_run_of_hashes_is_decoration_and_not_content():
    assert text_of(render("## Steps ##")) == "Steps"
    assert text_of(render("### ###")) == ""


def test_hashes_without_a_space_are_not_a_heading():
    """Every "#2643" in a bug report would otherwise become one."""
    assert tags(render("#2643 is the issue")) == ["p"]
    assert text_of(render("#2643 is the issue")) == "#2643 is the issue"


def test_a_heading_interrupts_a_paragraph():
    """A tracker emits its heading on the line after the prose as often as
    after a blank one, and a heading a paragraph swallowed is invisible."""
    assert tags(render("some prose\n## Steps")) == ["p", "h4"]


def test_a_blockquote_becomes_a_blockquote_and_keeps_its_blocks():
    tree_ = render("> quoted line\n> second line")
    assert tags(tree_) == ["blockquote", "p"]
    assert text_of(tree_) == "quoted line\nsecond line"


def test_a_panel_arrives_as_a_quote_led_by_a_bold_label():
    """Tier 2: a panel is not a construct of its own here. It arrives already
    spelled as a blockquote whose first inline is bold, and rendering it as a
    box would put a second card inside a comment card."""
    tree_ = render("> **Info**: the export runs nightly.")
    assert tags(tree_) == ["blockquote", "p", "strong"]
    assert text_of(elements(tree_, "strong")[0]) == "Info"


def test_a_line_without_a_marker_ends_the_quote_rather_than_joining_it():
    """No lazy continuation: every line of a quote carries its own `>`, which
    is what the emitter on the other side writes."""
    tree_ = render("> quoted\nloose line")
    assert tags(tree_) == ["blockquote", "p", "p"]
    assert text_of(elements(tree_, "blockquote")[0]) == "quoted"


@pytest.mark.parametrize("source", ["---", "***", "___", "- - -", "  ---"])
def test_a_thematic_break_becomes_an_hr(source: str):
    assert tags(render(source)) == ["hr"]


def test_a_rule_between_two_paragraphs_separates_them():
    assert tags(render("before\n\n---\n\nafter")) == ["p", "hr", "p"]


def test_words_over_dashes_are_a_paragraph_and_a_rule_not_a_heading():
    """Setext headings are not in the dialect. The emitter writes ATX, so this
    shape only arrives from someone typing it by hand — and `---` is read as
    the thematic break it also is, which draws a line under the words that is
    close enough to what they meant."""
    tree_ = render("Steps\n---")
    assert tags(tree_) == ["p", "hr"]
    assert text_of(tree_) == "Steps"


def test_strikethrough_becomes_del():
    tree_ = render("~~was wrong~~ now right")
    assert tags(tree_) == ["p", "del"]
    assert text_of(elements(tree_, "del")[0]) == "was wrong"
    assert text_of(tree_) == "was wrong now right"


@pytest.mark.parametrize("source", ["~one~", "a ~~~three~~~ b", "~~unclosed", "a ~~ b"])
def test_a_tilde_run_that_is_not_a_pair_of_two_stays_literal(source: str):
    """GFM's tilde run is EXACTLY two: one is not a mark and three is not a
    longer one. Anything else is the renderer's usual answer — its own text.

    The three-tilde case is written mid-line on purpose: at the start of one,
    `~~~` is a code FENCE and was long before strikethrough existed. That
    ordering is CommonMark's and is not disturbed here."""
    tree_ = render(source)
    assert "del" not in tags(tree_)
    assert text_of(tree_) == source


def test_a_tilde_fence_still_opens_a_code_block():
    """Strikethrough must not have quietly taken `~~~` away from the fence it
    already was: a block opener wins over an inline mark, as CommonMark has
    it, and a tracker emits tilde fences for code containing backticks."""
    tree_ = render("~~~\nnot ~~struck~~\n~~~")
    assert tags(tree_) == ["pre", "code"]
    assert text_of(tree_) == "not ~~struck~~"


def test_a_task_list_renders_a_mark_and_never_a_control():
    """Ticking a box here would reach nothing: there is no write path back to
    the tracker for it, and a control that does nothing is worse than a mark
    that says nothing. So no <input>, no `checked`, and no `disabled` either —
    a disabled checkbox still looks clickable."""
    tree_ = render("- [ ] not yet\n- [x] done")
    assert "input" not in tags(tree_)
    marks = [e for e in walk(tree_) if (e.get("attrs") or {}).get("class") == "iss-task-mark"]
    assert [text_of(m) for m in marks] == ["\u2610", "\u2611"]
    # The glyph IS the state, so a screen reader must be told what it means
    # rather than left to read "ballot box" aloud.
    assert [m["attrs"]["aria-label"] for m in marks] == ["not done", "done"]
    assert [m["attrs"]["role"] for m in marks] == ["img", "img"]
    assert text_of(tree_).endswith("done")


def test_the_task_marker_is_taken_off_the_text():
    """The whole defect this row fixes: `ITEM` matched `- `, so a checklist
    rendered as bullets with a stray `[ ]` glued to every line."""
    assert "[ ]" not in text_of(render("- [ ] verify the export"))
    assert "verify the export" in text_of(render("- [ ] verify the export"))


def test_an_ordinary_bullet_among_the_boxes_keeps_its_bullet():
    """GFM lets one list carry both, and reading the flag off the first item
    would put a glyph on a row that never had one."""
    tree_ = render("- [x] done\n- just a bullet")
    items = elements(tree_, "li")
    assert len(items) == 2
    assert (items[0].get("attrs") or {}).get("class") == "iss-task"
    assert "class" not in (items[1].get("attrs") or {})


def test_a_bracket_without_a_space_after_it_is_not_a_task():
    """GFM requires the space, and `- [x]y` is an ordinary bullet whose text
    happens to start that way."""
    tree_ = render("- [x]not a task")
    assert elements(tree_, "li")[0].get("attrs") is None
    assert text_of(tree_) == "[x]not a task"


def test_a_loose_checklist_keeps_its_glyph_beside_its_text():
    """A blank line between items makes every item a <p>, and a block-level
    <p> after the span puts the glyph on the line ABOVE its own label. The
    mark goes inside that paragraph instead — the tight case looks right
    either way, which is exactly why it hid this."""
    items = elements(tree_ := render("- [ ] not yet\n\n- [x] done"), "li")
    assert len(items) == 2
    for item in items:
        # A blank line between items makes every one of them a <p>, so this
        # is asserted flatly rather than as one of two shapes: the glyph is
        # the paragraph's own first child, never a sibling of it.
        assert [c["tag"] for c in item["children"]] == ["p"]
        assert item["children"][0]["children"][0]["attrs"]["class"] == "iss-task-mark"
    assert text_of(tree_) == "\u2610not yet\u2611done"


def test_an_item_with_no_prose_to_sit_beside_keeps_its_glyph_on_top():
    """A task item whose first block is a nested list or a code fence has
    nothing to put the mark inside, so it stays where it was."""
    tree_ = render("- [x]\n  - nested")
    item = elements(tree_, "li")[0]
    assert item["children"][0]["attrs"]["class"] == "iss-task-mark"


def test_a_checklist_item_wrapping_onto_a_second_line_is_not_ragged():
    """A continuation aligned under the item's TEXT sits past the bullet by
    the width of the `[ ] ` the first line lost, and this renderer keeps
    indentation verbatim — so without the marker-width strip the second line
    hangs four spaces to the right of the first."""
    assert text_of(render("- [ ] first line\n      second line")) == "\u2610first line\nsecond line"


def test_a_continuation_indented_less_is_still_part_of_the_item():
    """The strip is bounded by the marker's width and never ends the item."""
    tree_ = render("- [ ] first line\n  second line")
    assert len(elements(tree_, "li")) == 1
    assert "second line" in text_of(tree_)


def test_a_rule_inside_a_list_is_a_rule_and_not_a_nested_bullet():
    """`- - -` matches the list-item pattern as well as being a thematic
    break, and `parseBlocks` settles that in the break's favour — so the
    list's own continuation loop has to settle it the same way. Otherwise
    the same three characters are an <hr> at the top of a comment and a
    nested bullet reading "-" three lines into it."""
    tree_ = render("- one\n- - -\n- two")
    assert tags(tree_) == ["ul", "li", "hr", "ul", "li"]
    assert "-" not in text_of(tree_)


def test_the_same_holds_for_the_asterisk_spelling():
    assert tags(render("* one\n* * *\n* two")) == ["ul", "li", "hr", "ul", "li"]


def test_a_pipe_table_becomes_a_table_inside_the_canonical_scroller():
    """A drawer is narrow and a table from a tracker is not, so the honest
    answer is a horizontal scroller — which is why the <table> is wrapped at
    all. Both classes are the CANONICAL ones rather than a private pair:
    `.data-table-wrap` is what carries the always-visible scrollbar and the
    "there is more this way" edge fade, and it is also what switches
    `.ds-table`'s sticky header off, which inside a drawer would otherwise
    pin to the page header. `.ds-table --dense` is what chat.js already puts
    on a markdown-emitted table, so one table reads the same way in both
    places."""
    tree_ = render("| Env | Rows |\n| --- | --- |\n| prod | 12 |\n| dev | 3 |")
    wrap = elements(tree_, "div")
    assert len(wrap) == 1
    assert wrap[0]["attrs"]["class"].split() == ["iss-md-table-wrap", "data-table-wrap"]
    assert tags(tree_)[:4] == ["div", "table", "thead", "tr"]
    assert elements(tree_, "table")[0]["attrs"]["class"].split() == ["ds-table", "ds-table--dense"]
    assert [text_of(c) for c in elements(tree_, "th")] == ["Env", "Rows"]
    assert [text_of(c) for c in elements(tree_, "td")] == ["prod", "12", "dev", "3"]
    shared = (ROOT / "app" / "web" / "static" / "style-custom.css").read_text(encoding="utf-8")
    assert ".data-table-wrap {\n    overflow-x: auto;" in shared, "the scroller is the shared one"
    assert ".data-table-wrap thead th {\n    position: static;" in shared, "and it is what unpins the header"


def test_a_table_cell_still_renders_inline_markup():
    tree_ = render("| What | How |\n| --- | --- |\n| pull | `agnes pull` |")
    assert [text_of(c) for c in elements(tree_, "code")] == ["agnes pull"]


def test_a_ragged_table_stays_rectangular():
    """GFM pads a short row and truncates a long one, so no cell lands under
    no column and no column silently loses its last cell."""
    tree_ = render("| a | b |\n| --- | --- |\n| 1 |\n| 2 | 3 | 4 |")
    rows = [r for r in elements(tree_, "tr")][1:]
    assert [len(r["children"]) for r in rows] == [2, 2]
    assert text_of(rows[0]) == "1"
    assert text_of(rows[1]) == "23"


def test_alignment_colons_are_recognised_but_not_acted_on():
    """Enough to read the delimiter row, and no further: a column that is not
    right-aligned loses no information, and a per-cell `style` attribute on
    tracker-authored content is a door this file does not open."""
    tree_ = render("| a | b |\n| :-- | --: |\n| 1 | 2 |")
    assert tags(tree_)[:2] == ["div", "table"]
    for cell in elements(tree_, "th") + elements(tree_, "td"):
        assert "style" not in (cell.get("attrs") or {})


def test_an_indented_delimiter_row_is_prose_and_not_a_table():
    """Past three spaces GFM stops reading a line as table syntax, and that
    holds for the delimiter row as much as the header. Checking only the
    header let an indented line of dashes under a line with a pipe in it
    build an empty table — and this renderer keeps indentation verbatim, so
    what disappeared was the reader's own text."""
    source = "| a | b |\n    | --- | --- |\nafter"
    tree_ = render(source)
    assert "table" not in tags(tree_)
    assert "| --- | --- |" in text_of(tree_)
    assert "after" in text_of(tree_)


def test_a_delimiter_row_indented_three_spaces_is_still_a_table():
    """Three is the limit, not two — the boundary is asserted from both
    sides so the fix is a rule rather than an off-by-one."""
    assert tags(render("| a |\n   | --- |\n| 1 |"))[:2] == ["div", "table"]


def test_a_rule_is_not_read_as_a_one_column_table():
    """"---" over "---" splits into one matching cell on each row, so without
    requiring a pipe in the header the thematic break below a rule would have
    become a table with the heading "---"."""
    assert tags(render("---\n---")) == ["hr", "hr"]


def test_a_line_with_a_pipe_and_no_delimiter_row_is_a_paragraph():
    source = "run this | that and see"
    assert tags(render(source)) == ["p"]
    assert text_of(render(source)) == source


def test_a_second_delimiter_row_does_not_split_the_table_in_two():
    """A body row is followed by a line that would be a delimiter row, and
    `tableAt` looks at the line AFTER the one it is asked about — so asking
    it about a body row made that row the HEADER of a second table, leaving
    the first with an empty body. A row ends the table only on a construct
    decided by its own line."""
    tree_ = render("| a | b |\n| --- | --- |\n| 1 | 2 |\n| --- | --- |")
    assert len(elements(tree_, "table")) == 1
    assert [text_of(c) for c in elements(tree_, "td")] == ["1", "2", "---", "---"]


def test_a_construct_ends_the_table_rather_than_being_eaten_as_a_row():
    tree_ = render("| a |\n| --- |\n| 1 |\n## After")
    assert tags(tree_)[-1] == "h4"
    assert [text_of(c) for c in elements(tree_, "td")] == ["1"]


# ── A javascript: link is neutralised ─────────────────────────────────────


@pytest.mark.parametrize("destination", UNSAFE_DESTINATIONS)
def test_an_unsafe_destination_never_becomes_a_link(destination: str):
    """No anchor at all, and the source text left standing where the link
    would have been — a reader can then see exactly what was written rather
    than a word that quietly lost its destination."""
    source = "[click me](" + destination + ")"
    tree_ = render(source)
    assert elements(tree_, "a") == []
    assert text_of(tree_) == source


def test_a_safe_destination_next_to_a_refused_one_still_renders():
    """The refusal is per link, not a whole-body bail-out."""
    tree_ = render("[bad](javascript:alert(1)) and [good](https://example.com/ok)")
    anchors = elements(tree_, "a")
    assert len(anchors) == 1
    assert anchors[0]["attrs"]["href"] == "https://example.com/ok"
    assert "[bad](javascript:alert(1))" in text_of(tree_)


def test_a_relative_destination_is_allowed():
    """It resolves inside this instance, so there is nothing to refuse."""
    assert elements(render("[chat](/chat?session=abc)"), "a")[0]["attrs"]["href"] == "/chat?session=abc"


def test_markup_in_a_body_is_text_and_never_nodes():
    tree_ = render("before <img src=x onerror=alert(1)> <script>alert(1)</script> after")
    assert tags(tree_) == ["p"]
    assert text_of(tree_) == "before <img src=x onerror=alert(1)> <script>alert(1)</script> after"


def _code_only(source: str) -> str:
    """`source` with its comments removed.

    Both files explain in prose WHY they never touch `innerHTML`, so a plain
    substring check over the whole file would fail on its own documentation.
    Line comments are only stripped when the `//` opens the line, which is
    this repo's style and sidesteps the `"//host"` string literals in
    `safeUrl`."""
    without_blocks = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return "\n".join(line for line in without_blocks.splitlines() if not line.lstrip().startswith("//"))


def test_no_inner_html_anywhere_on_these_pages():
    """The posture of this page, and the reason the renderer builds an AST
    instead of reusing chat.js's marked + sanitizer: these bodies include
    comments synced from an external tracker, written by whoever can reach
    it."""
    for path in (MARKDOWN_JS, PAGES_JS):
        assert "innerHTML" not in _code_only(path.read_text(encoding="utf-8")), path


def test_the_inner_html_guard_can_actually_fail():
    """The stripper must not be so eager that it would swallow a real
    assignment sitting next to a comment."""
    assert "innerHTML" in _code_only("/* not this */\n// nor this\nel.innerHTML = x;  // but this line stays\n")


# ── A glob pattern in backticks survives ──────────────────────────────────


def test_a_glob_in_backticks_survives_whole():
    tree_ = render("Ignore `*.csv` under `**/tmp/`.")
    spans = [text_of(c) for c in elements(tree_, "code")]
    assert spans == ["*.csv", "**/tmp/"]
    assert text_of(tree_) == "Ignore *.csv under **/tmp/."


@pytest.mark.parametrize("run", [3, 999, 1000, 1001, 2000, 2500])
def test_a_long_backtick_run_never_swallows_the_text_around_it(run: int):
    """Measuring a delimiter run with the inline scan's 1000-character cap
    read 2 000 backticks as an opener and a closer of EQUAL length, so the
    whole run became an empty code span and took the reader's text with it:
    "before <2000 backticks> after" rendered as "before  after" (#2644). Runs
    are measured in full now — the cap belongs on how far a scan SEARCHES,
    never on how long a run is."""
    source = "before " + "`" * run + " after"
    assert text_of(render(source)) == source


def test_two_unequal_runs_are_not_made_equal_by_the_cap():
    """The same fault from the closing side: a 1 000-long opener and a
    1 500-long run later are not a pair, but measured under a 1 000 cap they
    look like one, and the text between them becomes a code span while 1 000
    of the reader's backticks disappear."""
    source = "a" + "`" * 1000 + "mid" + "`" * 1500 + "b"
    assert text_of(render(source)) == source
    assert elements(render(source), "code") == []


def test_the_same_globs_unquoted_are_left_alone_too():
    """CommonMark eats asterisks here in some arrangements and no renderer
    can give them back, which is exactly why the hint points at backticks.
    What this renderer must not do is invent emphasis a delimiter run cannot
    open or close — the naive version closed on the second asterisk of the
    trailing run, swallowing half the line into italics."""
    source = "Ignore *.csv under **/tmp/"
    tree_ = render(source)
    assert tags(tree_) == ["p"]
    assert text_of(tree_) == source


def test_an_unmatched_delimiter_run_does_not_promote_italics_to_bold():
    """ "**bold* text" closes a ONE-asterisk emphasis: the opening run is two
    long, the closing run is one, and a closer shorter than its opener is not
    a closer. Dropping that length check turned the line into bold and ate
    the space after it."""
    tree_ = render("**bold* text")
    assert tags(tree_) == ["p", "em"]
    assert text_of(tree_) == "*bold text"


def test_three_delimiters_are_emphasis_inside_strong():
    """Reading only the first two delimiters of the opening run opened the
    emphasis one asterisk late and left one behind, so "***bold***" showed
    up as a stray asterisk, bold text, and another stray asterisk."""
    tree_ = render("***bold***")
    assert tags(tree_) == ["p", "em", "strong"]
    assert text_of(tree_) == "bold"


def test_indentation_inside_a_paragraph_is_preserved():
    """A pasted traceback or YAML snippet is the most common thing in a bug
    report, and its shape IS the information. The container is `pre-wrap`,
    so the newlines and the spaces both render; flattening them would make
    markdown a downgrade from the plain text it replaced."""
    source = 'Traceback:\n  File "x.py", line 3\n    raise Boom\nSee above.'
    assert text_of(render(source)) == source


# ── Only an image this instance minted is rendered ────────────────────────
#
# The allowlist is a URL SHAPE, not a host: a same-origin
# `/api/issues/<id>/attachments/<id>` path is a file that came with a support
# comment, which this instance fetched and now serves itself. Every other
# image URL keeps its source text, because an image loads without a click and
# a comment body is written by whoever can reach the customer's tracker.

MINTED = "/api/issues/iss_abc123/attachments/26793"


@pytest.mark.parametrize(
    "url",
    [
        "https://tracker.example.com/a.png",
        # This instance's own route spelled ABSOLUTELY is still refused: the
        # test is the shape, and a host test would admit any image on it.
        "https://agnes.example.com/api/issues/iss_abc123/attachments/26793",
        # Protocol-relative to somebody else, wearing the right path.
        "//evil.example/api/issues/iss_abc123/attachments/26793",
        # Nearly right, and not: a different route on this origin.
        "/api/issues/iss_abc123/screenshot",
        "/static/img/logo.png",
        # A traversal dressed as the minted shape.
        "/api/issues/../../etc/passwd/attachments/1",
    ],
)
def test_an_image_this_instance_did_not_mint_renders_as_its_own_source(url):
    """Downgrading it to a link would invent a destination the reader never
    asked to visit, so the source text stands as written."""
    source = f"![screenshot]({url})"
    tree_ = render(source)
    assert "img" not in tags(tree_)
    assert elements(tree_, "a") == []
    assert text_of(tree_) == source


def test_a_minted_attachment_renders_as_an_image():
    tree_ = render(f"![screenshot.png]({MINTED})")
    images = elements(tree_, "img")
    assert len(images) == 1
    assert images[0]["attrs"]["src"] == MINTED
    # The filename doubles as the alt text and as what a failed load shows.
    assert images[0]["attrs"]["alt"] == "screenshot.png"
    assert images[0]["attrs"]["loading"] == "lazy"


def _fail_attachment_load(times: int) -> dict:
    """Render one minted attachment and fail its load `times` times, with the
    retry timer run at once."""
    script = (
        DOM_SHIM
        + "globalThis.setTimeout = function (fn) { fn(); return 0; };\n"
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "\nvar out = globalThis.AgnesIssueMarkdown.render("
        + json.dumps(f"![screenshot.png]({MINTED})")
        + ");\n"
        # Walk to the <img>, fire what the renderer registered, then serialize.
        + """
        function fire(node) {
          if (node.tagName === "IMG" && node.listeners && node.listeners.error) {
            node.listeners.error();
            return true;
          }
          return (node.childNodes || []).some(fire);
        }
        for (var i = 0; i < """
        + str(times)
        + """; i++) fire(out);
        process.stdout.write(JSON.stringify(tree(out)));
        """
    )
    return json.loads(_node_run(script))


def test_a_first_failed_load_is_retried_not_given_up():
    """A tracker reply's files are fetched after its push is answered, so a
    thread refreshed live can show the picture before its bytes exist. The
    first 404 retries with a query that defeats the cached answer."""
    tree_ = _fail_attachment_load(times=1)
    (img,) = elements(tree_, "img")
    assert img["attrs"]["src"] == MINTED + "?retry=1"
    assert "not available" not in text_of(tree_)


def test_a_minted_attachment_that_fails_to_load_names_the_file_instead():
    """The serve route answers 404 for three states a reader cannot tell
    apart — not fetched yet, fetch failed, too large to fetch at all — so the
    fallback is the filename in plain text rather than a broken-image icon.

    The handler is fired directly: there is no network in this harness, which
    is the only reason this behaviour is reachable at all. It fires once per
    failed load, and the first few are retried (see the next test), so it is
    fired until the retries run out."""
    tree_ = _fail_attachment_load(times=6)
    assert elements(tree_, "img") == []
    assert text_of(tree_) == "screenshot.png (not available)"
    assert [e["attrs"].get("class") for e in walk(tree_) if e["tag"] == "span"] == [
        "iss-attachment-missing"
    ]


def test_a_non_image_attachment_is_a_link_to_the_same_route():
    """A file that is not an image arrives as an ordinary link, which
    `safeUrl` would refuse for being relative — so the minted shape is a
    legal destination for a link as well as for an image."""
    tree_ = render(f"[report.pdf]({MINTED})")
    anchors = elements(tree_, "a")
    assert len(anchors) == 1
    assert anchors[0]["attrs"]["href"] == MINTED
    assert text_of(tree_) == "report.pdf"


def test_the_literal_image_placeholder_is_left_exactly_as_it_arrives():
    """What a tracker comment carried before attachments were fetched. Still
    just text: nothing about this renderer treats it specially."""
    assert text_of(render("see [image] above")) == "see [image] above"


# ── Hostile input stays cheap ─────────────────────────────────────────────
#
# A comment synced from an external tracker is written by whoever can reach
# that tracker and is not bounded by the reply box's maxlength, so every
# scan in the renderer has to be bounded. Each input below took SECONDS
# before it was: the cubic code-span regex, the unbounded `[` and emphasis
# scans, and the uncapped list recursion.


def _render_timed(sources: list[str], timeout_s: int) -> list[float]:
    """Milliseconds each source took, rendered in ONE node process.

    The verdict is the process finishing inside `timeout_s`, not any single
    number: the same corpus measured 0.7 s and 3.4 s on one machine minutes
    apart, so a per-body threshold tight enough to catch a regression would
    also fire on a busy `-n auto` lane. What is being distinguished here is
    seconds from minutes."""
    script = (
        DOM_SHIM
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "\nvar sources = "
        + json.dumps(sources)
        + """;
var timings = sources.map(function (s) {
  var t0 = process.hrtime.bigint();
  globalThis.AgnesIssueMarkdown.render(s);
  return Number(process.hrtime.bigint() - t0) / 1e6;
});
process.stdout.write(JSON.stringify(timings));
"""
    )
    return json.loads(_node_run(script, timeout_s=timeout_s))


def test_the_node_runner_survives_a_script_bigger_than_arg_max():
    """The corpus below builds a ~340 KB script, and the nested-list test a
    ~280 KB one. Passed through `node -e` those are a single process
    ARGUMENT, and Linux caps one at 128 KB — so both died on CI with
    `OSError: [Errno 7] Argument list too long` while passing locally on
    macOS, whose cap is 1 MiB. Two megabytes is past both platforms' limits,
    so this fails anywhere the script goes back on argv."""
    script = "var s = '" + "x" * (2 * 1024 * 1024) + "';\nprocess.stdout.write(String(s.length));\n"
    assert _node_run(script).strip() == str(2 * 1024 * 1024)


def test_no_scan_in_the_renderer_is_superlinear():
    """Every one of these is a delimiter that never closes, which is the
    shape that makes a naive scanner quadratic — and the backtick one made
    the CommonMark code-span regex cubic: 27 s for a single 8 KB `exec`.

    The budget is deliberately loose. The point is the difference between
    milliseconds and tens of seconds, not a benchmark."""
    hostile = [
        "`" * 8000 + "a`" * 8000,  # cubic against /^(`+)([\s\S]*?)\1(?!`)/
        "[" * 32000,  # every "[" chased the whole remaining body
        "*" * 32000,
        "_" * 32000,
        "[a](" * 32000,
        "![" * 32000,
        "~" * 32000,  # the strikethrough run, same shape as the emphasis ones
        "~~a" * 10000,
        # BOTH of these have to be tables the renderer actually RECOGNISES,
        # or the scan they exist to bound is never entered. The first pair
        # written here were a single line of pipes and 16 000 copies of one
        # header row: neither has a delimiter row, so `tableAt` returned null
        # at its `lines[i + 1]` check and the whole corpus entry measured an
        # ordinary paragraph. A delimiter row is a REPEATED group and the one
        # regex for it nests quantifiers, which is why it is split-and-check
        # instead — this is the input that would find that out.
        "|" + " a |" * 8000 + "\n|" + " --- |" * 8000,  # 8 000 columns
        "| a |\n| --- |\n" + "| x |\n" * 16000,  # 16 000 rows
        "#" * 32000,
        "-" * 32000,  # a thematic break measured without a regex
        ">" * 32000,
    ]
    # Reaching the assertion at all means node finished inside the timeout.
    # Before the bounds these six took about 150 s between them; they now
    # take about two, and the total is asserted an order of magnitude below
    # the first number rather than close to the second.
    timings = _render_timed(hostile, timeout_s=120)
    assert sum(timings) < 30000, f"the hostile corpus took {sum(timings):.0f} ms: {timings}"


def test_a_deeply_nested_blockquote_does_not_blow_the_stack():
    """`parseQuote` and `parseBlocks` recurse into each other exactly as
    `parseList` does, so they share one depth budget. They also ALTERNATE —
    `> > > - x` — which is why giving blockquotes a cap of their own would
    have left the real recursion twice as deep as either number."""
    tree_ = render("> " * 2000 + "x")

    def depth(node, seen=0):
        if isinstance(node, str):
            return seen
        here = seen + 1 if node["tag"] == "blockquote" else seen
        return max([here] + [depth(child, here) for child in node["children"]])

    assert depth(tree_) <= 8, "quote nesting must be capped"
    assert "x" in text_of(tree_), "the content itself must still be on screen"


def test_lists_and_quotes_share_one_nesting_budget():
    """The alternating case, which is the one that actually overflowed."""
    source = "".join(("> " if level % 2 else "  " * (level // 2) + "- ") for level in range(400)) + "x"
    tree_ = render(source)
    assert "x" in text_of(tree_)


def test_a_deeply_nested_list_does_not_blow_the_stack():
    """`parseList` and `parseBlocks` recurse into each other per level, so
    2 000 levels of indentation used to throw RangeError out of `render` and
    take the whole comment thread with it. Past the cap the deeper lines are
    text, which is the renderer's answer to everything it declines."""
    source = "\n".join(" " * (level * 2) + "- x" for level in range(500))
    tree_ = render(source)

    def depth(node, seen=0):
        if isinstance(node, str):
            return seen
        here = seen + 1 if node["tag"] in ("ul", "ol") else seen
        return max([here] + [depth(child, here) for child in node["children"]])

    assert depth(tree_) <= 8, "list nesting must be capped"
    assert "x" in text_of(tree_), "the content itself must still be on screen"


# ── Both halves of the thread use one renderer ────────────────────────────


def _declaration_source(opener: str, closer: str) -> str:
    """One top-level declaration of issue_pages.js, verbatim — never a copy.

    Both callers below slice on the file's own indentation, which is what
    keeps the tests running the SHIPPED source instead of a transcription
    that would agree with itself for ever. Written once because two copies of
    that assumption is how one of them stops matching the file.
    """
    src = PAGES_JS.read_text(encoding="utf-8")
    at = src.index(opener)
    rest = src[at + 1 :]
    return rest[: rest.index(closer) + len(closer)]


def _function_source(name: str) -> str:
    """One top-level function."""
    return _declaration_source("\n  function " + name + "(", "\n  }\n")


def _object_source(name: str) -> str:
    """One top-level object literal. A table the renderer reads is as much
    shipped source as the code reading it."""
    return _declaration_source("\n  var " + name + " = {", "\n  };\n")


def _render_comment(comment: dict) -> dict:
    """The card the SHIPPED `renderComment` builds for one comment."""
    script = (
        DOM_SHIM
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "globalThis.window = {AgnesIssueMarkdown: globalThis.AgnesIssueMarkdown};\n"
        + _object_source("COMMENT_FACETS")
        + _object_source("UNKNOWN_FACET")
        # `INLINE_MEDIA_TYPES` and the two upload functions are pulled in
        # because `renderComment` calls `renderUploads` — a card is its words
        # AND the files attached to them. The strip's own behaviour is
        # covered in tests/test_issue_comment_uploads_js.py; here it is a
        # dependency, and leaving it out would fail every test in this file
        # with a ReferenceError rather than an assertion.
        + _declaration_source("\n  var INLINE_MEDIA_TYPES = {", "\n  };\n")
        # The removed-file pass runs over every card's body; its failures are
        # swallowed in `renderComment`, so leaving it out here would pass
        # silently rather than fail.
        + _declaration_source("\n  var ATTACHMENT_PATH_RE = ", ";\n")
        + "".join(
            _function_source(name)
            for name in (
                "relTime",
                "el",
                "renderMarkdownInto",
                "badge",
                "commentFacet",
                "uploadUrl",
                "removedFileNode",
                "removedRef",
                "markRemovedAttachments",
                "isInlineImage",
                "uploadNode",
                "renderUploads",
                "renderComment",
            )
        )
        + "\nprocess.stdout.write(JSON.stringify(tree(renderComment("
        + json.dumps(comment)
        + "))));\n"
    )
    return json.loads(_node_run(script))


@pytest.mark.parametrize("author_kind", ["admin", "reporter", "support"])
def test_every_comment_renders_the_same_whoever_wrote_it(author_kind: str):
    """Not a wiring assertion: this runs the shipped `renderComment` and
    looks at the card it builds. Rendering only support's replies would leave
    one thread disagreeing with itself about what its own words mean — the
    same dialect, typed into the same box, displayed two ways. draftgate
    shipped exactly that drift."""
    card = _render_comment(
        {
            "author_kind": author_kind,
            "author_display_name": "Someone",
            "created_at": "2026-09-18T10:00:00Z",
            "body": "See [our docs](https://example.com/docs) and run `agnes pull`.",
        }
    )
    body = [e for e in walk(card) if "iss-comment-body" in (e.get("attrs") or {}).get("class", "")]
    assert len(body) == 1, "one comment, one body element"
    assert [a["attrs"]["href"] for a in elements(body[0], "a")] == ["https://example.com/docs"]
    assert [text_of(c) for c in elements(body[0], "code")] == ["agnes pull"]


def test_the_comment_body_is_not_chosen_by_who_wrote_it():
    """The behavioural test above would still pass if the branch existed and
    both arms happened to render — this is the branch itself. `author_kind`
    may be read exactly once, and that one reading is the facet lookup that
    decides the badge and which side of the thread the card sits on.

    The pinned expression changed on 2026-09-22, when a third author kind
    arrived and the badge stopped being a two-way conditional. What it is
    protecting did not change, and is the count above: one reading means the
    renderer cannot be chosen by who wrote the comment."""
    src = _code_only(PAGES_JS.read_text(encoding="utf-8"))
    body = src[src.index("function renderComment(") : src.index("function submitComment(")]
    assert body.count("author_kind") == 1, "the renderer must not be chosen by who wrote the comment"
    assert "commentFacet(c.author_kind)" in body, "sanity: that one reading is the facet lookup"


@pytest.mark.parametrize(
    ("author_kind", "label", "side", "tinted"),
    [
        ("reporter", "Reporter", "iss-comment--left", False),
        ("admin", "Admin", "iss-comment--right", False),
        # The instance's own admin shares support's side, so the tint is what
        # tells the desk from them.
        ("support", "Support", "iss-comment--right", True),
        # An unrecognised kind is neutral, on the answering side. Reading it
        # as the reporter is the one mistake that must never happen by
        # accident: it renders somebody else's words as though the reporter
        # wrote them, in the reporter's own thread. Untinted, because the
        # tint claims the words are ours.
        ("something_new", "Other", "iss-comment--right", False),
    ],
)
def test_the_badge_and_the_side_come_from_one_table(author_kind: str, label: str, side: str, tinted: bool):
    """Three parties share a thread, not two. `admin` is an administrator of
    THIS instance, who on a customer-run instance is the customer's own staff;
    `support` answers on the support tracker. Badging both **Admin** named a
    role on an instance the reporter has no account on.

    Badge and alignment are asserted together because they are one lookup: a
    fourth kind must not need an edit in two places."""
    card = _render_comment(
        {
            "author_kind": author_kind,
            "author_display_name": "Someone",
            "created_at": "2026-09-18T10:00:00Z",
            "body": "any news?",
        }
    )
    classes = (card.get("attrs") or {}).get("class", "").split()
    assert side in classes
    assert ("iss-comment--support" in classes) is tinted
    badges = [e for e in walk(card) if "badge" in (e.get("attrs") or {}).get("class", "")]
    assert [text_of(b) for b in badges] == [label]


def test_the_support_tint_is_a_token_pair_with_a_dark_override():
    """The card is yellow by token, never by literal, and the pair is flipped
    under dark: a near-white fill under the theme's near-white text is the
    failure the design contract's light-only-tint guard exists for."""
    css_dir = ROOT / "app" / "web" / "static" / "css"
    rule = (css_dir / "issue_pages.css").read_text(encoding="utf-8")
    rule = rule[rule.index(".iss-comment--support {") :]
    rule = rule[: rule.index("}")]
    assert "var(--ds-support-soft)" in rule and "var(--ds-support-line)" in rule
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b|rgba?\(", rule), "a literal colour does not survive a theme flip"
    tokens = (css_dir / "design-tokens.css").read_text(encoding="utf-8")
    # -soft and -line derive from -ink against the theme's own surface, so a
    # dark -ink is what flips the pair.
    dark = [b for b in tokens.split(':root[data-theme="dark"] {')[1:] if "--ds-support-ink:" in b.split("\n}")[0]]
    assert dark, "--ds-support-ink has no dark-theme value"
    assert "var(--ds-support-ink)" in tokens and "var(--ds-surface)" in tokens


def test_the_report_body_renders_through_the_same_renderer():
    """The reporter's report and the reporter's comment are the same words in
    the same thread. Rendering one and not the other is the same drift the
    test above forbids between AUTHORS, drawn one element higher."""
    src = _code_only(PAGES_JS.read_text(encoding="utf-8"))
    detail = src[src.index("function renderDetail(") : src.index("function renderContext(")]
    assert 'renderMarkdownInto(document.getElementById("iss-detail-body"), row.body)' in detail
    assert 'iss-detail-body").textContent = row.body' not in detail

    drawer = (ROOT / "app" / "web" / "templates" / "_issue_detail_drawer.html").read_text(encoding="utf-8")
    assert 'class="iss-detail-body iss-md"' in drawer, "the body needs the rendered-markdown styles"


def _render_into(text: str, prior: str = "") -> dict:
    """The target element after `renderMarkdownInto`, `prior` in it first.

    Goes through the WHOLE clear-then-append sequence rather than calling the
    renderer directly, because the empty state depends on the clear as much as
    on the render."""
    script = (
        DOM_SHIM
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "globalThis.window = {AgnesIssueMarkdown: globalThis.AgnesIssueMarkdown};\n"
        + _function_source("renderMarkdownInto")
        + "\nvar box = document.createElement('div');\n"
        + "box.textContent = "
        + json.dumps(prior)
        + ";\n"
        + "renderMarkdownInto(box, "
        + json.dumps(text)
        + ");\n"
        + "process.stdout.write(JSON.stringify(tree(box)));\n"
    )
    return json.loads(_node_run(script))


def test_an_empty_report_body_still_shows_its_empty_state():
    """`.iss-detail-body:empty::before` says "No description." — which only
    fires while the element has NO child nodes. So an empty body has to leave
    the element empty even when the drawer is repainting over a previous
    report's text, which is the case the clear exists for."""
    assert _render_into("", prior="the previous report's body")["children"] == []
    assert _render_into("   \n\n  ", prior="the previous report's body")["children"] == []
    # And a non-empty one really does replace what was there.
    assert text_of(_render_into("new body", prior="old body")) == "new body"


def test_the_renderer_is_loaded_before_the_page_script_on_both_pages():
    """Both tags are `defer`, so document order IS execution order — and
    issue_pages.js reads `window.AgnesIssueMarkdown` when it renders."""
    for name in ("me_issues.html", "admin_issues.html"):
        html = (ROOT / "app" / "web" / "templates" / name).read_text(encoding="utf-8")
        scripts = html[html.index("{% block scripts %}") :]
        assert scripts.index("js/issue_markdown.js") < scripts.index("js/issue_pages.js"), name


def _fallback_text(renderer_js: str) -> str:
    """What `renderMarkdownInto` puts on screen, given this `window`."""
    src = PAGES_JS.read_text(encoding="utf-8")
    fn = src[src.index("function renderMarkdownInto(") :]
    fn = fn[: fn.index("\n  }") + 4]
    script = (
        DOM_SHIM
        + "globalThis.window = "
        + renderer_js
        + ";\n"
        + fn
        + """
var box = document.createElement("div");
renderMarkdownInto(box, "hello **world**");
process.stdout.write(JSON.stringify(box.textContent));
"""
    )
    return json.loads(_node_run(script))


def test_a_missing_renderer_degrades_to_the_plain_text_thread():
    """Both script tags are `defer`, so order is guaranteed — but a 404 on
    one of them must leave the thread as the plain text it was before
    markdown, not as empty comments."""
    assert _fallback_text("{}") == "hello **world**"


def test_a_throwing_renderer_costs_one_body_its_formatting_and_nothing_else():
    """`renderComment` runs inside `renderDetail` and inside
    `submitComment`'s success path, both under a `.catch` written for a dead
    connection. An escaping throw was therefore reported as one — including
    a toast saying the comment could not be posted about a comment the
    server had already stored at 201."""
    assert _fallback_text('{AgnesIssueMarkdown: {render: function () { throw new Error("boom"); }}}') == (
        "hello **world**"
    )


# ── The hint under the reply box ──────────────────────────────────────────


def _auth_client(seeded_app, token: str):
    client = seeded_app["client"]
    client.cookies.set("access_token", token)
    return client


@pytest.mark.parametrize(
    "path,token_key",
    [("/_legacy/me/issues", "analyst_token"), ("/_legacy/admin/issues", "admin_token")],
)
def test_the_reply_box_carries_no_hint_line(seeded_app, monkeypatch, path: str, token_key: str):
    """The box used to carry a line naming the constructs the dialect renders.
    js/issue_editor.js's toolbar names every one of them on its buttons, so the
    line restated the control above it and is gone — from BOTH sides of the
    thread, since the dialect does not depend on who is typing."""
    monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
    client = _auth_client(seeded_app, seeded_app[token_key])
    try:
        resp = client.get(path)
    finally:
        client.cookies.clear()
    assert resp.status_code == 200, resp.text
    assert "Markdown works here" not in resp.text
    # The field itself is untouched, hint or no hint.
    assert 'id="iss-comment-body"' in resp.text


# ── The drawer's "Page" link goes through the same allowlist ──────────────
#
# `row.page_url` is not markdown, but it is the other destination on this
# page that the instance did not choose: the web dialog fills it from
# `window.location.href`, while `POST /api/issues` and the MCP `report_issue`
# tool store whatever the caller passed (#2643). It is rendered as an anchor
# in the admin queue for an admin to click in their own session.


def _render_context(row: dict, *, renderer: bool = True) -> dict:
    """The context <dl> the SHIPPED `renderContext` builds for one row."""
    window = "{AgnesIssueMarkdown: globalThis.AgnesIssueMarkdown}" if renderer else "{}"
    script = (
        DOM_SHIM
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "globalThis.window = "
        + window
        + ";\n"
        # `renderContext` paints into two elements it looks up by id, so the
        # stand-in hands it two it can find and nothing else.
        + """
var boxes = {
  "iss-detail-context": document.createElement("dl"),
  "iss-detail-errors": document.createElement("div"),
};
document.getElementById = function (id) { return boxes[id]; };
"""
        + "".join(_function_source(name) for name in ("absTime", "el", "safeHref", "renderContext"))
        + "\nrenderContext("
        + json.dumps(row)
        + ');\nprocess.stdout.write(JSON.stringify(tree(boxes["iss-detail-context"])));\n'
    )
    return json.loads(_node_run(script))


@pytest.mark.parametrize("destination", UNSAFE_DESTINATIONS)
def test_an_unsafe_page_url_renders_as_text_and_not_as_an_anchor(destination: str):
    """Same answer the comment renderer gives a destination it refuses: no
    anchor at all, and the URL left standing as its own text so an admin can
    see exactly what was filed."""
    dl = _render_context({"page_url": destination, "context_json": {}})
    assert elements(dl, "a") == []
    assert destination in text_of(dl)


@pytest.mark.parametrize("destination", ["/chat?session=abc", "https://agnes.example.com/admin/tables"])
def test_the_page_a_reporter_was_actually_on_is_still_a_link(destination: str):
    dl = _render_context({"page_url": destination, "context_json": {}})
    anchors = elements(dl, "a")
    assert [a["attrs"]["href"] for a in anchors] == [destination]
    assert text_of(anchors[0]) == destination
    assert anchors[0]["attrs"]["target"] == "_blank"


def test_the_page_link_is_not_built_when_the_allowlist_did_not_load():
    """This is also the test that there is no SECOND allowlist in
    issue_pages.js: with issue_markdown.js absent the only way an anchor
    could still appear is a private copy of the rules, and a copy is how one
    of the two ends up still admitting what the other has dropped."""
    dl = _render_context({"page_url": "https://agnes.example.com/chat", "context_json": {}}, renderer=False)
    assert elements(dl, "a") == []
    assert "https://agnes.example.com/chat" in text_of(dl)


# ── Emphasis is CommonMark's, checked against CommonMark ──────────────────
#
# The renderer used to scan forward from each opener for a closer. That got
# 45 of the 114 cases below wrong, and every one of them was also the reply
# box disagreeing with the thread: js/issue_editor.js parses with
# CodeMirror's GFM grammar, which is conformant. `use **/*.csv as the glob`
# is the case a person actually types — it rendered as `use *<em>/</em>.csv`.
#
# Asserting against a REFERENCE implementation rather than against 114
# hand-written expectations is the point: an expectation copied out of the
# old renderer's output would have pinned the bug instead of the spec.

_EMPHASIS_CASES = [
    # The two a support reporter actually writes, and the near miss between.
    "use **/*.csv as the glob",
    "the *.csv files in **/data* broke",
    "Files like *.csv and **/logs are affected.",
    "match *.csv, *.json and *.parquet",
    "rename *.csv to *.parquet",
    "the pattern **/*.sql failed",
    "check data/**/*.csv and logs/*.txt",
    "path/to/*.csv",
    "a * b * c",
    "2 * 3 * 4 = 24",
    "snake_case_name and other_name_here",
    "__init__.py and __main__.py",
    # CommonMark's own emphasis section, the cases that do not need escapes
    # or raw HTML (this renderer refuses both by design — see the file head).
    "*foo bar*", "a * foo bar*", 'a*"foo"*', "foo*bar*", "5*6*78",
    "_foo bar_", "_ foo bar_", 'a_"foo"_', "foo_bar_", "5_6_78",
    'aa_"bb"_cc', "foo-_(bar)_", "*foo bar *", "*(*foo)", "*(*foo*)*",
    "*foo*bar", "_foo bar _", "_(_foo)", "_(_foo_)_", "_foo_bar",
    "_foo_bar_baz_", "_(bar)_.", "**foo bar**", "** foo bar**",
    'a**"foo"**', "foo**bar**", "__foo bar__", "__ foo bar__",
    'a__"foo"__', "foo__bar__", "5__6__78", "__foo, __bar__, baz__",
    "foo-__(bar)__", "**foo bar **", "**(**foo)", "*(**foo**)*",
    "**Gomphocarpus (*Asclepias physocarpa*, syn. *Asclepias physocarpa*)**",
    '**foo "*bar*" foo**', "**foo**bar", "__foo bar __", "__(__foo)",
    "_(__foo__)_", "__foo__bar", "__foo__bar__baz__", "__(bar)__.",
    "*foo\nbar*", "_foo __bar__ baz_", "_foo _bar_ baz_", "__foo_ bar_",
    "*foo *bar**", "*foo **bar** baz*", "*foo**bar**baz*", "*foo**bar*",
    "***foo** bar*", "*foo **bar***", "*foo**bar***", "foo***bar***baz",
    "foo******bar*********baz", "*foo **bar *baz* bim** bop*",
    "** is not an empty emphasis", "**** is not an empty strong emphasis",
    "**foo\nbar**", "__foo _bar_ baz__", "__foo __bar__ baz__",
    "____foo__ bar__", "**foo **bar****", "**foo *bar* baz**",
    "**foo*bar*baz**", "***foo* bar**", "**foo *bar***",
    "**foo *bar **baz**\nbim* bop**", "__ is not an empty emphasis",
    "____ is not an empty strong emphasis", "foo ***", "foo *_*",
    "foo *****", "foo **_**", "**foo*", "*foo**", "***foo**", "****foo*",
    "**foo***", "*foo****", "foo ___", "foo _____", "*a `*`*", "_a `_`_",
    "**", "***", "a**b**c", "a *b* c", "*.csv",
    # Every ASCII punctuation character in a flanking position. The first
    # version of `PUNCT` was a hand-listed set missing nine of them, and the
    # cases above all happen to avoid those nine — which is how a sweep can
    # pass while the renderer is still wrong. One case per character, so a
    # future edit to the class cannot quietly drop one again.
    *[f"zz a{c}_x_{c}b" for c in "!\"#$%&'()*+,-./:;<=>?@[]^_`{|}~"],
    *[f"zz a{c}*x*{c}b" for c in "!\"#$%&'()*+,-./:;<=>?@[]^_`{|}~"],
    "set x=_value_ in the config",
    "2+_n_+3 rows",
    "price is $_total_$",
    "col a|_b_|c",
    "a `x`_foo_ b",
    # Flanking is Unicode `P` OR `S`, and the `S` half is the one a support
    # comment actually carries: a price, a temperature, a copyright line.
    # A hand-listed class covering ASCII and typographic punctuation still
    # missed every one of these.
    *[f"zz a{c}_x_{c}b" for c in "€£¥©®°±×÷§¶«»¿¡—–…•‹›„“”‘’™"],
    *[f"zz a{c}*x*{c}b" for c in "€£¥©®°±×÷§¶«»¿¡—–…•‹›„“”‘’™"],
    "the invoice shows €_500_€ net",
    "it runs at 40°_C_° under load",
    # Astral (non-BMP) characters are TWO UTF-16 code units, so a `charAt`
    # beside one hands the flanking test half a character and no Unicode
    # property matches half a character. The categories were already right
    # when these failed: the read was not.
    *[f"zz a{c}_x_{c}b" for c in ["😀", "🎉", "🔥", "💰", "🚀", "𝄞", "🧮"]],
    *[f"zz a{c}*x*{c}b" for c in ["😀", "🎉", "🔥", "💰", "🚀", "𝄞", "🧮"]],
    "deploy went fine 🚀_finally_🚀",
]


def _reference_html(source: str) -> str:
    """CommonMark's answer for `source`, as inline HTML.

    A hard import, not `importorskip`: `markdown-it-py` is a CORE dependency
    (pyproject.toml), so a skip here could only ever mean the environment is
    broken, and it would take the guard with it silently."""
    import markdown_it

    return _normalise_html(markdown_it.MarkdownIt("commonmark").render(source))


def _normalise_html(html: str) -> str:
    """Strip what this comparison is deliberately blind to: the paragraph
    wrapper, entity spelling, and whitespace between tags.

    Entity spelling is a property of the SERIALISER, not of the parse. The
    reference emits a string; `_rendered_html` walks a node tree whose text
    nodes hold the characters themselves, and a DOM text node needs no
    escaping. Both sides are unescaped the same way, so what is left to
    compare is the element structure, which is the thing under test.
    `&amp;` goes last, or `&amp;lt;` would come back as `<`."""
    html = re.sub(r"</?p>", "", html.strip())
    for entity, char in (("&quot;", '"'), ("&#39;", "'"), ("&lt;", "<"), ("&gt;", ">"), ("&amp;", "&")):
        html = html.replace(entity, char)
    html = re.sub(r">\s+<", "><", html)
    return re.sub(r"\s+", " ", html).strip()


def _rendered_html(node) -> str:
    """The renderer's own tree as inline HTML, for comparison only."""
    if isinstance(node, str):
        return node
    inner = "".join(_rendered_html(c) for c in node["children"])
    tag = node["tag"]
    if tag == "#fragment":
        return inner
    if tag in {"hr", "br", "img"}:
        return f"<{tag} />"
    return f"<{tag}>{inner}</{tag}>"


@functools.cache
def _rendered_corpus() -> tuple:
    """Every case above, rendered in ONE node process.

    `render()` spawns a node process per call, which is right for a one-off
    assertion and wrong 171 times: measured, the whole corpus renders in
    2.2 ms and the subprocess and tempdir overhead around it was 7.05 s of
    this file's 15.43 s. That cost lands on every `--lane impacted` run, so
    the cases are rendered together and the parametrised test below only
    reads the result."""
    script = (
        DOM_SHIM
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "\nvar sources = "
        + json.dumps(_EMPHASIS_CASES)
        + ";\nprocess.stdout.write(JSON.stringify(sources.map(function (s) {\n"
        + "  return tree(globalThis.AgnesIssueMarkdown.render(s));\n"
        + "})));\n"
    )
    return tuple(json.loads(_node_run(script)))


# Indexed rather than keyed on the source, so a case repeated in the list
# above cannot silently collapse onto one entry.
@pytest.mark.parametrize(
    "index,source",
    list(enumerate(_EMPHASIS_CASES)),
    ids=[case[:40] for case in _EMPHASIS_CASES],
)
def test_emphasis_matches_commonmark(index: int, source: str):
    """Every case renders exactly as the reference implementation does."""
    assert _normalise_html(_rendered_html(_rendered_corpus()[index])) == _reference_html(source)


def test_the_two_glob_lines_that_started_this():
    """Named separately from the sweep because they are the report, not the
    spec: both are lines a reporter types into the box, and both used to come
    out as text nobody wrote."""
    assert _normalise_html(_rendered_html(render("use **/*.csv as the glob"))) == "use **/*.csv as the glob"
    assert (
        _normalise_html(_rendered_html(render("the *.csv files in **/data* broke")))
        == "the *.csv files in *<em>/data</em> broke"
    )


def test_a_resolved_pair_leaves_no_empty_text_node_behind():
    """Emphasis resolves inner pair first, so by the time an outer pair wraps
    the range its delimiters are already spent and their text nodes empty.
    Those must not reach the DOM: an empty text node renders as nothing, but
    it is a child the tree carries and every consumer has to step over."""

    def empties(node) -> int:
        if isinstance(node, str):
            return 1 if node == "" else 0
        return sum(empties(child) for child in node["children"])

    for source in ["***foo* bar**", "*foo **bar***", "**foo *bar***", "*foo**bar***"]:
        assert empties(render(source)) == 0, source


def test_emphasis_nesting_is_bounded_rather_than_overflowing_the_stack():
    """`renderInlineInto` walks the tree recursively, so nesting depth is
    stack depth on input an external tracker chose. The forward scan this
    parser used before capped nesting as a side effect of capping how far it
    looked; delimiter runs do not scan, so the bound is explicit now.

    Without it this threw `RangeError`, which `renderMarkdownInto` catches by
    dropping the WHOLE comment to plain text."""
    tree = render("*a " * 3000 + " b*" * 3000)  # must not raise
    # Declined, not truncated: every character is still on the page, and the
    # delimiters past the cap stand as the text they are.
    assert text_of(tree).count("a") == 3000
    assert "*" in text_of(tree)
    # The nesting a person actually writes is untouched.
    assert "strong" in tags(render("**a *b* c**"))
    assert "em" in tags(render("**a *b* c**"))
