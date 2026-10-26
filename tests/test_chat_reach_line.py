"""The reach line and the inline failure — rendered, not grepped.

`_paintReach` is where seven server states become seven sentences, and it is
the only thing on the page that tells a reader WHY an agent has nothing to
suggest: an agent nobody finished, an agent whose package was deleted, an
agent whose credential expired and an agent whose reader lost the grant all
show no suggestions, and these sentences are the whole difference. Two of them
are also the admin/non-admin split — an infrastructure fact for the person who
can fix it, a different sentence for the person who cannot.

None of that was tested. It is DOM code, so it runs here through node against
a ~60-line fake document rather than through a browser: the functions only
ever call `createElement`, `appendChild`, `classList` and `textContent`, and
a fake that implements exactly those is cheaper than a headless browser and
runs in the same suite as everything else.

`showSuggestionFailure` is in the same file for the same reason — the guard
over it was three `assert "…" in source` greps, which the module it tests says
in its own docstring would pass with the call sitting behind `if (false)`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT = Path("app/web/static/js/chat.js")
DASH = Path("app/web/static/js/chat_dashboard.js")

#: A document with just enough surface for these three functions. `text()`
#: flattens an element to the string a reader would see, which is what every
#: assertion below is about.
_FAKE_DOM = r"""
function mkEl(tag) {
  const el = {
    tagName: tag, children: [], _text: "", className: "", hidden: false,
    id: "", href: "", type: "", dataset: {},
    classList: {
      _own: new Set(),
      add(c) { this._own.add(c); },
      remove(c) { this._own.delete(c); },
      toggle(c, on) { if (on) this._own.add(c); else this._own.delete(c); },
      contains(c) { return this._own.has(c); },
    },
    appendChild(c) { this.children.push(c); return c; },
    append(...cs) { for (const c of cs) this.children.push(c); },
    addEventListener(name, fn) { (this._on ||= {})[name] = fn; },
    setAttribute(k, v) { (this._attrs ||= {})[k] = v; },
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v); this.children = []; },
  };
  return el;
}
// The painter sets `className` as a string for the chips and uses
// `classList.add` for the note, so a probe that reads only one of the two
// silently sees nothing.
function hasClass(el, c) {
  return el.classList.contains(c) || String(el.className || "").split(/\s+/).includes(c);
}
function text(el) {
  if (!el) return "";
  let out = el._text || "";
  for (const c of el.children) out += (out && c._text ? " " : "") + text(c);
  return out.trim();
}
const REGISTRY = {};
const document = {
  createElement: mkEl,
  getElementById(id) { return REGISTRY[id] || null; },
};
"""


def _slice(src: str, opener: str) -> str:
    start = src.index(opener)
    end = src.index("\n}\n", start) + 3
    return src[start:end].replace("export function", "function", 1)


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    out = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def paint(block, *, is_admin: bool, tables_total=7, brand: str | None = None) -> dict:
    """Run `_paintReach` over `block` and report what a reader would see.

    ``brand`` registers a `#chat-agent-select` carrying `data-brand`, which is
    what a white-labelled instance renders — the copy that names the product
    reads it from there."""
    src = CHAT.read_text(encoding="utf-8")
    script = "\n".join(
        [
            _FAKE_DOM,
            # The vocabulary the painter switches on, sliced with it.
            src[src.index("const AGENT_BLOCKED_STATES = {") : src.index("/** The reach line")],
            _slice(src, "function _paintReach(reach, block) {"),
            _slice(src, "function _listNames(items) {"),
            # Names the product in the degraded copy, and reads the brand off
            # `#chat-agent-select` — absent from this document, so these
            # assertions see the "Agnes" fallback. `TestWhoseNameIsInTheCopy`
            # registers one.
            _slice(src, "function _brandName() {"),
            "const _capabilitySnapshot = () => (%s);"
            % json.dumps({"is_admin": is_admin, "tables_total": tables_total}),
            ""
            if brand is None
            else (
                "REGISTRY['chat-agent-select'] = mkEl('div');"
                "REGISTRY['chat-agent-select'].dataset.brand = %s;" % json.dumps(brand)
            ),
            "const el = mkEl('p');",
            "_paintReach(el, %s);" % json.dumps(block),
            """console.log(JSON.stringify({
                 text: text(el),
                 isNote: el.classList.contains('is-note'),
                 links: el.children.filter(c => c.href).map(c => ({href: c.href, label: c._text})),
                 marks: el.children.filter(c => hasClass(c, 'is-blocked')).map(c => c._text),
               }));""",
        ]
    )
    return _node(script)


def _pkg(name: str, status: str) -> dict:
    return {"kind": "data_package", "name": name, "status": status}


def _block(state: str, reach: list, *, scoped=True, blocked=None, reach_more=0) -> dict:
    return {
        "state": state,
        "reach": reach,
        "scoped": scoped,
        "blocked": blocked if blocked is not None else sum(1 for i in reach if i["status"] != "ready"),
        "reach_more": reach_more,
        "skills": [],
        "skills_more": 0,
        "starters": [],
    }


class TestWhatTheReachLineSays:
    def test_a_ready_agent_names_what_it_reaches(self):
        got = paint(
            _block("ready", [_pkg("Revenue Core", "ready"), _pkg("Customer 360", "ready")]),
            is_admin=True,
        )
        assert got["text"] == "Revenue Core Customer 360"
        assert got["isNote"] is False
        assert got["marks"] == []

    def test_an_unscoped_block_claims_no_list(self):
        got = paint(_block("unscoped", [], scoped=False), is_admin=False)
        assert got["text"] == "Everything you can reach"

    def test_an_unscoped_block_on_an_instance_with_nothing_says_so(self):
        got = paint(_block("unscoped", [], scoped=False), is_admin=True, tables_total=0)
        assert got["text"] == "Nothing connected yet"

    def test_a_member_is_told_nothing_is_shared_not_that_nothing_exists(self):
        """ "Nothing connected" is a claim about the INSTANCE, and a member with
        no grants may be looking at a full one."""
        got = paint(_block("unscoped", [], scoped=False), is_admin=False, tables_total=0)
        assert got["text"] == "Nothing shared with you yet"

    def test_an_unknown_table_count_concludes_nothing(self):
        """`null` is "the registry could not be read". It must not produce the
        emptiness sentence."""
        got = paint(_block("unscoped", [], scoped=False), is_admin=False, tables_total=None)
        assert got["text"] == "Everything you can reach"

    def test_a_deleted_scope_does_not_read_as_never_assigned(self):
        got = paint(_block("scope_gone", []), is_admin=False)
        assert got["text"].startswith("Some attached data is no longer available.")
        assert got["links"] == [{"href": "/agents", "label": "Choose data"}]
        assert got["isNote"] is True

    def test_an_empty_scope_says_empty_rather_than_unavailable(self):
        """ "Unavailable right now" about a package that has never held a table
        tells the reader to wait for something that is not coming."""
        got = paint(_block("scope_empty", [_pkg("Pricing Experiments", "no_tables")]), is_admin=True)
        assert "Its data has no tables yet." in got["text"]
        assert "unavailable" not in got["text"].lower()

    def test_a_revoked_scope_is_named_for_everyone(self):
        got = paint(_block("all_revoked", [_pkg("Marketing Attribution", "not_granted")]), is_admin=False)
        assert "You no longer have access" in got["text"]
        assert "Marketing Attribution" in got["text"]
        assert got["links"] == [{"href": "/agents", "label": "Choose data"}]


class TestTheAdminSplitOnAFailingSource:
    def test_an_admin_gets_the_source_and_the_page_that_fixes_it(self):
        got = paint(_block("all_blocked", [_pkg("Support Ops", "source_unreadable")]), is_admin=True)
        assert got["text"].startswith("Agnes can't sign in to Support Ops right now.")
        assert got["links"] == [{"href": "/admin/data-sources", "label": "Check the source"}]

    def test_everyone_else_is_told_it_is_unavailable_and_who_to_ask(self):
        """They cannot act on an expired credential, and a landing page is not
        where someone learns that an unfamiliar system lost its token — but
        they still need the one route that ends this."""
        got = paint(_block("all_blocked", [_pkg("Support Ops", "source_unreadable")]), is_admin=False)
        assert "Support Ops" not in got["text"], "a member was told which source failed"
        assert "isn't available right now" in got["text"]
        assert "Ask your admin" in got["text"]
        assert got["links"] == [], "a member was offered a page they cannot open"

    def test_a_revoked_grant_is_never_named_as_an_unreadable_source(self):
        """Mixed reasons resolve to `all_blocked` server-side. The client used
        to re-derive the cause and named a revoked package as a source an admin
        should go and check."""
        got = paint(
            _block(
                "all_blocked",
                [_pkg("Support Ops", "source_unreadable"), _pkg("Marketing Attribution", "not_granted")],
            ),
            is_admin=True,
        )
        assert "Marketing Attribution" not in got["text"]
        assert "Agnes can't sign in to some of its sources right now." in got["text"]


class TestWhenNamingThemAllWouldBeAParagraph:
    def test_a_partly_degraded_agent_names_the_source_and_the_verb(self):
        """ "Unavailable" is one word for three unrelated things — the package is
        gone, your access is gone, or the source is down. It is the third, and
        the chip says which, in the same words as the all-blocked sentence."""
        got = paint(
            _block("ready", [_pkg("Revenue Core", "ready"), _pkg("Support Ops", "source_unreadable")]),
            is_admin=True,
        )
        assert got["marks"] == ["Agnes can't sign in to Support Ops right now"]

    def test_an_empty_package_keeps_its_own_wording_when_partly_ready(self):
        """The all-blocked branch got this right and the partial one collapsed
        both into "unavailable"."""
        got = paint(
            _block("ready", [_pkg("Revenue Core", "ready"), _pkg("Pricing Experiments", "no_tables")]),
            is_admin=True,
        )
        assert got["marks"] == ["Pricing Experiments still empty"]

    def test_a_member_is_not_shown_the_infrastructure_marks(self):
        got = paint(
            _block("ready", [_pkg("Revenue Core", "ready"), _pkg("Support Ops", "source_unreadable")]),
            is_admin=False,
        )
        assert got["marks"] == []
        assert got["text"] == "Revenue Core"

    def test_a_wide_outage_reports_the_count_rather_than_the_names(self):
        """One dead connection can be pinned behind thirty packages, and for an
        admin the caller's reach is every package on the instance — so the
        names are capped server-side and the count is the message."""
        got = paint(
            _block(
                "unscoped",
                [_pkg("A", "source_unreadable"), _pkg("B", "source_unreadable")],
                scoped=False,
                blocked=30,
            ),
            is_admin=True,
        )
        assert got["marks"] == ["Agnes can't sign in to 30 sources right now"]

    def test_a_revoked_mark_is_the_readers_own_and_not_admin_gated(self):
        got = paint(
            _block("ready", [_pkg("Revenue Core", "ready"), _pkg("Marketing", "not_granted")]),
            is_admin=False,
        )
        assert got["marks"] == ["Marketing no longer shared with you"]


class TestTensOfBuckets:
    """An agent pointed at tens of things, which is the case the line has to
    survive: twelve near-identical names over two lines is not an answer to
    "what can this agent see", and the reader still has to be told there are
    more."""

    def test_a_few_names_then_the_count(self):
        got = paint(
            _block(
                "ready",
                [_pkg(f"Scale Bucket {n:02d}", "ready") for n in range(1, 5)],
                blocked=0,
                reach_more=21,
            ),
            is_admin=True,
        )
        assert got["text"].startswith("Scale Bucket 01")
        assert "and 21 more" in got["text"]
        assert "Scale Bucket 05" not in got["text"]

    def test_no_remainder_chip_when_everything_is_named(self):
        got = paint(
            _block("ready", [_pkg("Revenue Core", "ready")], blocked=0, reach_more=0),
            is_admin=True,
        )
        assert "more" not in got["text"]

    def test_the_skills_remainder_comes_from_the_server_not_the_shown_list(self):
        """It was computed from an already-truncated list two layers up, so an
        agent with fifteen skills showed four and "+8"."""
        got = skills_line(["a", "b", "c", "d"], skills_more=11)
        assert got["text"].endswith("+11")

    def test_skills_say_nothing_when_the_agent_narrows_none(self):
        got = skills_line([], skills_more=0)
        assert got["hidden"] is True


def skills_line(skills, *, skills_more=0) -> dict:
    """Run `_paintSkills` and report what a reader would see."""
    src = CHAT.read_text(encoding="utf-8")
    script = "\n".join(
        [
            _FAKE_DOM,
            _slice(src, "function _paintSkills(el, reachData) {"),
            "const el = mkEl('p');",
            "_paintSkills(el, %s);" % json.dumps({"skills": skills, "skills_more": skills_more}),
            "console.log(JSON.stringify({text: text(el), hidden: !!el.hidden}));",
        ]
    )
    return _node(script)


def _failure(*, retry: bool) -> dict:
    """Run `showSuggestionFailure` against the fake document."""
    src = DASH.read_text(encoding="utf-8")
    script = "\n".join(
        [
            _FAKE_DOM,
            "const $ = (id) => document.getElementById(id);",
            "REGISTRY['rdb-actions'] = mkEl('section');",
            "REGISTRY['rdb-actions'].hidden = true;",
            "REGISTRY['rdb-actions-list'] = mkEl('ul');",
            _slice(src, "export function showSuggestionFailure(message, onRetry, opts) {"),
            _slice(src, "function _clearSuggestionFailure() {"),
            "let retried = 0;",
            "showSuggestionFailure('Agnes could not be reached.', %s);"
            % ("() => { retried += 1; }" if retry else "null"),
            # The box is created on first use and registered by id, exactly as
            # the second call would find it.
            "const section = REGISTRY['rdb-actions'];",
            "const box = section.children.find(c => c.id === 'rdb-actions-failure');",
            "REGISTRY['rdb-actions-failure'] = box;",
            "const btn = box && box.children.find(c => c.tagName === 'button');",
            "if (btn && btn._on && btn._on.click) btn._on.click();",
            "showSuggestionFailure('Second failure.');",
            """console.log(JSON.stringify({
                 sectionShown: !section.hidden,
                 boxes: section.children.filter(c => c.id === 'rdb-actions-failure').length,
                 finalText: text(REGISTRY['rdb-actions-failure']),
                 retried,
                 hasRetryButton: !!btn,
               }));""",
        ]
    )
    return _node(script)


class TestTheInlineFailure:
    def test_it_shows_the_row_and_says_what_happened(self):
        got = _failure(retry=True)
        assert got["sectionShown"] is True, "the failure was appended to a hidden row"
        assert "Second failure." in got["finalText"]

    def test_the_retry_runs_the_callers_own_retry(self):
        got = _failure(retry=True)
        assert got["hasRetryButton"] is True
        assert got["retried"] == 1, "the retry button did not call back"

    def test_a_second_failure_reuses_the_one_box(self):
        """Two failures in a row must not stack two bands under the
        suggestions."""
        got = _failure(retry=True)
        assert got["boxes"] == 1

    def test_a_failure_with_no_retry_still_says_what_happened(self):
        got = _failure(retry=False)
        assert got["hasRetryButton"] is False
        assert "Second failure." in got["finalText"]


# ---------------------------------------------------------------------------
# The suggestion row's own geometry
# ---------------------------------------------------------------------------


def test_the_glyph_and_the_question_share_one_line_box():
    """The icon sat 3.1px above the text's line centre.

    `align-items: baseline` on a flex row aligns each item's baseline — and an
    icon span holds no text, so its baseline IS its bottom edge. Aligning that
    to the text's baseline lifts the whole glyph by the descender space.

    The fix is one length used twice: the row starts both items at the top, and
    the icon's height IS the title's line-height, so a centred glyph lands on
    the first line's centre and stays there when a long question wraps.
    Measured after: 0.01px. This pins the three declarations that produce it,
    since a CSS geometry test cannot run in this suite.
    """
    css = Path("app/web/static/css/chat_dashboard.css").read_text(encoding="utf-8")
    landing = css[css.index("#chat-suggested {") :]
    assert "--cld-row-line:" in landing, "the shared line box is gone"
    assert "align-items: flex-start" in landing, (
        "the landing row is back on `baseline`, which lifts a text-less icon box by the descender space"
    )
    for rule in ("height: var(--cld-row-line)", "line-height: var(--cld-row-line)"):
        assert rule in landing, f"the icon and the title no longer share one line box: {rule}"


class TestWhoseNameIsInTheCopy:
    """The degraded line names the product, so on a white-labelled instance it
    has to name THEIRS.

    The hero above it already does: the heading, the description and the agent
    switcher all render `instance.brand`. A sentence saying "Agnes can't sign
    in to Support Ops" under a heading saying "Example Analytics" introduces a
    second product to a reader who has only ever been shown one.
    """

    def test_a_branded_instance_says_its_own_name(self):
        got = paint(
            _block("ready", [_pkg("Revenue Core", "ready"), _pkg("Support Ops", "source_unreadable")]),
            is_admin=True,
            brand="Example Analytics",
        )
        assert got["marks"] == ["Example Analytics can't sign in to Support Ops right now"]

    def test_the_all_blocked_sentence_carries_the_brand_too(self):
        got = paint(
            _block("all_blocked", [_pkg("Support Ops", "source_unreadable")]),
            is_admin=True,
            brand="Example Analytics",
        )
        assert "Example Analytics can't sign in to Support Ops right now." in got["text"]


class TestTheNarrowedButUnnameableAgent:
    """`scope_opaque` — restricted to raw tables or connections, which this
    surface has no display name for. The line has to say that rather than
    claim the default block's "Everything you can reach"."""

    def test_it_says_it_is_narrowed_and_where_to_look(self):
        got = paint(_block("scope_opaque", [], scoped=True), is_admin=True)
        assert got["isNote"] is True
        assert "Narrowed to specific tables." in got["text"]
        assert got["links"] == [{"href": "/agents", "label": "See its data"}]

    def test_a_member_gets_the_same_line(self):
        """Nothing here is an admin fact: the agent is the reader's own, and
        /agents is where its scope lives for both."""
        got = paint(_block("scope_opaque", [], scoped=True), is_admin=False)
        assert "Narrowed to specific tables." in got["text"]

    def test_it_never_says_everything_you_can_reach(self):
        got = paint(_block("scope_opaque", [], scoped=True), is_admin=True)
        assert "Everything you can reach" not in got["text"]


