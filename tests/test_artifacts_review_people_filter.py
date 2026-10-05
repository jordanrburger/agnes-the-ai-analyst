from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.test_artifacts_review_restart_retry import _HARNESS, REVIEW_JS

_THREADS = [
    {
        "id": "t1",
        "kind": "passage",
        "selector": {"exact": "alpha"},
        "body": "one",
        "status": "open",
        "version_number": 3,
        "author_name": "Alice",
        "author_key": "aaaa",
        "mine": True,
        "replies": [{"id": "r1", "body": "x", "author_name": "Bob", "author_key": "bbbb", "mine": False}],
    },
    {
        "id": "t2",
        "kind": "passage",
        "selector": {"exact": "beta"},
        "body": "two",
        "status": "dismissed",
        "version_number": 3,
        "author_name": "Carol Žák",
        "author_key": "cccc",
        "mine": False,
        "replies": [],
    },
    {
        "id": "t3",
        "kind": "document",
        "selector": {},
        "body": "three",
        "status": "open",
        "version_number": 3,
        "author_name": "Bob",
        "author_key": "bbbb",
        "mine": False,
        "replies": [{"id": "r3", "body": "y", "author_name": "Alice", "author_key": "aaaa", "mine": True}],
    },
]

_PRELUDE = """
Object.defineProperty(global, 'localStorage', { configurable: true, value: { getItem: () => 'all', setItem() {} } });
const anchorMsgs = [];
frame.contentWindow = { postMessage(m) { if (m && m.type === 'pub-anchors') anchorMsgs.push(m.anchors.map((a) => a.tid)); } };
const rows = () => nodes['rv-people-list'].children.map((li) => {
  const box = li.find((n) => n.tagName === 'INPUT');
  return { name: li.find((n) => n.className === 'rv-people-name').textContent, count: li.children[0].children[2].textContent,
           checked: box.checked, box };
});
const visible = () => nodes['rv-threads'].children.map((c) => c.id);
const lastAnchors = () => anchorMsgs[anchorMsgs.length - 1];
let poll = null;
window.setInterval = (f) => { poll = f; return 0; };
let liveCount = 1;
let liveReplies = 0;
El.prototype.focus = function () { document.activeElement = this; };
const realFetch = global.fetch;
global.fetch = (url, init) => (String(url).endsWith('/live')
  ? Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(JSON.stringify({ head_version: 3, comment_threads: liveCount, comment_replies: liveReplies })) })
  : realFetch(url, init));
const start = async () => { await settle(); };
"""


