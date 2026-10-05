"""#3237 W2B-09 / RC1-UI-01: the onboarding tour card is a real dialog.

The shipped functions of ``app/web/static/js/tour.js`` are lifted verbatim and
run under node against a minimal fake DOM: the card is named by its title, is
modal except on the step that invites typing in the page behind it, takes focus,
keeps Tab and Shift+Tab inside, and hands focus back when it closes. The progress
dots carry a role so their ``aria-label`` is allowed.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TOUR_JS = Path(__file__).resolve().parents[1] / "app/web/static/js/tour.js"

FAKE_DOM = r"""
class FakeEl {
  constructor(tag) {
    this.tagName = tag; this.attrs = {}; this.children = []; this.parent = null;
    this.className = ''; this.id = ''; this.textContent = ''; this.innerHTML = '';
    this.disabled = false; this.isConnected = true; this.listeners = {};
    this.classList = { add: () => {}, remove: () => {} };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(c) { c.parent = this; this.children.push(c); return c; }
  addEventListener(t, fn) { this.listeners[t] = fn; }
  descendants() { return this.children.flatMap((c) => [c, ...c.descendants()]); }
  contains(el) { return el === this || this.descendants().includes(el); }
  matches(sel) { return sel.split(',').map((s) => s.trim()).some((s) => this._matchOne(s)); }
  _matchOne(s) {
    if (s === 'a[href]') return this.tagName === 'a' && 'href' in this.attrs;
    if (s === '[tabindex]') return 'tabindex' in this.attrs;
    return this.tagName === s;
  }
  querySelectorAll(sel) { return this.descendants().filter((d) => d.matches(sel)); }
  focus() { document.activeElement = this; }
  remove() { this.isConnected = false; }
}
const body = new FakeEl('body');
const document = {
  body, activeElement: body,
  createElement: (t) => new FakeEl(t),
};
function btn(label, extra) {
  const b = new FakeEl('button'); b.textContent = label; Object.assign(b, extra || {}); return b;
}
function keyEvent(key, shiftKey) {
  return { key, shiftKey: !!shiftKey, prevented: false, preventDefault() { this.prevented = true; } };
}
"""


def _fn_source(name: str) -> str:
    js = TOUR_JS.read_text(encoding="utf-8")
    start = js.index(f"\nfunction {name}(") + 1
    end = js.index("\n}\n", start) + 3
    return js[start:end]


def _const_source(name: str) -> str:
    js = TOUR_JS.read_text(encoding="utf-8")
    m = re.search(rf"^const {name} = .*?;$", js, re.MULTILINE)
    assert m, f"{name} is no longer a module-level const"
    return m.group(0)


def _run(script: str) -> dict:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


TRAP_SOURCE = "\n".join(
    [
        _const_source("FOCUSABLE_SELECTOR"),
        _fn_source("_tabbableWithin"),
        _fn_source("_trapTargets"),
        _fn_source("_trapTab"),
        _fn_source("_onKeyDown"),
    ]
)


def _trap(scenario: str) -> dict:
    return _run(
        FAKE_DOM
        + "let endedWith = 'never';\nfunction _endTour(v) { endedWith = v; }\n"
        + """
function makeActive(interactive) {
  const pop = new FakeEl('div'); pop.setAttribute('tabindex', '-1');
  const end = pop.appendChild(btn('end')), back = pop.appendChild(btn('back', { disabled: true })), next = pop.appendChild(btn('next'));
  const anchor = new FakeEl('div');
  const field = anchor.appendChild(new FakeEl('textarea'));
  const hidden = anchor.appendChild(new FakeEl('button')); hidden.setAttribute('tabindex', '-1');
  const link = new FakeEl('a'); link.setAttribute('href', '/x');
  const outside = body.appendChild(new FakeEl('button'));
  return { pop, end, back, next, anchor, field, hidden, outside,
    active: { popover: pop, spotlight: anchor, extraSpotlights: [], index: 0, steps: [{ interactive }] } };
}
"""
        + TRAP_SOURCE
        + "\n"
        + scenario
    )


def test_tab_wraps_from_the_last_control_to_the_first_and_back():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
s.next.focus();
const forward = keyEvent('Tab'); _onKeyDown(forward);
const afterForward = document.activeElement === s.end;
const backward = keyEvent('Tab', true); _onKeyDown(backward);
const afterBackward = document.activeElement === s.next;
console.log(JSON.stringify({ afterForward, afterBackward, prevented: forward.prevented && backward.prevented }));
"""
    )
    assert r == {"afterForward": True, "afterBackward": True, "prevented": True}


