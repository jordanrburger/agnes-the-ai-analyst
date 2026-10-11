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
