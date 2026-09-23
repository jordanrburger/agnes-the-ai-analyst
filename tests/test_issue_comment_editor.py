"""`js/issue_editor.js` — the reply box on /me/issues and /admin/issues, and
the vendored CodeMirror bundle it mounts.

Two halves, tested two ways.

The EDITING RULES — what Bold does to a selection, where the caret lands in
`[label](url)`, what a second click on Bullet does — are pure functions over
a string in the shipped file, and are driven here by running that file under
node with no DOM at all. That is why they are pure: this repo carries no
jsdom, and CodeMirror needs a real browser, so anything that can only be
exercised through a live `EditorView` is untestable here. Keeping the rules
out of the view is what leaves almost nothing in that category.

The PREVIEW rule, which markers hide for a given caret, is the same idea one
level up: it is built from an `EditorState`, never a view, so the committed
bundle's real parser drives it under node too.

The BUNDLE is a committed build artifact, and the risk with one of those is
that the recipe rots — nobody can rebuild it, so nobody upgrades it. The
checksum test always runs; the test that actually re-runs the recipe and
compares byte for byte needs npm and network, so it is opt-in
(`AGNES_VERIFY_VENDOR_BUNDLE=1`) and deliberately not part of CI: a
committed bundle exists precisely so that no build step is on anyone's
deploy or CI path.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EDITOR_JS = ROOT / "app" / "web" / "static" / "js" / "issue_editor.js"
PAGES_JS = ROOT / "app" / "web" / "static" / "js" / "issue_pages.js"
BUNDLE = ROOT / "app" / "web" / "static" / "vendor" / "codemirror.min.js"
LICENSES = ROOT / "app" / "web" / "static" / "vendor" / "LICENSES.md"
RECIPE_DIR = ROOT / "scripts" / "vendor" / "codemirror"
BUILD_SH = RECIPE_DIR / "build.sh"
ENTRY = RECIPE_DIR / "entry.mjs"
CHECKSUM = RECIPE_DIR / "bundle.sha256"
DRAWER = ROOT / "app" / "web" / "templates" / "_issue_detail_drawer.html"


def _node_run(script: str) -> str:
    """Run `script` on node and return its stdout.

    In a FILE, never `node -e`: Linux caps one process argument at 128 KB
    and the shipped module is bigger than that on its own.
    (tests/test_issue_markdown_rendering.py hit exactly this on CI.)"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "run.js"
        path.write_text(script, encoding="utf-8")
        out = subprocess.run([node, str(path)], capture_output=True, text=True, check=False, timeout=60)
    assert out.returncode == 0, out.stderr
    return out.stdout


# The comment stripper is IMPORTED, not copied. It is the harder half of the
# no-innerHTML guard (a plain substring check fails on the prose explaining
# why there is none), `test_issue_markdown_rendering.py` carries the meta-test
# proving it is not so eager that it swallows a real assignment, and a second
# copy is how one of the two ends up handling a case the other does not.
from tests.test_issue_markdown_rendering import DOM_SHIM, MARKDOWN_JS, _code_only, render, tags, text_of  # noqa: E402


# ── The editing rules ─────────────────────────────────────────────────────


def _eval(expr: str):
    """Evaluate `expr` with the SHIPPED module loaded after the renderer, in
    the pages' order, and nothing else.

    No DOM is defined at all — which is itself part of what is asserted: the
    modules must not touch one at load time, and the editing rules must not
    need one to answer. The renderer is there because a multi-line mark
    asks it which lines are code, rules or table rows."""
    script = (
        MARKDOWN_JS.read_text(encoding="utf-8")
        + "\n"
        + EDITOR_JS.read_text(encoding="utf-8")
        + f"\nprocess.stdout.write(JSON.stringify({expr}));\n"
    )
    return json.loads(_node_run(script))


_API = "globalThis.AgnesIssueEditor._edits"


def _edit(action_id: str, doc: str, start: int, end: int) -> dict:
    """What the shipped file would change, for one toolbar button."""
    action = f"{_API}.ACTIONS.filter(function (a) {{ return a.id === {json.dumps(action_id)}; }})[0]"
    return _eval(f"{_API}.editFor({json.dumps(doc)}, {start}, {end}, {action})")


def _applied(action_id: str, doc: str, start: int, end: int) -> tuple[str, str]:
    """The document after the edit, and what is selected in it."""
    e = _edit(action_id, doc, start, end)
    after = doc[: e["from"]] + e["insert"] + doc[e["to"] :]
    return after, after[e["selFrom"] : e["selTo"]]


@pytest.mark.parametrize(
    "action_id,marker",
    [("bold", "**"), ("italic", "*"), ("code", "`")],
)
def test_an_inline_button_wraps_the_selection_and_keeps_it_selected(action_id: str, marker: str):
    """The CONTENT stays selected, not the markers: a reporter who selected
    a word still has it selected, and can click a second button on it."""
    after, selected = _applied(action_id, "make this bold", 5, 9)
    assert after == "make " + marker + "this" + marker + " bold"
    assert selected == "this"


