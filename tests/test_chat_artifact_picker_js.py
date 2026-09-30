"""The composer's "+ → Artifact" picker (Ask Agnes in Artifacts, #2983 PR D):
`app/web/static/js/chat_artifact_picker.js` run under node — the reference
a pasted link yields, the search filter, the chip label, and the staged
list's cap, de-duplication, take/restore round trip and wire shape. The
dialog's fetch and DOM wiring live in chat.js and are pinned by source
assertions here, next to the template's menu item and chip strip.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PICKER = ROOT / "app" / "web" / "static" / "js" / "chat_artifact_picker.js"
CHAT_JS = ROOT / "app" / "web" / "static" / "js" / "chat.js"
CHAT_TEMPLATE = ROOT / "app" / "web" / "templates" / "chat.html"
CHAT_CSS = ROOT / "app" / "web" / "static" / "css" / "chat.css"


def _run(script: str) -> object:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = "global.window = global;\n" + PICKER.read_text() + "\nconst P = window.ChatArtifactPicker;\n" + script
    out = subprocess.run([node, "-"], input=src, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_pasted_link_yields_only_its_reference():
    cases = {
        "shr_AbC-123_": "shr_AbC-123_",
        "  art1  ": "art1",
        "https://artifacts.example.com/p/shrPublic9": "shrPublic9",
        "https://artifacts.example.com/p/shrPublic9/v/3/embed?c=code&ask=1": "shrPublic9",
        "https://example.com/artifacts/artId-1": "artId-1",
        "https://example.com/artifacts/artId-1/ask?v=2": "artId-1",
        "/artifacts/artId-2": "artId-2",
        "https://example.com/chat?artifact=shrDiscuss": "shrDiscuss",
        "https://example.com/p/": None,
        "https://example.com/other/thing": None,
        "not a ref at all": None,
        "x" * 65: None,
        "": None,
        "https://example.com/p/../../etc": None,
    }
    got = _run(f"console.log(JSON.stringify(Object.keys({json.dumps(cases)}).map((k) => [k, P.parseRef(k)])));")
    assert dict(got) == cases


def test_filter_matches_title_and_owner_case_insensitively():
    rows = [
        {"id": "a", "title": "Quarterly Report", "owner_name": "Ann", "owner_email": "ann@example.com"},
        {"id": "b", "title": "Churn deep-dive", "owner_name": "Bob", "owner_email": "bob@example.com"},
        {"id": "c", "title": None, "owner_name": "Ann Other"},
    ]
    got = _run(
        f"const rows = {json.dumps(rows)};"
        "console.log(JSON.stringify(['', 'quarter', 'ANN', 'bob@', 'nothing'].map((q) => P.filterRows(rows, q).map((r) => r.id))));"
    )
    assert got == [["a", "b", "c"], ["a"], ["a", "c"], ["b"], []]


def test_chip_label_is_title_and_version_never_markup():
    items = [
        {"ref": "a", "title": "Quarterly report", "version": 3},
        {"ref": "b", "title": "<b>bold</b> & co", "version": None},
        {"ref": "shr_x", "title": "", "version": 2},
        {"ref": "c", "title": "x" * 80, "version": 1},
    ]
    got = _run(f"console.log(JSON.stringify({json.dumps(items)}.map(P.chipLabel)));")
    assert got[0] == "Quarterly report · v3"
    assert got[1] == "<b>bold</b> & co"
    assert got[2] == "Artifact shr_x · v2"
    assert got[3] == "x" * 59 + "… · v1"


def test_rows_from_a_server_query_are_shown_as_is_only_while_they_answer_the_current_input():
    """the server searches summary, keywords and tags too;
    re-filtering its answer by title/owner hid valid hits. Devin (round 2):
    treating ANY loaded query as the answer kept stale results — "sales"
    rows while "finance" is typed — clickable until the new request
    returned. Rows loaded FOR the query in the box (trim and case aside)
    are the answer as-is; for any other input, the initial page included,
    they are narrowed client-side while the server's answer is on its way."""
    rows = [
        {"id": "a", "title": "Quarterly Report", "owner_name": "Ann"},
        {"id": "b", "title": "Churn deep-dive", "owner_name": "Bob"},  # matched server-side on a keyword
    ]
    got = _run(
        f"const rows = {json.dumps(rows)};"
        "console.log(JSON.stringify(["
        "P.rowsToShow(rows, 'revenue', 'revenue').map((r) => r.id),"
        "P.rowsToShow(rows, 'Revenue ', ' revenue').map((r) => r.id),"
        "P.rowsToShow(rows, '', 'quarter').map((r) => r.id),"
        "P.rowsToShow(rows, '', '').map((r) => r.id),"
        "P.rowsToShow(rows, 'quarter', 'quarterly rep').map((r) => r.id),"
        "P.rowsToShow(rows, 'sales', 'finance').map((r) => r.id),"
        "P.rowsToShow(rows, 'sales', '').map((r) => r.id),"
        "]));"
    )
    assert got == [["a", "b"], ["a", "b"], ["a"], ["a", "b"], ["a"], [], ["a", "b"]]
    js = CHAT_JS.read_text()
    assert 'picker.rowsToShow(_artifactRows, _artifactRowsQuery, pastedRef ? "" : query)' in js


