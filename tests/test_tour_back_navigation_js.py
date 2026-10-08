from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TOUR_JS = Path(__file__).resolve().parents[1] / "app/web/static/js/tour.js"


def _fn_source(name: str) -> str:
    js = TOUR_JS.read_text(encoding="utf-8")
    start = js.index(f"function {name}(")
    end = js.index("\n}\n", start) + 3
    return js[start:end]


def _const_source(name: str) -> str:
    js = TOUR_JS.read_text(encoding="utf-8")
    start = js.index(f"const {name} = ")
    return js[start : js.index("\n", start) + 1]


ENGINE = "\n".join(
    [_const_source(n) for n in ("PENDING_KEY", "RESUME_FRESH_MS")]
    + [
        _fn_source(n)
        for n in (
            "stashPending",
            "clearPending",
            "getPending",
            "resumePendingTour",
            "_showStep",
            "_gotoStep",
            "_advanceStep",
            "_goBack",
        )
    ]
)

HARNESS = r"""
const window = { location: { pathname: '/chat', href: '/chat' } };
let _active = null;
let rendered = [];
let ended = null;
let anchored = new Set();
const NAV_STUCK_MS = 1;
function setTimeout() { return 0; }
function pathMatches(page, path) { return page === path; }
const store = new Map();
const sessionStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k),
};
function _onboardingEnabled() { return true; }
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
const TOURS = { welcome: STEPS };
function _startTour(id, steps, index, skipped, direction) {
  _active = { id, steps, index: null, popover: null, spotlight: null,
    skipped: new Set(skipped || []), direction: direction === -1 ? -1 : 1,
    extraSpotlights: [], navigating: false, navStuckTimer: null, backed: [] };
  _showStep(index);
}
function start(index, path, keys, skipped, direction) {
  window.location.pathname = path;
  window.location.href = path;
  anchored = new Set(keys);
  rendered = []; ended = null;
  _startTour('welcome', STEPS, index, skipped, direction);
}
function loadPage(path) {
  _active = null;
  window.location.pathname = path;
  rendered = [];
  return resumePendingTour();
}
function state() {
  const stashed = sessionStorage.getItem(PENDING_KEY);
  return { rendered, ended, href: window.location.href,
    stashed: stashed && JSON.parse(stashed),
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


def test_back_across_pages_writes_the_direction_into_the_stored_resume_record():
    result = _run("start(2, '/library', ['ask', 'in-stack']);\n_goBack();")
    assert result["href"] == "/chat"
    assert result["stashed"]["index"] == 1
    assert result["stashed"]["direction"] == -1


def test_the_page_reached_by_going_back_resumes_backward_past_a_missing_step():
    result = _run(
        "start(2, '/library', ['ask', 'in-stack']);\n"
        "_goBack();\n"
        "if (!loadPage('/chat')) throw new Error('no resume');"
    )
    assert result["rendered"] == [0]
    assert result["skipped"] == [1]


def test_a_forward_hop_resumes_forward_past_a_missing_step():
    result = _run(
        "start(1, '/chat', ['knowledge', 'add']);\n"
        "_advanceStep();\n"
        "if (!loadPage('/library')) throw new Error('no resume');"
    )
    assert "direction" not in result["stashed"]
    assert result["rendered"] == [3]


def test_a_backward_miss_on_the_first_step_turns_forward():
    result = _run("start(0, '/chat', ['knowledge'], [], -1);")
    assert result["rendered"] == [1]
    assert result["skipped"] == [0]