@pytest.mark.parametrize("action_id", ["bold", "italic", "code", "link", "quote", "bullet", "number", "fence"])
def test_a_button_pressed_with_no_selection_leaves_something_to_type_over(action_id: str):
    """Every button has to do something visible on an empty box, and the
    sample it drops in must be SELECTED — otherwise the next keystroke
    appends to a placeholder instead of replacing it."""
    after, selected = _applied(action_id, "", 0, 0)
    assert after, action_id
    assert selected, action_id
    assert selected in after


def test_the_link_button_puts_the_caret_on_the_destination():
    """By the time someone reaches for this the words are usually typed and
    the destination never is. No scheme is pre-filled: "https://" in the box
    is a guess about a page nobody has named."""
    after, selected = _applied("link", "see the docs", 8, 12)
    assert after == "see the [docs](url)"
    assert selected == "url"


def test_a_list_button_prefixes_every_line_the_selection_touches():
    after, _ = _applied("bullet", "one\ntwo\nthree", 0, 13)
    assert after == "- one\n- two\n- three"


def test_the_numbered_list_numbers_the_lines_rather_than_repeating_one():
    after, _ = _applied("number", "one\ntwo\nthree", 0, 13)
    assert after == "1. one\n2. two\n3. three"


def test_clicking_a_list_button_again_takes_the_list_back_off():
    """A reporter who clicks Bullet twice means "no bullets"."""
    after, _ = _applied("bullet", "- one\n- two", 0, 11)
    assert after == "one\ntwo"


def test_taking_a_numbered_list_off_recognises_the_numbers_it_wrote():
    after, _ = _applied("number", "1. one\n2. two", 0, 13)
    assert after == "one\ntwo"


def test_a_line_only_partly_selected_is_still_prefixed_whole():
    """The caret sits mid-word; the bullet belongs to the line, not to the
    selection."""
    after, _ = _applied("bullet", "one\ntwo", 1, 1)
    assert after == "- one\ntwo"


@pytest.mark.parametrize("action_id", ["bullet", "number", "quote"])
def test_a_prefix_button_at_the_very_start_of_a_document_opening_with_a_newline(action_id: str):
    """`lastIndexOf(ch, -1)` does not search nothing — it clamps its start to
    0 — so a document whose FIRST character is a newline reported its first
    line as starting at 1 while ending at 0. The button then dispatched a
    range running backwards, CodeMirror threw out of the click handler, and
    Bullet, Numbered list and Quote all looked dead. Reached by pressing
    Enter first and putting the caret back at the top."""
    e = _edit(action_id, "\nsecond line", 0, 0)
    assert e["from"] <= e["to"], f"{action_id} built a range running backwards"
    assert e["selFrom"] <= e["selTo"]


def test_a_list_the_reporter_ended_with_enter_still_toggles_off():
    """A blank line can carry no marker, so it must not be the reason the
    toggle refuses: the whole selection used to gain a SECOND bullet on
    every row instead of losing the first."""
    after, _ = _applied("bullet", "- one\n- two\n", 0, 12)
    assert after == "one\ntwo\n"


def test_a_blank_line_inside_the_selection_gets_no_marker():
    """A bullet on an empty line is a bullet with nothing after it."""
    after, _ = _applied("bullet", "one\n\ntwo", 0, 8)
    assert after == "- one\n\n- two"


def test_a_numbered_list_numbers_only_the_lines_that_get_a_marker():
    """The blank line must not consume a number, or the list counts 1, 3."""
    after, _ = _applied("number", "one\n\ntwo", 0, 8)
    assert after == "1. one\n\n2. two"


@pytest.mark.parametrize(
    "action_id,tag",
    [("bold", "strong"), ("italic", "em"), ("code", "code"), ("link", "a")],
)
@pytest.mark.parametrize(
    "doc,start,end",
    [
        ("make this bold", 5, 10),  # a double-click that took the space after
        ("make this bold", 4, 9),  # ...or the one before
        ("one line\nnext", 0, 9),  # a triple-click takes the newline
    ],
)
def test_whitespace_at_the_edge_of_a_selection_stays_outside_the_markers(
    action_id: str, tag: str, doc: str, start: int, end: int
):
    """`**this **` is not bold: a closing run preceded by a space cannot
    close. Double-clicking a word takes the space after it on some
    platforms, and a triple-click takes the line's newline, so the button
    produced markers the thread printed literally. The whitespace now stays
    where it was and the markers go round the words."""
    after, selected = _applied(action_id, doc, start, end)
    assert tag in tags(render(after)), after
    assert selected.strip() == selected
    assert re.sub(r"\*|`|\[|\]\(url\)", "", after) == doc


@pytest.mark.parametrize(
    "doc,start,end,expected",
    [
        ("- a\n- b", 0, 7, "- **a**\n- **b**"),
        ("1. a\n2. b", 0, 9, "1. **a**\n2. **b**"),
        ("- [ ] a\n- [x] b", 0, 15, "- [ ] **a**\n- [x] **b**"),
        ("> q1\n> q2", 0, 9, "> **q1**\n> **q2**"),
        ("a\n\nb", 0, 4, "**a**\n\n**b**"),
        ("x one\ntwo y", 2, 9, "x **one**\n**two** y"),
        ("  - a\n  - b", 0, 11, "  - **a**\n  - **b**"),
    ],
)
def test_a_mark_over_several_lines_goes_round_each_line(doc: str, start: int, end: int, expected: str):
    """One pair of markers round a multi-line selection only works inside a
    single paragraph. Across list items it put `**` in front of the first
    item's `- `, so that line stopped being a list item at all, and across a
    blank line or quote lines neither half could close. Each line's text is
    now wrapped on its own, after its list or quote marker."""
    after, _ = _applied("bold", doc, start, end)
    assert after == expected
    assert tags(render(after)).count("strong") == 2, render(after)