def test_items_come_from_rows_by_internal_id_and_from_refs_with_the_list_lending_the_title():
    rows = [{"id": "art1", "share_id": "shr1", "title": "One", "head_version": 4}]
    got = _run(
        f"const rows = {json.dumps(rows)};"
        "console.log(JSON.stringify([P.itemFromRow(rows[0]), P.itemFromRef('shr1', rows), P.itemFromRef('art1', rows),"
        " P.itemFromRef('unknown9', rows), P.itemFromRef('bad ref', rows), P.itemFromRow({})]));"
    )
    assert got[0] == {"ref": "art1", "id": "art1", "title": "One", "version": 4}
    assert got[1] == {"ref": "shr1", "id": "art1", "title": "One", "version": 4}
    assert got[2] == {"ref": "art1", "id": "art1", "title": "One", "version": 4}
    assert got[3] == {"ref": "unknown9", "id": None, "title": "", "version": None}
    assert got[4] is None and got[5] is None


def test_the_staged_list_caps_at_five_dedupes_by_artifact_and_round_trips():
    got = _run(
        """
const events = [];
P.onChange((items) => events.push(items.map((i) => i.ref)));
const results = [];
results.push(P.stage({ref: 'art1', id: 'art1', title: 'One', version: 1}));
results.push(P.stage({ref: 'shr1', id: 'art1', title: 'One', version: 1}));   // same artifact by share id
results.push(P.stage({ref: 'art1', id: 'art1', title: 'One', version: 1}));   // same ref
for (let i = 2; i <= 5; i++) results.push(P.stage({ref: 'art' + i, id: 'art' + i, title: 'T' + i, version: i}));
results.push(P.stage({ref: 'art6', id: 'art6', title: 'Six', version: 6}));   // over the cap
results.push(P.stage({ref: 'bad ref', id: null, title: '', version: null}));
const full = P.isFull();
P.unstage('art3');
const afterRemove = P.list().map((i) => i.ref);
const taken = P.take();
const emptied = P.count();
P.stage({ref: 'art9', id: 'art9', title: 'Nine', version: 9});
P.restore(taken);
const restored = P.list().map((i) => i.ref);
const wire = P.toWire(P.list());
console.log(JSON.stringify({results, full, afterRemove, taken: taken.map((i) => i.ref), emptied, restored, wire, events: events.length}));
"""
    )
    assert got["results"] == ["added", "duplicate", "duplicate", "added", "added", "added", "added", "full", "invalid"]
    assert got["full"] is True
    assert got["afterRemove"] == ["art1", "art2", "art4", "art5"]
    assert got["taken"] == ["art1", "art2", "art4", "art5"] and got["emptied"] == 0
    # The refused message's chips come back AHEAD of what was staged since,
    # still under the cap — five in total, `art9` kept.
    assert got["restored"] == ["art1", "art2", "art4", "art5", "art9"]
    assert got["wire"] == [{"ref": r} for r in ["art1", "art2", "art4", "art5", "art9"]]
    assert got["events"] >= 8