def test_tab_never_reaches_a_disabled_control_or_the_page_behind_the_scrim():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
s.end.focus();
const visited = [];
for (let i = 0; i < 6; i++) { _onKeyDown(keyEvent('Tab')); visited.push(document.activeElement); }
console.log(JSON.stringify({
  onlyCard: visited.every((el) => el === s.end || el === s.next),
  sawDisabled: visited.includes(s.back),
  sawAnchorField: visited.includes(s.field),
}));
"""
    )
    assert r == {"onlyCard": True, "sawDisabled": False, "sawAnchorField": False}


def test_focus_on_the_card_itself_enters_at_the_first_or_last_control():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
s.pop.focus();
_onKeyDown(keyEvent('Tab'));
const forward = document.activeElement === s.end;
s.pop.focus();
_onKeyDown(keyEvent('Tab', true));
const backward = document.activeElement === s.next;
console.log(JSON.stringify({ forward, backward }));
"""
    )
    assert r == {"forward": True, "backward": True}


def test_focus_that_escaped_the_card_is_pulled_back_in():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
s.outside.focus();
_onKeyDown(keyEvent('Tab'));
console.log(JSON.stringify({ back: s.pop.contains(document.activeElement) }));
"""
    )
    assert r == {"back": True}


def test_an_interactive_step_keeps_its_spotlighted_field_in_the_cycle():
    r = _trap(
        """
const s = makeActive(true); let _active = s.active;
s.next.focus();
_onKeyDown(keyEvent('Tab'));
const reachesField = document.activeElement === s.field;
_onKeyDown(keyEvent('Tab'));
const wrapsToCard = document.activeElement === s.end;
s.field.focus();
_onKeyDown(keyEvent('Tab'));
const skipsNegativeTabindex = document.activeElement !== s.hidden;
console.log(JSON.stringify({ reachesField, wrapsToCard, skipsNegativeTabindex }));
"""
    )
    assert r == {"reachesField": True, "wrapsToCard": True, "skipsNegativeTabindex": True}


def test_escape_ends_the_tour_and_other_keys_are_ignored():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
const other = keyEvent('a'); _onKeyDown(other);
const untouched = endedWith === 'never' && !other.prevented;
_onKeyDown(keyEvent('Escape'));
console.log(JSON.stringify({ untouched, endedWith }));
"""
    )
    assert r == {"untouched": True, "endedWith": True}


def test_with_nothing_focusable_tab_parks_focus_on_the_card():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
s.end.disabled = true; s.next.disabled = true;
s.outside.focus();
const e = keyEvent('Tab'); _onKeyDown(e);
console.log(JSON.stringify({ parked: document.activeElement === s.pop, prevented: e.prevented }));
"""
    )
    assert r == {"parked": True, "prevented": True}


END_TOUR_COLLABORATORS = """
function markSeen() {}
function clearPending() {}
function _clearExtraSpotlights() {}
function _clearSpotlightBacking() {}
function _removeListeners() {}
"""


def _end(scenario: str) -> dict:
    return _run(
        FAKE_DOM
        + END_TOUR_COLLABORATORS
        + "let _active = null;\n"
        + _fn_source("_endTour")
        + "\n"
        + """