@pytest.mark.parametrize(
    "doc,expected",
    [
        ("intro\n```\ncode\n```\nend", "**intro**\n```\ncode\n```\n**end**"),
        ("intro\n~~~\n```\n~~~\nend", "**intro**\n~~~\n```\n~~~\n**end**"),
        ("# Title\nbody", "# **Title**\n**body**"),
        ("above\n---\nbelow", "**above**\n---\n**below**"),
        ("| a | b |\n|---|---|\n| 1 | 2 |\nafter", "| a | b |\n|---|---|\n| 1 | 2 |\n**after**"),
        # The renderer's rules, not an approximation: a shorter fence does
        # not close a longer one, and a pipe alone does not make a table.
        ("intro\n````\n```\nx\n```\n````\nend", "**intro**\n````\n```\nx\n```\n````\n**end**"),
        ("| not a table\nnext", "**| not a table**\n**next**"),
        # Containers are the renderer's too, not a prefix stripped off
        # every line: a `>` inside a fence is code, `- - -` is a rule, and
        # a fence inside a list item or a quote is still a fence.
        ("```\n> ```\ncode\n```\nend", "```\n> ```\ncode\n```\n**end**"),
        ("above\n- - -\nbelow", "**above**\n- - -\n**below**"),
        ("- item\n  ```\n  code\n  ```\nend", "- **item**\n  ```\n  code\n  ```\n**end**"),
        ("> q\n> ```\n> code\n> ```\nend", "> **q**\n> ```\n> code\n> ```\n**end**"),
    ],
)
def test_a_mark_over_several_lines_leaves_block_structure_alone(doc: str, expected: str):
    """Wrapping each line put `**` round fence lines, which ended the block
    and printed the code's markers, and round `# `, which unmade the
    heading. Fences, code, rules and table rows are stepped over and a
    heading's hashes count as its prefix."""
    after, _ = _applied("bold", doc, 0, len(doc))
    assert after == expected
    assert "*" not in text_of(render(after)), render(after)


def test_a_mark_over_several_lines_inside_a_code_block_changes_nothing():
    """The fence opened above the selection still makes these code lines."""
    doc = "```\none\ntwo\n```"
    after, _ = _applied("bold", doc, 4, 11)
    assert after == doc


@pytest.mark.parametrize(
    "action_id,doc",
    [
        ("bold", "one\ntwo"),
        ("italic", "- one\n- two"),
        ("code", "> one\n>\n> two"),
        ("bold", "# Title\n```\nx\n```\nbody"),
    ],
)
def test_a_mark_over_several_lines_pressed_again_comes_back_off(action_id: str, doc: str):
    """The single-line toggle did not reach a multi-line selection, which
    wrapped a second time and gave `****one****`."""
    once, _ = _applied(action_id, doc, 0, len(doc))
    twice, _ = _applied(action_id, once, 0, len(once))
    assert twice == doc


@pytest.mark.parametrize(
    "action_id,doc,start,end,expected",
    [
        ("bold", "make **this** bold", 7, 11, "make this bold"),
        ("bold", "make **this** bold", 5, 13, "make this bold"),
        ("italic", "make *this* bold", 6, 10, "make this bold"),
        ("code", "make `this` bold", 6, 10, "make this bold"),
        ("bold", "***x***", 3, 4, "*x*"),
        ("italic", "***x***", 3, 4, "**x**"),
        # Not a toggle: italic inside bold ADDS italic.
        ("italic", "**x**", 2, 3, "***x***"),
        ("bold", "*x*", 1, 2, "***x***"),
    ],
)
def test_an_inline_button_pressed_again_takes_its_mark_back_off(
    action_id: str, doc: str, start: int, end: int, expected: str
):
    """The list buttons already toggle, because a reporter who clicks Bullet
    twice means "no bullets". The inline ones wrapped a second time, giving
    `****this****`, so the only way to un-bold a word was to find and delete
    four hidden characters. The mark comes off when the selection sits
    exactly inside it (or covers it), and a different mark still nests."""
    after, selected = _applied(action_id, doc, start, end)
    assert after == expected
    assert selected == "x" or selected == "this"


@pytest.mark.parametrize("start,end", [(0, 15), (2, 13)])
def test_a_selection_spanning_two_marks_is_not_unwrapped(start: int, end: int):
    """`**a** and **b**` selected whole starts and ends with a bold run, but
    taking those two off would leave `a** and **b`, pairing the inner ones
    wrong."""
    after, _ = _applied("bold", "**a** and **b**", start, end)
    assert after != "a** and **b"
    assert "*" not in text_of(render(after)), "the thread must not print a delimiter"


def test_bold_twice_on_an_empty_box_leaves_the_sample_plain():
    after, _ = _applied("bold", "", 0, 0)
    e = _edit("bold", after, 2, 11)
    assert after[: e["from"]] + e["insert"] + after[e["to"] :] == "bold text"


