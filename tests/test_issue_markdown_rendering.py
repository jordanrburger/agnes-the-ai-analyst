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

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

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


# ── A javascript: link is neutralised ─────────────────────────────────────


@pytest.mark.parametrize(
    "destination",
    [
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "java\u0001script:alert(1)",
        "  javascript:alert(1)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "vbscript:msgbox(1)",
        "//evil.example.com/landing",
        # A backslash is a slash to the URL parser's relative-slash state, so
        # each of these resolves to https://evil.example.com/ exactly as the
        # protocol-relative form above does.
        "/\\evil.example.com/landing",
        "\\\\evil.example.com/landing",
        "\\/evil.example.com/landing",
    ],
)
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


# ── Images are not rendered ───────────────────────────────────────────────


def test_an_image_renders_as_its_own_source_and_never_an_img():
    """Attachments are not fetched, so there is nothing to show. Downgrading
    it to a link would invent a destination the reader never asked to visit,
    so the source text stands as written."""
    source = "![screenshot](https://tracker.example.com/a.png)"
    tree_ = render(source)
    assert "img" not in tags(tree_)
    assert elements(tree_, "a") == []
    assert text_of(tree_) == source


def test_the_literal_image_placeholder_is_left_exactly_as_it_arrives():
    """An inline image from the tracker arrives as these seven characters."""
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
    ]
    # Reaching the assertion at all means node finished inside the timeout.
    # Before the bounds these six took about 150 s between them; they now
    # take about two, and the total is asserted an order of magnitude below
    # the first number rather than close to the second.
    timings = _render_timed(hostile, timeout_s=120)
    assert sum(timings) < 30000, f"the hostile corpus took {sum(timings):.0f} ms: {timings}"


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


def _function_source(name: str) -> str:
    """One top-level function of issue_pages.js, verbatim — never a copy."""
    src = PAGES_JS.read_text(encoding="utf-8")
    at = src.index("\n  function " + name + "(")
    rest = src[at + 1 :]
    return rest[: rest.index("\n  }\n") + 5]


def _render_comment(comment: dict) -> dict:
    """The card the SHIPPED `renderComment` builds for one comment."""
    script = (
        DOM_SHIM
        + MARKDOWN_JS.read_text(encoding="utf-8")
        + "globalThis.window = {AgnesIssueMarkdown: globalThis.AgnesIssueMarkdown};\n"
        + "".join(_function_source(name) for name in ("relTime", "el", "renderMarkdownInto", "badge", "renderComment"))
        + "\nprocess.stdout.write(JSON.stringify(tree(renderComment("
        + json.dumps(comment)
        + "))));\n"
    )
    return json.loads(_node_run(script))


@pytest.mark.parametrize("author_kind", ["admin", "reporter"])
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
    may be read exactly once, for the Admin/Reporter badge."""
    src = _code_only(PAGES_JS.read_text(encoding="utf-8"))
    body = src[src.index("function renderComment(") : src.index("function submitComment(")]
    assert body.count("author_kind") == 1, "the renderer must not be chosen by who wrote the comment"
    assert 'c.author_kind === "admin" ? "Admin" : "Reporter"' in body, "sanity: that one reading is the badge"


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
        + "box.textContent = " + json.dumps(prior) + ";\n"
        + "renderMarkdownInto(box, " + json.dumps(text) + ");\n"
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
    [("/me/issues", "analyst_token"), ("/admin/issues", "admin_token")],
)
def test_the_reply_box_says_markdown_works(seeded_app, monkeypatch, path: str, token_key: str):
    """One line, on both sides of the thread — the dialect does not depend on
    who is typing, so neither does the hint."""
    monkeypatch.setattr("app.web.router._issue_reporting_available", lambda: True)
    client = _auth_client(seeded_app, seeded_app[token_key])
    try:
        resp = client.get(path)
    finally:
        client.cookies.clear()
    assert resp.status_code == 200, resp.text
    assert "Markdown works here" in resp.text
    # Backticks are the documented escape hatch, and the only one there is:
    # the renderer has no backslash escapes.
    assert "backticks" in resp.text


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


@pytest.mark.parametrize(
    "destination",
    [
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "java\u0001script:alert(1)",
        "  javascript:alert(1)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "vbscript:msgbox(1)",
        "//evil.example.com/landing",
        "/\\evil.example.com/landing",
        "\\\\evil.example.com/landing",
        "\\/evil.example.com/landing",
    ],
)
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
