from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.test_artifacts_review_restart_retry import _HARNESS, REVIEW_JS

_PRELUDE = """
let pollLive = null;
window.setInterval = (f) => { pollLive = f; return 0; };
let liveThreads = 1;
const baseFetch = global.fetch;
global.fetch = (url, init) => {
  if (url.endsWith('/live')) {
    return Promise.resolve({ ok: true, status: 200,
      text: () => Promise.resolve(JSON.stringify({ head_version: 3, comment_threads: liveThreads })) });
  }
  return baseFetch(url, init);
};
const card = (id) => ({ id, body: 'Quote me', kind: 'passage', selector: { exact: 'x' }, status: 'open',
                        version_number: 3, replies: [] });
stored = [card('t1'), card('t2')];
let selectedIn = null;
window.getSelection = () => selectedIn
  ? { isCollapsed: false, rangeCount: 1, toString: () => 'Quote',
      getRangeAt: () => ({ intersectsNode: (n) => n === selectedIn || n === nodes['rv-threads'] }) }
  : { isCollapsed: true, rangeCount: 0, toString: () => '' };
"""


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = _HARNESS + _PRELUDE + REVIEW_JS.read_text() + "\n(async () => {\nawait settle();\n" + body + "\n})();\n"
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_finishing_a_text_selection_inside_a_comment_keeps_the_card_and_the_selection():
    result = _run(
        """
        const before = nodes['rv-thread-t1'];
        selectedIn = before;
        before.fire('click');
        console.log(JSON.stringify({ rebuilt: nodes['rv-thread-t1'] !== before,
                                     active: nodes['rv-thread-t1'].classList.contains('is-active') }));
        """
    )
    assert result == {"rebuilt": False, "active": False}


def test_a_plain_click_on_a_comment_still_makes_it_active():
    result = _run(
        """
        const before = nodes['rv-thread-t1'];
        before.fire('click');
        console.log(JSON.stringify({ rebuilt: nodes['rv-thread-t1'] !== before,
                                     active: nodes['rv-thread-t1'].classList.contains('is-active') }));
        """
    )
    assert result == {"rebuilt": True, "active": True}


def test_a_selection_in_another_comment_does_not_block_the_clicked_one():
    result = _run(
        """
        selectedIn = nodes['rv-thread-t1'];
        nodes['rv-thread-t2'].fire('click');
        console.log(JSON.stringify({ active: nodes['rv-thread-t2'].classList.contains('is-active') }));
        """
    )
    assert result == {"active": True}


def test_a_live_update_waits_until_the_selection_in_the_comments_is_gone():
    result = _run(
        """
        pollLive(); await settle();
        const before = nodes['rv-thread-t1'];
        liveThreads = 2;
        selectedIn = before;
        pollLive(); await settle();
        const keptWhileSelected = nodes['rv-thread-t1'] === before;
        selectedIn = null;
        pollLive(); await settle();
        console.log(JSON.stringify({ keptWhileSelected, refreshedAfter: nodes['rv-thread-t1'] !== before }));
        """
    )
    assert result == {"keptWhileSelected": True, "refreshedAfter": True}


def test_threads_are_listed_newest_first_so_a_new_comment_lands_under_the_composer():
    result = _run(
        """
        stored = [card('old'), card('older')].reverse();
        nodes['rv-doc-comment'].value = 'Overall note';
        nodes['rv-doc-post'].fire('click');
        await settle();
        console.log(JSON.stringify(nodes['rv-threads'].children.map((c) => c.id)));
        """
    )
    assert result == ["rv-thread-t1", "rv-thread-old", "rv-thread-older"]