def test_the_code_block_button_gives_the_fence_its_own_line():
    """A fence that shares a line with prose is not a fence at all."""
    after, selected = _applied("fence", "run this", 8, 8)
    assert after == "run this\n```\ncode\n```"
    assert selected == "code"


def test_a_fence_in_the_middle_of_a_line_owns_its_line_at_both_ends():
    """The closing fence needs a line of its own as much as the opening one:
    with the rest of the line glued to the backticks it is not a closing
    fence at all, and every word after it rendered as code."""
    after, selected = _applied("fence", "before code after", 7, 11)
    assert after == "before \n```\ncode\n```\n after"
    assert selected == "code"


def test_a_fence_at_the_end_of_a_document_adds_no_trailing_blank_line():
    after, _ = _applied("fence", "before code", 7, 11)
    assert after == "before \n```\ncode\n```"


@pytest.mark.parametrize(
    "doc,start,end,expected",
    [
        # A triple-click takes the line's newline with it.
        ("run this\nthen that", 0, 9, "```\nrun this\n```\nthen that"),
        ("before\nrun this", 6, 15, "before\n```\nrun this\n```"),
        # Indentation inside a block is meaningful, so only newlines go.
        ("  indented\nnext", 0, 11, "```\n  indented\n```\nnext"),
    ],
)
def test_a_code_block_leaves_out_the_newline_a_selection_picked_up(doc: str, start: int, end: int, expected: str):
    """Bold and link already trim a selection's edges. The fence did not, so
    a triple-clicked line came out with a blank line inside the block."""
    after, _ = _applied("fence", doc, start, end)
    assert after == expected


def test_a_fence_at_the_start_of_a_line_does_not_add_a_blank_one():
    after, _ = _applied("fence", "", 0, 0)
    assert after == "```\ncode\n```"


def test_the_toolbar_is_the_eight_buttons_the_design_names():
    """No heading button and no table button: the renderer accepting a
    construct is not a reason to offer it, and a reporter writing a support
    reply needs neither."""
    actions = _eval(f"{_API}.ACTIONS.map(function (a) {{ return [a.id, a.icon, a.key || null]; }})")
    assert [a[0] for a in actions] == ["bold", "italic", "code", "link", "bullet", "number", "quote", "fence"]
    assert [a[2] for a in actions if a[2]] == ["b", "i", "k"], "Cmd/Ctrl+B, I and K, and nothing else"
    # Every row names the function that edits for it. Inferring it from which
    # property happens to be set is how a ninth button becomes a link by
    # forgetting a flag.
    named = _eval(f"{_API}.ACTIONS.map(function (a) {{ return typeof a.edit; }})")
    assert named == ["function"] * len(actions)


def test_every_toolbar_icon_is_in_the_vendored_sprite():
    """The sprite is a curated Lucide subset whose canonical name list is
    src/chat_icons.py — an icon the toolbar asks for and the sprite does not
    carry renders as an empty box, and nothing else would say so."""
    from src.chat_icons import ALL_ICON_NAMES

    for name in _eval(f"{_API}.ACTIONS.map(function (a) {{ return a.icon; }})"):
        assert name in ALL_ICON_NAMES, name


# ── The degraded path ─────────────────────────────────────────────────────


_MOUNT_HARNESS = """
var scripts = [];
var textarea = {
  id: "iss-comment-body",
  value: "",
  hidden: false,
  attrs: {"maxlength": "8000", "placeholder": "Reply…"},
  getAttribute: function (k) { return this.attrs[k] === undefined ? null : this.attrs[k]; },
  parentNode: {inserted: [], insertBefore: function (node) { this.inserted.push(node); }},
};
globalThis.document = {
  createElement: function (tag) {
    var el = {tagName: tag, children: [], attrs: {},
              setAttribute: function (k, v) { this.attrs[k] = v; },
              appendChild: function (c) { this.children.push(c); return c; },
              addEventListener: function () {}};
    if (tag === "script") scripts.push(el);
    return el;
  },
  createElementNS: function (ns, tag) { return this.createElement(tag); },
  querySelector: function () { return null; },
  head: {appendChild: function () {}},
};
globalThis.console = {warn: function () {}};
"""


def _mount_result(bundle: str) -> dict:
    """What `mount` leaves behind, given a bundle that loads like `bundle`.

    Drives the SHIPPED `mount`, so the promise chain and its `.catch` are
    part of what is under test — the degraded path is a path, not a flag."""
    script = (
        _MOUNT_HARNESS
        + EDITOR_JS.read_text(encoding="utf-8")
        + "\nglobalThis.AgnesIssueEditor.mount(textarea);\n"
        + bundle
        + """
setTimeout(function () {
  process.stdout.write(JSON.stringify({
    hidden: textarea.hidden,
    inserted: textarea.parentNode.inserted.length,
    active: globalThis.AgnesIssueEditor.active(),
  }));
}, 0);
"""
    )
    return json.loads(_node_run(script))