def test_the_template_offers_the_menu_item_the_dialog_and_the_chip_strip_in_the_right_order():
    html = CHAT_TEMPLATE.read_text()
    menu = html[html.index('id="chat-plus-menu"') : html.index("</ul>", html.index('id="chat-plus-menu"'))]
    actions = [m for m in menu.split('data-upload-action="')[1:]]
    order = [a.split('"')[0] for a in actions]
    assert order == ["data", "store", "media", "artifact", "existing"]
    assert "Artifact</span>" in menu
    assert 'id="chat-artifact-overlay"' in html and 'id="chat-artifact-search"' in html
    assert 'id="chat-artifact-list"' in html and 'id="chat-artifact-chips"' in html
    # The chip strip sits with the attachment strip, above the composer pill.
    assert (
        html.index('id="chat-attachments"') < html.index('id="chat-artifact-chips"') < html.index('id="chat-plus-btn"')
    )
    # A classic script, defined before the chat module runs.
    assert html.index("js/chat_artifact_picker.js") < html.index("js/chat.js")


def test_chat_js_sends_the_refs_on_the_frame_and_renders_titles_as_text():
    js = CHAT_JS.read_text()
    assert "client_msg_id: submitId, ..._artifactsField(picker, pendingArtifacts)" in js
    assert "{ artifacts: picker.toWire(artifacts) }" in js
    # The transcript: chips + question through the shared parser, text only.
    block = js[js.index("let attachedItems = null") : js.index("} else if (!parts) {")]
    assert "window.GroundedSelection.splitAttached(" in block
    assert "innerHTML" not in block and "renderAnswerMarkdown" not in block
    # The chip node and the take-back are exercised under node in
    # tests/test_chat_artifact_attachment_wiring_js.py.
    assert "_artifactChipsNode(attachedItems)" in block and "_originalTextDisclosure(m.content" in block
    # The dialog's search box takes a pasted link through the one parser.
    assert "picker.parseRef(" in js
    assert "/api/artifacts?" in js


def test_the_chip_classes_have_css_rules():
    css = CHAT_CSS.read_text()
    for cls in ("cloud-chat-artifact-chip", "msg-artifact-chips", "msg-artifact-chip", "cloud-chat-artifact-row"):
        assert f".{cls}" in css, cls


def test_restore_is_all_or_nothing_and_can_stage_says_so_first():
    """`restore` merged a refused submit's chips ahead
    of what was staged since and re-staged under the cap — five old chips
    silently evicted the reader's newer pick. Now `canStage(items)` answers
    whether the union (same de-duplication as `stage`) fits, and `restore`
    either stages every item, ahead, and returns true, or changes nothing
    and returns false."""
    got = _run(
        """
const five = [1, 2, 3, 4, 5].map((i) => ({ ref: 'old' + i, id: 'old' + i, title: 'O' + i, version: i }));
const before = { empty: P.canStage(five), six: P.canStage(five.concat([{ ref: 'old6', id: 'old6', title: '', version: null }])) };
P.stage({ ref: 'new1', id: 'new1', title: 'N', version: 1 });
const cannot = P.canStage(five);
const refused = P.restore(five);
const untouched = P.list().map((i) => i.ref);
const dupFits = P.canStage([{ ref: 'shrNew1', id: 'new1', title: 'N', version: 1 }, five[0], five[1], five[2], five[3]]);
P.unstage('new1');
const ok = P.restore(five);
console.log(JSON.stringify({ before, cannot, refused, untouched, dupFits, ok, after: P.list().map((i) => i.ref), none: P.restore([]) }));
"""
    )
    assert got["before"] == {"empty": True, "six": False}
    assert got["cannot"] is False and got["refused"] is False and got["untouched"] == ["new1"]
    assert got["dupFits"] is True, "an item already staged (by id) costs no slot"
    assert got["ok"] is True and got["after"] == ["old1", "old2", "old3", "old4", "old5"]
    assert got["none"] is True, "nothing to restore is not a failure"


