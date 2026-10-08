from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TOUR_JS = Path(__file__).resolve().parents[1] / "app/web/static/js/tour.js"


def _fn_source(name: str) -> str:
    js = TOUR_JS.read_text(encoding="utf-8")
    start = js.index(f"\nfunction {name}(") + 1
    end = js.index("\n}\n", start) + 3
    return js[start:end]


ENGINE = "\n".join(_fn_source(n) for n in ("_showStep", "_gotoStep", "_advanceStep", "_goBack"))

HARNESS = r"""
const window = { location: { pathname: '/chat', href: '/chat' } };
let _active = null;
let rendered = [];
let stashed = null;
let ended = null;
let anchored = new Set();
const NAV_STUCK_MS = 1;
function setTimeout() { return 0; }
function pathMatches(page, path) { return page === path; }
function stashPending(id, index, skipped, direction) {
  stashed = { id, index, skipped: Array.from(skipped || []), direction: direction === -1 ? -1 : 1 };
}
function _endTour(v) { ended = v; _active = null; }
function _clearExtraSpotlights() {}
function _clearSpotlightBacking() {}
function _markPopoverPending() {}
function _unmarkPopoverPending() {}
function _renderStep(index) { rendered.push(index); }
function _resolveAnchorEventually(step, cb) { cb(anchored.has(step.key) ? {} : null); }
const STEPS = [
  { key: 'ask', page: '/chat', selector: '#a' },
  { key: 'knowledge', page: '/chat', selector: '#b' },
  { key: 'in-stack', page: '/library', selector: '#c' },
  { key: 'add', page: '/library', selector: '#d' },
  { key: 'share', page: '/library', selector: '#e' },
  { key: 'done', page: '/library', centered: true },
];
function start(index, path, keys, skipped, direction) {
  window.location.pathname = path;
  window.location.href = path;
  anchored = new Set(keys);
  rendered = []; stashed = null; ended = null;
  _active = { id: 'welcome', steps: STEPS, index: null, popover: null, spotlight: null,
    skipped: new Set(skipped || []), direction: direction === -1 ? -1 : 1,
    extraSpotlights: [], navigating: false, navStuckTimer: null, backed: [] };
  _showStep(index);
}
function state() {
  return { rendered, stashed, ended, href: window.location.href,
    index: _active && _active.index, skipped: _active ? Array.from(_active.skipped).sort() : null };
}
"""


def _run(scenario: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    script = HARNESS + ENGINE + "\n" + scenario + "\nconsole.log(JSON.stringify(state()));"
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


LIBRARY_WITHOUT_SHARING = "['ask', 'knowledge', 'in-stack', 'add']"


def test_back_from_the_final_card_passes_a_step_with_no_anchor():
    result = _run(
        f"start(4, '/library', {LIBRARY_WITHOUT_SHARING});\n"
        "rendered = [];\n"
        "_goBack();"
    )
    assert result["rendered"] == [3]
    assert result["index"] == 3


def test_back_into_a_step_not_yet_known_missing_keeps_going_back():
    result = _run(
        f"start(5, '/library', {LIBRARY_WITHOUT_SHARING});\n"
        "rendered = [];\n"
        "_goBack();"
    )
    assert result["rendered"] == [3]
    assert result["skipped"] == [4]


def test_next_still_skips_a_missing_step_forward():
    result = _run(f"start(3, '/library', {LIBRARY_WITHOUT_SHARING});\nrendered = [];\n_advanceStep();")
    assert result["rendered"] == [5]


def test_back_across_pages_carries_the_direction_into_the_resume_record():
    result = _run(
        "start(2, '/library', ['ask', 'in-stack']);\n"
        "_goBack();"
    )
    assert result["href"] == "/chat"
    assert result["stashed"] == {"id": "welcome", "index": 1, "skipped": [], "direction": -1}


def test_a_backward_resume_onto_a_missing_step_goes_back_not_forward():
    result = _run("start(1, '/chat', ['ask'], [], -1);")
    assert result["rendered"] == [0]
    assert result["skipped"] == [1]


def test_a_backward_miss_on_the_first_step_turns_forward():
    result = _run("start(0, '/chat', ['knowledge'], [], -1);")
    assert result["rendered"] == [1]
    assert result["skipped"] == [0]