def test_a_missing_bundle_leaves_the_plain_textarea_and_builds_no_toolbar():
    """`issue_pages.js` already falls back to plain text when its renderer
    is missing; the editor takes the same posture. A toolbar on screen whose
    buttons reach nothing would be worse than no toolbar — and a reply must
    never be blocked by a decoration."""
    res = _mount_result("scripts[0].onerror(new Error('404'));\n")
    assert res["hidden"] is False, "the textarea a reporter types into must still be on screen"
    assert res["inserted"] == 0, "nothing was mounted, so no toolbar was built"
    assert res["active"] is False


def test_a_bundle_that_loads_but_defines_nothing_degrades_the_same_way():
    """A truncated or wrong asset answers 200 and leaves no global. That is
    not an error the browser reports, so the code has to notice itself."""
    res = _mount_result("scripts[0].onload();\n")
    assert res["hidden"] is False
    assert res["inserted"] == 0
    assert res["active"] is False


def test_mount_asks_for_the_stamped_url_and_falls_back_to_the_static_path():
    """The URL is stamped by the template with the same cache-buster every
    other lazy vendor asset carries; the literal path is what a page that
    forgot to stamp it still gets."""
    script = (
        _MOUNT_HARNESS
        + "globalThis._agCodeMirrorUrl = '/static/vendor/codemirror.min.js?v=abc';\n"
        + EDITOR_JS.read_text(encoding="utf-8")
        + "\nglobalThis.AgnesIssueEditor.mount(textarea);\n"
        + "process.stdout.write(JSON.stringify(scripts.map(function (s) { return s.src; })));\n"
    )
    assert json.loads(_node_run(script)) == ["/static/vendor/codemirror.min.js?v=abc"]


def test_the_editor_never_touches_inner_html():
    """The same categorical property the renderer beside it has. CodeMirror's
    editing surface is a `contenteditable`, but it holds PLAIN TEXT and reads
    `text/plain` off the clipboard — what the design ruled out is a rich-text
    surface whose document model is HTML, because making THAT paste safe
    means the sanitizer blocklist this feature deliberately abandoned."""
    assert "innerHTML" not in _code_only(EDITOR_JS.read_text(encoding="utf-8"))


# ── Page wiring ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["me_issues.html", "admin_issues.html"])
def test_the_editor_loads_after_the_page_script_on_both_pages(name: str):
    """Both tags are `defer`, so document order is execution order — and
    issue_pages.js is what calls `mount`."""
    html = (ROOT / "app" / "web" / "templates" / name).read_text(encoding="utf-8")
    scripts = html[html.index("{% block scripts %}") :]
    assert scripts.index("js/issue_pages.js") < scripts.index("js/issue_editor.js"), name


@pytest.mark.parametrize("name", ["me_issues.html", "admin_issues.html"])
def test_the_bundle_url_is_stamped_on_the_pages_that_use_it(name: str):
    html = (ROOT / "app" / "web" / "templates" / name).read_text(encoding="utf-8")
    assert "window._agCodeMirrorUrl" in html, name


def test_the_bundle_url_is_not_stamped_on_every_page():
    """The other two lazy vendor URLs live in `_app_scripts.html` because
    their callers are on every page. This one has exactly two, and a global
    stamp is not merely wasteful: `/admin/tables` carries a guard that its
    access-policy box is a plain textarea with no syntax-highlighting
    dependency, and that guard looks for the string "codemirror" in the
    rendered page — which a global stamp put there on a page that loads no
    editor at all."""
    partial = (ROOT / "app" / "web" / "templates" / "_app_scripts.html").read_text(encoding="utf-8")
    assert "codemirror" not in partial.lower()


def test_the_reply_box_keeps_the_cap_the_editor_reads():
    """One number, in one place. The editor reads `maxlength` off the
    textarea rather than carrying its own copy, so this attribute is what
    both halves enforce."""
    assert 'maxlength="8000"' in DRAWER.read_text(encoding="utf-8")


def test_the_toolbar_is_not_in_the_template():
    """It is built by issue_editor.js, which is what makes "no bundle, no
    toolbar" structural rather than a branch someone has to remember."""
    assert "iss-editor-toolbar" not in DRAWER.read_text(encoding="utf-8")


def test_issue_pages_writes_the_reply_box_through_the_bridge():
    """Writing has to reach the editor, or the box still shows the comment
    that was just posted."""
    src = _code_only(PAGES_JS.read_text(encoding="utf-8"))
    assert 'document.getElementById("iss-comment-body").value = ""' not in src
    assert src.count("setCommentValue(") >= 3, "the clear on render, the clear on success, and the definition"


def test_issue_pages_reads_the_reply_from_the_editor_not_the_mirror():
    """**The one that can cost a comment.** The editor mirrors every keystroke
    into `textarea.value`, and submit used to read that property. That made a
    single update listener the only thing between what the reporter typed and
    what the tracker received: throw in it, or mis-gate `docChanged`, and the
    box shows the reply on screen while the hidden textarea's stale value is
    posted — silently, with nothing logged and nothing for the reporter to
    see.

    Progressive enhancement does not cover this. It covers the bundle failing
    to MOUNT, not a mounted editor whose listener is broken. So submit asks
    the editor."""
    src = _code_only(PAGES_JS.read_text(encoding="utf-8"))
    assert "commentValue(box)" in src, "submit must go through the bridge"
    assert 'var body = (box.value || "").trim();' not in src, "the direct read is the bug"