class TestTheTwoGrantStories:
    """`all_revoked` carries two sentences. Telling an admin they "no longer
    have access" to a package they can open in the Library is the failure this
    split exists to stop."""

    def test_a_real_revocation_still_says_so(self):
        got = paint(_block("all_revoked", [_pkg("Support Ops", "not_granted")]), is_admin=False)
        assert "You no longer have access" in got["text"]
        assert got["links"] == [{"href": "/agents", "label": "Choose data"}]

    def test_what_the_agent_cannot_inherit_is_worded_as_the_asymmetry(self):
        got = paint(_block("all_revoked", [_pkg("Support Ops", "not_agent_granted")]), is_admin=True)
        assert "This agent can't reach Support Ops, though you can" in got["text"]
        assert "no longer have access" not in got["text"]
        assert got["links"] == [{"href": "/admin/access", "label": "Check access"}]

    def test_a_member_gets_the_sentence_and_no_false_door(self):
        """Their fix is a stack subscription, which has no web surface."""
        got = paint(_block("all_revoked", [_pkg("Support Ops", "not_agent_granted")]), is_admin=False)
        assert "though you can" in got["text"]
        assert got["links"] == []

    def test_many_of_them_reports_without_naming(self):
        got = paint(
            _block(
                "all_revoked",
                [_pkg(f"Bucket {i}", "not_agent_granted") for i in range(4)],
                blocked=30,
            ),
            is_admin=True,
        )
        assert "This agent can't reach its data, though you can" in got["text"]


def paint_connections(issues) -> dict:
    src = CHAT.read_text(encoding="utf-8")
    script = "\n".join(
        [
            _FAKE_DOM,
            _slice(src, "function _paintConnectionIssues(reach, issues) {"),
            _slice(src, "function _listNames(items) {"),
            "const el = mkEl('p');",
            "_paintConnectionIssues(el, %s);" % json.dumps(issues),
            """console.log(JSON.stringify({
                 text: text(el),
                 isNote: el.classList.contains('is-note'),
                 links: el.children.filter(c => c.href).map(c => ({href: c.href, label: c._text})),
               }));""",
        ]
    )
    return _node(script)


NOTION_HREF = "/library?view=connections&sel=mcp_source%3Anotion"
