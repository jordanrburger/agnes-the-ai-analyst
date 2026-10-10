from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.test_artifacts_review_restart_retry import _HARNESS, REVIEW_JS

_KEY = "agnes.review.status-filter"
_ORDER_KEY = "agnes.review.thread-order"


def _thread(tid: str, status: str, kind: str = "passage", **extra) -> dict:
    return {
        "id": tid,
        "kind": kind,
        "selector": {"exact": tid} if kind == "passage" else {},
        "body": tid,
        "status": status,
        "version_number": 3,
        "author_name": "Alice",
        "author_key": "aaaa",
        "mine": False,
        "replies": [],
        **extra,
    }


_MIXED = [
    _thread("t1", "open"),
    _thread("t2", "addressed", addressed_in_version=3, replies=[{"id": "r2", "body": "done", "mine": False}]),
    _thread("t3", "dismissed"),
    _thread("t4", "open", kind="document"),
]

_PRELUDE = (
    f"const KEY = '{_KEY}';\nconst ORDER_KEY = '{_ORDER_KEY}';"
    + """
const anchorMsgs = [];
frame.contentWindow = { postMessage(m) { if (m && m.type === 'pub-anchors') anchorMsgs.push(m.anchors.map((a) => a.tid)); } };
const saved = {};
let storageBroken = false;
Object.defineProperty(global, 'localStorage', { configurable: true, value: {
  getItem(k) { if (storageBroken) throw new Error('denied'); return Object.prototype.hasOwnProperty.call(saved, k) ? saved[k] : null; },
  setItem(k, v) { if (storageBroken) throw new Error('denied'); saved[k] = String(v); },
} });
const visible = () => nodes['rv-threads'].children.map((c) => c.id);
const lastAnchors = () => anchorMsgs[anchorMsgs.length - 1];
const pickStatus = (value) => { nodes['rv-status-filter'].value = value; nodes['rv-status-filter'].fire('change'); };
const pickOrder = (value) => { nodes['rv-sort'].value = value; nodes['rv-sort'].fire('change'); };
"""
)


def _run(threads: list, body: str, setup: str = "") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _HARNESS
        + _PRELUDE
        + setup
        + f"\nstored = {json.dumps(threads)};\n"
        + REVIEW_JS.read_text()
        + "\n(async () => {\nawait settle();\n"
        + body
        + "\n})();\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_new_reader_sees_every_status():
    result = _run(_MIXED, "console.log(JSON.stringify({ visible: visible(), select: nodes['rv-status-filter'].value, marked: nodes['rv-filter-btn'].classList.contains('is-on') }));")
    assert result == {
        "visible": ["rv-thread-t4", "rv-thread-t3", "rv-thread-t2", "rv-thread-t1"],
        "select": "all",
        "marked": False,
    }


@pytest.mark.parametrize("kind", ["passage", "document"])
def test_a_comment_posted_while_its_status_is_filtered_out_is_shown(kind):
    post = (
        "selectPassage('t0'); nodes['rv-comment'].value = 'raise it'; nodes['rv-post'].fire('click');"
        if kind == "passage"
        else "nodes['rv-doc-comment'].value = 'raise it'; nodes['rv-doc-post'].fire('click');"
    )
    result = _run(
        [_thread("t0", "addressed", addressed_in_version=3)],
        "await settle();\n"
        + post
        + """
        await settle();
        console.log(JSON.stringify({ visible: visible(), status: nodes['rv-status-filter'].value, kept: saved[KEY] }));
        """,
        setup=f"saved['{_KEY}'] = 'addressed';",
    )
    assert "rv-thread-t1" in result["visible"]
    assert result["status"] == "all"
    assert result["kept"] == "addressed"


@pytest.mark.parametrize("created", ["{\"id\": \"t1\"}", "{}"])
def test_the_posted_thread_is_shown_even_when_someone_else_posts_before_the_refresh(created):
    result = _run(
        [_thread("t0", "addressed", addressed_in_version=3)],
        f"replies = [{{ status: 201, text: '{created}' }}];\n"
        + """
        const base = global.fetch;
        global.fetch = (url, init) => {
          const r = base(url, init);
          if (init && init.method === 'POST') stored.push(Object.assign({}, stored[0], { id: 'tX', body: 'other' }));
          return r;
        };
        await settle();
        nodes['rv-doc-comment'].value = 'raise it';
        nodes['rv-doc-post'].fire('click');
        await settle();
        console.log(JSON.stringify({ visible: visible(), status: nodes['rv-status-filter'].value }));
        """,
        setup=f"saved['{_KEY}'] = 'addressed';",
    )
    assert "rv-thread-t1" in result["visible"]
    assert result["status"] == "all"