def test_the_editor_exposes_the_document_it_holds():
    """`getValue` returns null when nothing is mounted, which is what lets
    `commentValue` fall back to the textarea without asking twice."""
    src = _code_only(EDITOR_JS.read_text(encoding="utf-8"))
    assert "getValue: function ()" in src
    assert "view ? view.state.doc.toString() : null" in src


def test_a_stale_mirror_no_longer_costs_the_comment():
    """The property this whole bridge exists for, driven rather than asserted
    about. `commentValue` is pure over its two inputs, so node can run it with
    a deliberately WRONG textarea beside a live editor: the editor wins."""
    src = _code_only(PAGES_JS.read_text(encoding="utf-8"))
    start = src.index("function commentValue(box)")
    body = src[start : src.index("\n  function ", start + 10)]
    def run(active: str) -> str:
        return _node_run(
            "const window = { AgnesIssueEditor: { active: () => %s, getValue: () => 'what they typed' } };\n"
            % active
            + body
            + "\nprocess.stdout.write(commentValue({ value: 'a stale mirror' }));\n"
        )

    assert run("true") == "what they typed", "a live editor must win over the mirror"
    assert run("false") == "a stale mirror", "with no editor the textarea IS the model"


# ── The preview: which markers hide, driven through the real parser ─────
#
# The committed bundle loads under node with no DOM, and parsing plus
# decorating a state needs none, so these run the SHIPPED parser and the
# SHIPPED rule rather than a description of either. The bundle goes first:
# the page's own globals are all it needs, and `_preview` is handed the
# module because node has no <script> tag to load it through.


def _with_bundle(fn: str, inputs: list, renderer: bool) -> list:
    """`AgnesIssueEditor[fn](bundle, ...input)` for each input, in one node
    process with the bundle loaded, because it is half a megabyte to parse.

    The thread's renderer, when asked for, goes AFTER the bundle: its DOM
    stand-in defines `document`, and CodeMirror probes that global when it
    loads."""
    script = (
        BUNDLE.read_text(encoding="utf-8")
        + "\nglobalThis.AgnesCodeMirror = AgnesCodeMirror;\n"
        + ((DOM_SHIM + "\n" + MARKDOWN_JS.read_text(encoding="utf-8") + "\n") if renderer else "")
        + EDITOR_JS.read_text(encoding="utf-8")
        + "\nprocess.stdout.write(JSON.stringify("
        + json.dumps(inputs)
        + ".map(function (args) { return globalThis.AgnesIssueEditor."
        + fn
        + ".apply(null, [globalThis.AgnesCodeMirror].concat(args)); })));\n"
    )
    return json.loads(_node_run(script))


def _shown_many(cases: list[tuple[str, int]], renderer: bool = True) -> list[str]:
    """What the box shows for each (document, caret) pair: the text with
    every hidden range cut out, and link-look text between « and ».

    The thread's renderer is loaded beside it, as both pages load it,
    because the editor asks it which links are links."""
    return _with_bundle("_preview", [list(c) for c in cases], renderer)


def _shown(doc: str, caret: int) -> str:
    return _shown_many([(doc, caret)])[0]


@pytest.mark.parametrize(
    "doc",
    [
        "see ![alt](https://x.com/a.png) here",
        "see <https://x.com> here",
        "see https://x.com here",
        "[ref]: https://x.com",
    ],
)
def test_the_preview_never_promises_what_the_thread_will_not_render(doc: str):
    """CodeMirror parses more markdown than js/issue_markdown.js renders, and
    `LinkMark`/`URL` are shared by links, images, autolinks and reference
    definitions. Hiding them previewed `![alt](url)` as the word `alt`,
    promising a picture, while the reader got the raw source. Each of these
    reaches the thread as its source text, so the box shows it that way."""
    shown = _shown_many([(doc + "\nnext", len(doc) + 5)])[0]
    assert shown == doc + "\nnext"
    assert tags(render(doc)) == ["p"], "if the renderer grows this construct, the preview may follow"


def test_inline_marks_hide_when_the_caret_leaves_them():
    """The baseline every other construct is held to."""
    doc = "**bold** text\nnext"
    assert _shown(doc, len(doc)) == "bold text\nnext"
    assert _shown(doc, 3) == doc, "a caret inside the span shows its markers"


def test_a_code_block_hides_its_fences_when_the_caret_is_elsewhere():
    """The reported bug. Bold hid its asterisks the moment the caret left
    the line, and a code block kept both fence lines on screen wherever the
    caret was. A fence is alone on its line, so the LINE goes, or the code
    would sit between two blank lines."""
    doc = "text\n```\ncode\n```\nafter"
    assert _shown(doc, len(doc)) == "text\ncode\nafter"
    assert _shown(doc, 0) == "text\ncode\nafter"


def test_a_code_block_shows_its_fences_while_the_caret_is_inside():
    """Same reveal rule as inline marks: the caret touching the CONSTRUCT,
    fences included, brings both fences back."""
    doc = "text\n```\ncode\n```\nafter"
    inside = doc.index("code") + 2
    end_of_closing = doc.index("\nafter")
    assert _shown_many([(doc, inside), (doc, end_of_closing), (doc, doc.index("```"))]) == [doc, doc, doc]