function startedFrom(opener) {
  const pop = new FakeEl('div'); const inner = pop.appendChild(btn('next'));
  body.appendChild(opener); body.appendChild(pop);
  opener.focus();
  const returnFocus = document.activeElement;
  inner.focus();
  _active = { id: 'welcome', popover: pop, overlay: new FakeEl('div'), spotlight: null,
    liftedAncestor: null, navStuckTimer: null, returnFocus };
  return { pop, inner };
}
"""
        + scenario
    )


def test_closing_the_card_returns_focus_to_what_opened_it():
    r = _end(
        """
const opener = new FakeEl('button');
startedFrom(opener);
_endTour(true);
console.log(JSON.stringify({ restored: document.activeElement === opener, active: _active === null }));
"""
    )
    assert r == {"restored": True, "active": True}


def test_closing_does_not_steal_focus_the_reader_already_moved_elsewhere():
    r = _end(
        """
const opener = new FakeEl('button');
startedFrom(opener);
const composer = body.appendChild(new FakeEl('textarea'));
composer.focus();
_endTour(false);
console.log(JSON.stringify({ stayed: document.activeElement === composer }));
"""
    )
    assert r == {"stayed": True}


def test_a_removed_opener_is_not_focused():
    r = _end(
        """
const opener = new FakeEl('button');
startedFrom(opener);
opener.isConnected = false;
_endTour(true);
console.log(JSON.stringify({ notOpener: document.activeElement !== opener }));
"""
    )
    assert r == {"notOpener": True}


BUILD_COLLABORATORS = """
const POPOVER_TITLE_ID = 'tour-popover-title';
function brandShort() { return 'Agnes'; }
function _escapeHtml(s) { return s; }
function _gotoStep() {}
function _advanceStep() {}
function _endTour() {}
let _active = { skipped: new Set(), id: 'welcome' };
"""


def _build(step_json: str, index: int = 0, total: int = 3) -> dict:
    return _run(
        FAKE_DOM
        + BUILD_COLLABORATORS
        + _fn_source("_buildPopover")
        + f"""
const step = {step_json};
const pop = _buildPopover(step, {index}, {total});
const all = pop.descendants();
const title = all.find((e) => e.className === 'tour-popover-title');
const dots = all.find((e) => e.className === 'tour-dots');
console.log(JSON.stringify({{
  role: pop.getAttribute('role'),
  modal: pop.getAttribute('aria-modal'),
  labelledby: pop.getAttribute('aria-labelledby'),
  label: pop.getAttribute('aria-label'),
  tabindex: pop.getAttribute('tabindex'),
  titleId: title.id,
  titleText: title.textContent,
  dotsRole: dots ? dots.getAttribute('role') : null,
  dotsLabel: dots ? dots.getAttribute('aria-label') : null,
}}));
"""
    )


def test_the_card_is_a_named_modal_dialog():
    r = _build('{ "title": "Library", "desc": "d" }')
    assert r["role"] == "dialog"
    assert r["modal"] == "true"
    assert r["label"] is None
    assert r["labelledby"] == r["titleId"] == "tour-popover-title"
    assert r["titleText"] == "Library"
    assert r["tabindex"] == "-1"


def test_the_step_that_invites_typing_is_not_modal():
    r = _build('{ "title": "Just ask", "desc": "d", "interactive": true }')
    assert r["modal"] == "false"
    assert r["labelledby"] == "tour-popover-title"


def test_progress_dots_carry_a_role_so_their_label_is_allowed():
    r = _build('{ "title": "Library", "desc": "d" }')
    assert r["dotsRole"] == "img"
    assert r["dotsLabel"] == "Step 1 of 3"


def test_only_the_ask_step_is_interactive():
    js = TOUR_JS.read_text(encoding="utf-8")
    assert len(re.findall(r"^\s*interactive: true,$", js, re.MULTILINE)) == 1
    assert re.search(r"key: 'ask',\s*interactive: true,", js)