def test_restore_over_the_cap_keeps_every_chip_and_blocks_only_the_send():
    """a submit whose connection failed while
    the reader had staged new chips lost its original chips when the union
    did not fit under the cap. A pre-send-failure restore NEVER drops
    anything: `restore(items, { overCap: true })` takes every returning
    chip even over the cap; the strip then says "6 of 5 — remove one to
    send" (`overCap()` / `overCapLabel()`), staging more is still refused,
    and the send is blocked client-side until the reader is back under the
    cap. The plain `restore` keeps its all-or-nothing rule."""
    got = _run(
        """
const five = [1, 2, 3, 4, 5].map((i) => ({ ref: 'old' + i, id: 'old' + i, title: 'O' + i, version: i }));
P.stage({ ref: 'new1', id: 'new1', title: 'N', version: 1 });
const plain = P.restore(five);
const over = P.restore(five, { overCap: true });
const state = { over, plain, count: P.count(), overCap: P.overCap(), label: P.overCapLabel(), full: P.isFull(), more: P.stage({ ref: 'x', id: 'x', title: '', version: null }),
  order: P.list().map((i) => i.ref) };
P.unstage('new1');
const under = { count: P.count(), overCap: P.overCap(), label: P.overCapLabel() };
P.stage({ ref: 'a', id: 'a', title: '', version: null }); P.stage({ ref: 'b', id: 'b', title: '', version: null });
const two = P.restore([{ ref: 'a', id: 'a', title: '', version: null }, { ref: 'c', id: 'c', title: '', version: null }, { ref: 'd', id: 'd', title: '', version: null }], { overCap: true });
console.log(JSON.stringify({ state, under, twoOver: { two, count: P.count(), label: P.overCapLabel() } }));
"""
    )
    assert got["state"]["plain"] is False, "the plain restore stays all-or-nothing"
    assert got["state"]["over"] is True
    assert got["state"] == {**got["state"], "count": 6, "overCap": True, "label": "6 of 5 — remove one to send", "full": True, "more": "full",
                            "order": ["old1", "old2", "old3", "old4", "old5", "new1"]}
    assert got["under"] == {"count": 5, "overCap": False, "label": ""}
    # Staging over a full list is refused, so the restore of three adds three.
    assert got["twoOver"] == {"two": True, "count": 8, "label": "8 of 5 — remove three to send"}


def test_a_listed_chip_keeps_its_reader_url_for_the_dock_but_never_sends_it():
    """"Show beside chat" on a staged chip (#2983) frames the artifact's
    reader URL, which a list row carries. The wire stays refs only, and the
    chip gets whatever the page adds through `bindStrip`'s third argument."""
    got = _run(
        r"""
const row = { id: 'art1', title: 'One', head_version: 2, url: 'https://reader.example.com/p/shr1' };
const bad = { id: 'art2', title: 'Two', head_version: 1, url: 'javascript:alert(1)' };
P.stage(P.itemFromRow(row));
P.stage(P.itemFromRow(bad));
class El { constructor(t) { this.tag = t; this.children = []; this.dataset = {}; this.textContent = ''; } appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); } get firstChild() { return this.children[0] || null; }
  setAttribute() {} addEventListener() {} }
const doc = { createElement: (t) => new El(t) };
const strip = new El('div'); strip.ownerDocument = doc;
const seen = [];
P.bindStrip(strip, null, (item) => { seen.push(item.url || null); const b = new El('button'); b.textContent = 'Show beside chat'; return item.url ? b : null; });
console.log(JSON.stringify({ staged: P.list().map((i) => i.url || null), wire: P.toWire(P.list()), seen,
  extras: strip.children.map((c) => c.children.filter((x) => x.textContent === 'Show beside chat').length) }));
"""
    )
    assert got["staged"] == ["https://reader.example.com/p/shr1", None]
    assert got["wire"] == [{"ref": "art1"}, {"ref": "art2"}]
    assert got["seen"] == ["https://reader.example.com/p/shr1", None]
    assert got["extras"] == [1, 0]