def test_fence_hiding_follows_the_parser_on_every_spelling():
    """What a fence is comes from the syntax tree, which follows the same
    CommonMark rules js/issue_markdown.js does: tildes, an info string, a
    longer outer fence around a shorter one, and an unterminated fence
    running to the end of the document."""
    docs = ["```js\nx\n```\nz", "~~~\nx\n~~~\nz", "````\n```\n````\nz", "```\n```\nz"]
    cases = [(d, len(d)) for d in docs] + [("a\n```\nnever closed", 0)]
    assert _shown_many(cases) == ["x\nz", "x\nz", "```\nz", "\nz", "a\nnever closed"]


def test_a_fence_sharing_its_line_loses_only_its_backticks():
    """`- ` or `> ` before a fence is the list item or quote the block opens
    in, so that line stays and only the fence goes. And every `>` of a
    quoted code block hides, not just the first one: the later ones sit
    inside the fence's node, and read as the fence's markers they stayed."""
    listed = "- ```\n  y\n  ```\n\nz"
    quoted = "> ```\n> code\n> ```\n\nz"
    shown = _shown_many([(listed, len(listed)), (quoted, len(quoted))])
    assert shown[0] == "- \n  y\n\nz"
    assert ">" not in shown[1] and "`" not in shown[1], shown[1]
    assert "code" in shown[1]


def test_a_bare_url_stays_on_screen():
    """`URL` is a hidden mark because inside `[text](url)` it is the
    destination. GFM also parses a bare `https://...` or `www.` address as a
    `URL` node, straight under the paragraph, and with the paragraph as its
    "construct" the whole address vanished the moment the caret left the
    paragraph. The thread renders it as the text it is."""
    docs = ["see https://example.com here\n\nnext", "see www.example.com\n\nnext"]
    assert _shown_many([(d, len(d)) for d in docs]) == docs


def test_a_link_the_thread_renders_previews_as_its_text():
    """The destination, a title and the spaces around them all go, not just
    the bracket characters: `[a]( http://u )` used to preview as `a` plus two
    stray spaces, and a title as a quoted string after the text."""
    docs = ["[t](http://u) x\n\nnext", '[t](http://u "title")\n\nnext', "[a]( http://u )\n\nnext", "[**b**](/p)\n\nnext"]
    assert _shown_many([(d, len(d)) for d in docs]) == [
        "«t» x\n\nnext",
        "«t»\n\nnext",
        "«a»\n\nnext",
        "«b»\n\nnext",
    ]


def test_a_link_shows_its_source_while_the_caret_is_in_it():
    doc = "[t](http://u) x"
    assert _shown(doc, 2) == "[«t»](http://u) x"


@pytest.mark.parametrize(
    "doc",
    [
        "[WIP] fix",
        "[t][ref]",
        "[x]()",
        "[link](u",
        "[t](javascript:alert(1))",
        "[t](//evil.example/x)",
        "[a](<u v>)",
        "[](http://x)",
    ],
)
def test_a_link_the_thread_will_not_render_previews_as_source(doc: str):
    """The parser calls all of these a Link. The renderer builds none of
    them as one (or, for the empty label, shows the address rather than
    nothing), so each used to preview as underlined link text with its
    brackets hidden and reach the reader as literal source. The editor now
    asks js/issue_markdown.js instead of keeping its own rules."""
    body = doc + "\n\nnext"
    assert _shown(body, len(body)) == body


def test_with_no_renderer_on_the_page_nothing_previews_as_a_link():
    """The thread then shows plain text, so the box must not promise more."""
    doc = "[t](http://u)\n\nnext"
    assert _shown_many([(doc, len(doc))], renderer=False) == [doc]


def test_the_link_look_is_not_a_highlight_rule():
    """In the highlight style it would land on everything the PARSER calls a
    link, which is exactly the over-promise the renderer check removes."""
    src = _code_only(EDITOR_JS.read_text(encoding="utf-8"))
    start = src.index("function highlightStyle(")
    body = src[start : src.index("\n  }", start)]
    assert "t.link" not in body


def _parsed_as(docs: list[str]) -> list[list[str]]:
    """The node names the box's parser gives each document."""
    return _with_bundle("_nodes", [[d] for d in docs], renderer=False)


def test_the_box_does_not_parse_blocks_the_thread_never_renders():
    """The renderer knows ATX headings only and has no indented code block.
    The box's parser knew both, so `Title` over `===` previewed as a heading
    with the underline hidden, `text` over `---` as a heading where the
    thread draws a paragraph and a rule, and a line indented four spaces in
    monospace where the thread shows an ordinary paragraph."""
    setext = "Title\n===\n\nnext"
    assert _shown(setext, len(setext)) == setext
    trees = _parsed_as(["Title\n===", "text\n---", "    indented", "## atx"])
    assert not any(n.startswith("SetextHeading") for n in trees[0])
    assert "HorizontalRule" in trees[1] and not any(n.startswith("SetextHeading") for n in trees[1])
    assert "CodeBlock" not in trees[2]
    assert "ATXHeading2" in trees[3], "ATX headings are the renderer's, and stay"