def _run(threads: list, body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _HARNESS
        + _PRELUDE
        + f"stored = {json.dumps(threads)};\n"
        + REVIEW_JS.read_text()
        + "\n(async () => {\n"
        + body
        + "\n})();\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_participants_include_reply_authors_with_thread_counts_and_me_first():
    result = _run(
        _THREADS,
        """
        await start();
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        console.log(JSON.stringify({ hidden: nodes['rv-people'].hidden, rows: rows().map(({ box, ...r }) => r) }));
        """,
    )
    assert result["hidden"] is False
    assert result["rows"] == [
        {"name": "Me", "count": "2", "checked": False},
        {"name": "Alice", "count": "2", "checked": False},
        {"name": "Bob", "count": "2", "checked": False},
        {"name": "Carol Žák", "count": "1", "checked": False},
    ]


def test_people_are_ored_and_anded_with_the_status_filter():
    result = _run(
        _THREADS,
        """
        await start();
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        const pick = (name) => rows().find((r) => r.name === name).box.fire('change');
        pick('Carol Žák');
        const carol = visible();
        pick('Bob');
        const carolOrBob = visible();
        nodes['rv-status-filter'].value = 'open';
        nodes['rv-status-filter'].fire('change');
        const andOpen = visible();
        console.log(JSON.stringify({ carol, carolOrBob, andOpen, count: nodes['rv-count'].textContent }));
        """,
    )
    assert result["carol"] == ["rv-thread-t2"]
    assert result["carolOrBob"] == ["rv-thread-t3", "rv-thread-t2", "rv-thread-t1"]
    assert result["andOpen"] == ["rv-thread-t3", "rv-thread-t1"]
    assert result["count"] == "2 of 3 threads"


def test_search_ignores_case_and_diacritics_and_selected_people_sort_first_on_reopen():
    result = _run(
        _THREADS,
        """
        await start();
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        nodes['rv-people-search'].value = 'zak';
        nodes['rv-people-search'].fire('input');
        const found = rows().map((r) => r.name);
        nodes['rv-people-search'].value = '';
        nodes['rv-people-search'].fire('input');
        rows().find((r) => r.name === 'Carol Žák').box.fire('change');
        const whileOpen = rows().map((r) => r.name);
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        console.log(JSON.stringify({ found, whileOpen, reopened: rows().map((r) => r.name) }));
        """,
    )
    assert result["found"] == ["Carol Žák"]
    assert result["whileOpen"] == ["Me", "Alice", "Bob", "Carol Žák"]
    assert result["reopened"] == ["Me", "Carol Žák", "Alice", "Bob"]


def test_the_people_section_is_hidden_below_two_participants():
    solo = [{**_THREADS[0], "replies": []}]
    result = _run(solo, "await start(); console.log(JSON.stringify({ hidden: nodes['rv-people'].hidden }));")
    assert result["hidden"] is True


def test_anchors_follow_the_filter_and_clear_restores_everything():
    result = _run(
        _THREADS,
        """
        await start();
        const before = lastAnchors();
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        rows().find((r) => r.name === 'Carol Žák').box.fire('change');
        const filtered = lastAnchors();
        const clearShown = !nodes['rv-clear-filters'].hidden;
        nodes['rv-clear-filters'].fire('click');
        console.log(JSON.stringify({ before, filtered, clearShown, after: lastAnchors(), visible: visible(),
          chips: nodes['rv-chips'].children.length, clearHidden: nodes['rv-clear-filters'].hidden }));
        """,
    )
    assert result["before"] == ["t1", "t2"]
    assert result["filtered"] == ["t2"]
    assert result["clearShown"] is True
    assert result["after"] == ["t1", "t2"]
    assert result["visible"] == ["rv-thread-t3", "rv-thread-t2", "rv-thread-t1"]
    assert result["chips"] == 0
    assert result["clearHidden"] is True


def test_clicking_an_author_name_filters_to_that_person_and_marks_matching_replies():
    result = _run(
        _THREADS,
        """
        await start();
        const bob = nodes['rv-thread-t3'].find((n) => n.tagName === 'BUTTON' && n.textContent === 'Bob');
        bob.fire('click');
        const card = nodes['rv-thread-t1'];
        const marked = card.find((n) => n.tagName === 'LI' && n.classList.contains('is-match'));
        console.log(JSON.stringify({ visible: visible(), marked: marked ? marked.id : null,
          chips: nodes['rv-chips'].children.map((c) => c.children[0].textContent),
          empty: nodes['rv-nomatch'].hidden }));
        """,
    )
    assert result["visible"] == ["rv-thread-t3", "rv-thread-t1"]
    assert result["marked"] == "rv-reply-r1"
    assert result["chips"] == ["Bob"]
    assert result["empty"] is True


def test_the_filter_survives_a_reload_and_keeps_a_chip_for_a_vanished_person():
    result = _run(
        _THREADS,
        """
        await start();
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        rows().find((r) => r.name === 'Carol Žák').box.fire('change');
        poll();
        await settle();
        stored = stored.filter((t) => t.id !== 't2');
        liveCount = 2;
        poll();
        await settle();
        console.log(JSON.stringify({ visible: visible(), nomatch: !nodes['rv-nomatch'].hidden,
          chips: nodes['rv-chips'].children.map((c) => c.children[0].textContent),
          stale: nodes['rv-chips'].children[0].className.includes('is-stale') }));
        """,
    )
    assert result["visible"] == []
    assert result["nomatch"] is True
    assert result["chips"] == ["Carol Žák"]
    assert result["stale"] is True


def test_escape_closes_the_menu_and_returns_focus_and_an_outside_click_closes_it():
    result = _run(
        _THREADS,
        """
        await start();
        let focused = null;
        nodes['rv-filter-btn'].focus = () => { focused = 'button'; };
        nodes['rv-filter-btn'].fire('click');
        const opened = [nodes['rv-filter-pop'].hidden, nodes['rv-filter-btn'].getAttribute('aria-expanded')];
        nodes['rv-fmenu'].fire('keydown', { key: 'Escape' });
        const afterEsc = [nodes['rv-filter-pop'].hidden, nodes['rv-filter-btn'].getAttribute('aria-expanded'), focused];
        nodes['rv-filter-btn'].fire('click');
        document.listeners.click.forEach((f) => f({ target: new El('div') }));
        console.log(JSON.stringify({ opened, afterEsc, afterOutside: nodes['rv-filter-pop'].hidden }));
        """,
    )
    assert result["opened"] == [False, "true"]
    assert result["afterEsc"] == [True, "false", "button"]
    assert result["afterOutside"] is True


def test_a_new_reply_refreshes_the_people_list_and_keyboard_focus_survives_rerenders():
    result = _run(
        _THREADS,
        """
        await start();
        await poll();
        await settle();
        nodes['rv-filter-btn'].fire('click');
        nodes['rv-people-search'].fire('focus');
        rows().find((r) => r.name === 'Bob').box.fire('change');
        await settle();
        const focusedAfterPick = document.activeElement && document.activeElement.getAttribute('data-key');
        stored[1].replies.push({ id: 'r9', body: 'z', author_name: 'Dave', author_key: 'dddd', mine: false });
        liveReplies = 1;
        await poll();
        await settle();
        console.log(JSON.stringify({ focusedAfterPick, names: rows().map((r) => r.name),
          focusedAfterReload: document.activeElement && document.activeElement.getAttribute('data-key'),
          focusInList: nodes['rv-people-list'].contains(document.activeElement) }));
        """,
    )
    assert result["focusedAfterPick"] == "k:bbbb"
    assert "Dave" in result["names"]
    assert result["focusedAfterReload"] == "k:bbbb"
    assert result["focusInList"] is True