def test_hiding_a_fence_never_touches_the_document():
    """The fences are hidden by DECORATION. The document, which is what
    `getValue` returns, what the counter counts and what gets posted, still
    holds them."""
    src = _code_only(EDITOR_JS.read_text(encoding="utf-8"))
    start = src.index("function hideFence(")
    body = src[start : src.index("\n  function ", start + 10)]
    assert "dispatch" not in body and "changes" not in body
    assert "CM.Decoration.replace({})" in src


# ── The vendored bundle and its recipe ────────────────────────────────────


def test_the_committed_bundle_matches_its_recorded_checksum():
    """The always-on half. It does not prove the recipe still builds this,
    but it does prove nobody hand-edited a 490 KB minified file — which is
    the thing that would quietly make the recipe a lie."""
    digest = hashlib.sha256(BUNDLE.read_bytes()).hexdigest()
    assert digest == CHECKSUM.read_text(encoding="utf-8").split()[0]


def test_the_recipe_pins_every_version_exactly():
    """A floating range would make the reproduce test below fail the day any
    dependency published, and a committed artifact nobody can reproduce is
    an artifact nobody upgrades.

    Note what is asserted: EVERY package in the install closure, not just
    the handful the entry file imports. `npm install` with no lockfile
    resolves anything unnamed through a `^` range, so pinning only the
    direct dependencies left the output free to change under the recipe —
    which is the state this test used to pass in, because it only looked at
    shell variables. build.sh also fails itself if npm pulls in a package
    the list does not name."""
    recipe = BUILD_SH.read_text(encoding="utf-8")
    pins = re.findall(r'^\s*"(@?[\w./@-]+)@([^"]+)"$', recipe, flags=re.MULTILINE)
    assert len(pins) >= 20, f"the closure is ~21 packages; build.sh pins {len(pins)}"
    for name, version in pins:
        assert re.fullmatch(r"\d+\.\d+\.\d+", version), f"{name}@{version} is not an exact version"
    assert "node_modules" in recipe, "build.sh must check for packages it did not pin"
    for floating in ("^", "~", "latest", "*"):
        assert f'@{floating}' not in recipe, floating


def test_the_licenses_entry_records_the_recipe_rather_than_a_url():
    """Every other file in static/vendor/ carries the CDN URL it was
    downloaded from. This one is built, so its provenance is the command —
    and a CDN URL here would be a page fetching it at runtime, which
    on-prem-deployment.md's egress-restricted hosts cannot do."""
    text = LICENSES.read_text(encoding="utf-8")
    entry = text[text.index("## codemirror.min.js") :]
    entry = entry[: entry.index("\n## ")] if "\n## " in entry else entry
    assert "scripts/vendor/codemirror/build.sh" in entry
    # The entry's PROSE says the word "CDN" (explaining why there is none),
    # so what this looks for is a URL, which is what a `Source:` line in
    # every other entry here carries.
    assert not re.search(r"https?://\S*(cdn|unpkg|jsdelivr)", entry, flags=re.I), "a committed bundle has no CDN"


def test_the_issue_pages_load_codemirror_from_nowhere_but_this_instance():
    """`docs/on-prem-deployment.md` supports hosts with no egress, so a
    customer-facing page fetching an editor from a CDN would simply have no
    editor there.

    Scoped to the surfaces this feature owns on purpose, because the repo
    already has a counter-example: `admin_prompts.html` pulls CodeMirror 5
    from cdnjs. That is an admin page, it predates this, and widening this
    assertion to the whole template tree would turn it into a failing test
    about somebody else's decision rather than a guard on this one."""
    pages = [EDITOR_JS, PAGES_JS]
    pages += [ROOT / "app" / "web" / "templates" / n for n in ("me_issues.html", "admin_issues.html")]
    pages += [ROOT / "app" / "web" / "templates" / "_issue_detail_drawer.html"]
    for path in pages:
        assert not re.search(r"https?://[^\s\"']*codemirror", path.read_text(encoding="utf-8"), flags=re.I), path


def test_the_recipe_does_not_add_a_build_step_to_the_repo():
    """No package.json, nothing installed on deploy, nothing in CI. The
    bundler runs once, on the machine of whoever upgrades CodeMirror."""
    assert not (ROOT / "package.json").exists()
    assert not (RECIPE_DIR / "package.json").exists()
    for wf in (ROOT / ".github" / "workflows").rglob("*.yml"):
        assert "scripts/vendor/codemirror" not in wf.read_text(encoding="utf-8"), wf


@pytest.mark.skipif(
    os.environ.get("AGNES_VERIFY_VENDOR_BUNDLE") != "1",
    reason="needs npm and network; set AGNES_VERIFY_VENDOR_BUNDLE=1 to run",
)
def test_the_recipe_reproduces_the_committed_bundle_byte_for_byte():
    """The test the recipe exists for. Opt-in rather than always-on because
    a committed bundle exists precisely so that no build step sits on
    anyone's CI or deploy path — running it here on every lane would put one
    back."""
    if not shutil.which("npm"):
        pytest.skip("npm not available")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "codemirror.min.js"
        subprocess.run(["bash", str(BUILD_SH), str(out)], check=True, capture_output=True, timeout=600)
        assert out.read_bytes() == BUNDLE.read_bytes(), (
            "the committed bundle is not what build.sh produces — rebuild it and update bundle.sha256"
        )
