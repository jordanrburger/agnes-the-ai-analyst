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
    this.hidden = false; this.rendered = true; this.unfocusable = false; this.visibility = 'visible'; this.open = false;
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
    const attr = s.match(/^\[([a-z-]+)="([^"]*)"\]$/);
    if (attr) return this.attrs[attr[1]] === attr[2];
    return this.tagName === s;
  }
  querySelectorAll(sel) { return this.descendants().filter((d) => d.matches(sel)); }
  get parentElement() { return this.parent; }
  getClientRects() { return this.rendered ? [{}] : []; }
  focus() { if (!this.unfocusable) document.activeElement = this; }
  remove() { this.isConnected = false; }
}
const body = new FakeEl('body');
const window = { getComputedStyle: (el) => ({ visibility: el.visibility }) };
const rootClasses = new Set();
const document = {
  body, activeElement: body,
  createElement: (t) => new FakeEl(t),
  querySelectorAll: (sel) => body.querySelectorAll(sel),
  documentElement: { classList: {
    toggle: (c, on) => (on ? rootClasses.add(c) : rootClasses.delete(c)),
    remove: (c) => rootClasses.delete(c),
  } },
};
function btn(label, extra) {
  const b = new FakeEl('button'); b.textContent = label; Object.assign(b, extra || {}); return b;
}
function keyEvent(key, shiftKey) {
  return { key, shiftKey: !!shiftKey, prevented: false, defaultPrevented: false, target: null, preventDefault() { this.prevented = true; } };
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


def _run(script: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed")
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, timeout=30, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


TRAP_SOURCE = "\n".join(
    [
        _const_source("FOCUSABLE_SELECTOR"),
        _fn_source("_isShown"),
        _fn_source("_tabbableWithin"),
        _fn_source("_spotlightAnchors"),
        _fn_source("_trapTargets"),
        _const_source("NESTED_OVERLAY_SELECTOR"),
        _fn_source("_nestedOverlays"),
        _fn_source("_modalOverlayHolding"),
        _fn_source("_syncYield"),
        _fn_source("_trapTab"),
        _fn_source("_escapeBelongsToPage"),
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
  const hiddenBtn = anchor.appendChild(btn('send', { hidden: true }));
  const menu = anchor.appendChild(new FakeEl('ul')); menu.hidden = true; menu.setAttribute('role', 'menu');
  const menuItem = menu.appendChild(new FakeEl('li')); menuItem.setAttribute('tabindex', '0');
  const plus = anchor.appendChild(btn('plus'));
  const outside = body.appendChild(new FakeEl('button'));
  return { pop, end, back, next, anchor, field, hidden, hiddenBtn, menu, menuItem, plus, outside,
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


def test_an_interactive_step_keeps_its_spotlighted_controls_in_the_cycle():
    r = _trap(
        """
const s = makeActive(true); let _active = s.active;
s.next.focus();
const visited = [];
for (let i = 0; i < 4; i++) { _onKeyDown(keyEvent('Tab')); visited.push(document.activeElement); }
console.log(JSON.stringify({
  order: visited.map((el) => [s.field, s.plus, s.end, s.next].indexOf(el)),
  skippedHiddenButton: !visited.includes(s.hiddenBtn),
  skippedMenuItem: !visited.includes(s.menuItem),
  skippedNegativeTabindex: !visited.includes(s.hidden),
}));
"""
    )
    assert r == {
        "order": [0, 1, 2, 3],
        "skippedHiddenButton": True,
        "skippedMenuItem": True,
        "skippedNegativeTabindex": True,
    }


def test_controls_that_are_not_rendered_never_hold_focus():
    r = _trap(
        """
const s = makeActive(true); let _active = s.active;
const wrapper = new FakeEl('div'); s.anchor.appendChild(wrapper);
const ariaHidden = wrapper.appendChild(new FakeEl('div')); ariaHidden.setAttribute('aria-hidden', 'true');
const underAriaHidden = ariaHidden.appendChild(btn('under aria-hidden'));
const collapsed = s.anchor.appendChild(btn('collapsed', { rendered: false }));
const invisible = s.anchor.appendChild(btn('invisible', { visibility: 'hidden' }));
const targets = _trapTargets();
const bad = [underAriaHidden, collapsed, invisible, s.hiddenBtn, s.menuItem];
console.log(JSON.stringify({ leaked: bad.filter((el) => targets.includes(el)).length, kept: targets.includes(s.plus) }));
"""
    )
    assert r == {"leaked": 0, "kept": True}


def test_a_control_that_refuses_focus_does_not_stall_the_cycle():
    r = _trap(
        """
const s = makeActive(true); let _active = s.active;
s.field.unfocusable = true;
s.next.focus();
_onKeyDown(keyEvent('Tab'));
const skipped = document.activeElement === s.plus;
s.plus.unfocusable = true; s.end.unfocusable = true; s.next.unfocusable = true;
s.outside.focus();
_onKeyDown(keyEvent('Tab'));
console.log(JSON.stringify({ skipped, parked: document.activeElement === s.pop }));
"""
    )
    assert r == {"skipped": True, "parked": True}


def test_escape_ends_the_tour_and_other_keys_are_ignored():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
const other = keyEvent('a'); _onKeyDown(other);
const untouched = endedWith === 'never' && !other.prevented;
const esc = keyEvent('Escape'); esc.target = s.outside; _onKeyDown(esc);
console.log(JSON.stringify({ untouched, endedWith }));
"""
    )
    assert r == {"untouched": True, "endedWith": True}


def test_escape_closes_from_the_card_and_from_a_page_with_nothing_open():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
const fromCard = keyEvent('Escape'); fromCard.target = s.next; _onKeyDown(fromCard);
const closedFromCard = endedWith === true;
endedWith = 'never';
const fromPage = keyEvent('Escape'); fromPage.target = s.outside; _onKeyDown(fromPage);
const closedFromPage = endedWith === true;
endedWith = 'never';
const fromDocument = keyEvent('Escape'); fromDocument.target = document; _onKeyDown(fromDocument);
console.log(JSON.stringify({ closedFromCard, closedFromPage, closedFromDocument: endedWith === true }));
"""
    )
    assert r == {"closedFromCard": True, "closedFromPage": True, "closedFromDocument": True}


def test_escape_that_closes_a_menu_in_the_spotlighted_composer_leaves_the_tour_open():
    r = _trap(
        """
const s = makeActive(true); let _active = s.active;
const fromItem = keyEvent('Escape'); fromItem.target = s.menuItem; _onKeyDown(fromItem);
const fromField = keyEvent('Escape'); fromField.target = s.field; _onKeyDown(fromField);
console.log(JSON.stringify({ stillOpen: endedWith === 'never' }));
"""
    )
    assert r == {"stillOpen": True}


def test_a_non_interactive_spotlight_does_not_swallow_escape():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
const e = keyEvent('Escape'); e.target = s.field; _onKeyDown(e);
console.log(JSON.stringify({ closed: endedWith === true }));
"""
    )
    assert r == {"closed": True}


def test_escape_inside_an_open_popup_elsewhere_on_the_page_leaves_the_tour_open():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
const menu = body.appendChild(new FakeEl('div')); menu.setAttribute('role', 'menu');
const item = menu.appendChild(btn('item'));
const details = body.appendChild(new FakeEl('details')); details.open = true;
const summary = details.appendChild(new FakeEl('summary'));
const controller = body.appendChild(btn('controller')); controller.setAttribute('aria-expanded', 'true');
const results = [item, summary, controller].map((el) => {
  endedWith = 'never';
  const e = keyEvent('Escape'); e.target = el; _onKeyDown(e);
  return endedWith === 'never';
});
const closedDetails = body.appendChild(new FakeEl('details')); const inner = closedDetails.appendChild(btn('x'));
endedWith = 'never';
const e = keyEvent('Escape'); e.target = inner; _onKeyDown(e);
console.log(JSON.stringify({ results, closedDetailsStillCloses: endedWith === true }));
"""
    )
    assert r == {"results": [True, True, True], "closedDetailsStillCloses": True}


def test_escape_another_handler_already_consumed_does_not_close_the_tour():
    r = _trap(
        """
const s = makeActive(false); let _active = s.active;
const e = keyEvent('Escape'); e.target = s.outside; e.defaultPrevented = true; _onKeyDown(e);
console.log(JSON.stringify({ stillOpen: endedWith === 'never' }));
"""
    )
    assert r == {"stillOpen": True}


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


OPEN_OVERLAYS = """
function openMenuBesideAnchor(s) {
  const menu = body.appendChild(new FakeEl('div')); menu.setAttribute('role', 'menu');
  const upload = menu.appendChild(new FakeEl('button'));
  const create = menu.appendChild(new FakeEl('button'));
  return { menu, upload, create };
}
function openShareDialog() {
  const dialog = body.appendChild(new FakeEl('div'));
  const card = dialog.appendChild(new FakeEl('div'));
  card.setAttribute('role', 'dialog'); card.setAttribute('aria-modal', 'true');
  const first = card.appendChild(new FakeEl('input'));
  const second = card.appendChild(new FakeEl('input'));
  const save = card.appendChild(btn('save'));
  return { dialog, card, first, second, save };
}
"""


def test_a_menu_opened_from_an_interactive_spotlight_joins_the_tab_cycle():
    r = _trap(
        OPEN_OVERLAYS
        + """
const s = makeActive(true); let _active = s.active;
body.appendChild(s.pop); s.pop.setAttribute('role', 'dialog');
const m = openMenuBesideAnchor(s);
s.plus.focus();
_onKeyDown(keyEvent('Tab'));
const first = document.activeElement === m.upload;
_onKeyDown(keyEvent('Tab'));
const second = document.activeElement === m.create;
console.log(JSON.stringify({ first, second }));
"""
    )
    assert r == {"first": True, "second": True}


def test_tab_inside_a_dialog_opened_from_an_interactive_spotlight_cycles_within_the_dialog():
    r = _trap(
        OPEN_OVERLAYS
        + """
const s = makeActive(true); let _active = s.active;
const d = openShareDialog();
d.first.focus();
const forward = keyEvent('Tab'); _onKeyDown(forward);
const toSecond = document.activeElement === d.second;
d.save.focus();
_onKeyDown(keyEvent('Tab'));
const wrapped = document.activeElement === d.first;
_onKeyDown(keyEvent('Tab', true));
const reversed = document.activeElement === d.save;
console.log(JSON.stringify({ prevented: forward.prevented, toSecond, wrapped, reversed }));
"""
    )
    assert r == {"prevented": True, "toSecond": True, "wrapped": True, "reversed": True}



def test_tab_a_page_dialog_already_wrapped_is_not_moved_a_second_time():
    r = _trap(
        OPEN_OVERLAYS
        + """
const s = makeActive(true); let _active = s.active;
const d = openShareDialog();
d.save.focus();
const e = keyEvent('Tab');
d.first.focus(); e.defaultPrevented = true;
_onKeyDown(e);
console.log(JSON.stringify({ stayedOnFirst: document.activeElement === d.first, preventedAgain: e.prevented }));
"""
    )
    assert r == {"stayedOnFirst": True, "preventedAgain": False}

def test_a_menu_inside_the_spotlight_is_visited_once_and_does_not_make_the_tour_step_aside():
    r = _trap(
        """
const s = makeActive(true); let _active = s.active;
body.appendChild(s.anchor);
s.menu.hidden = false;
s.plus.focus();
_onKeyDown(keyEvent('Tab'));
const toCard = document.activeElement === s.end;
const visited = [];
for (let i = 0; i < 5; i++) { _onKeyDown(keyEvent('Tab')); visited.push(document.activeElement); }
_syncYield();
console.log(JSON.stringify({
  toCard,
  menuItemVisits: visited.filter((el) => el === s.menuItem).length,
  yielding: rootClasses.has('tour-yielding'),
}));
"""
    )
    assert r == {"toCard": True, "menuItemVisits": 1, "yielding": False}


def test_a_dialog_does_not_open_the_trap_on_an_informational_step():
    r = _trap(
        OPEN_OVERLAYS
        + """
const s = makeActive(false); let _active = s.active;
const d = openShareDialog();
d.first.focus();
const e = keyEvent('Tab'); _onKeyDown(e);
console.log(JSON.stringify({ prevented: e.prevented, inCard: s.pop.contains(document.activeElement) }));
"""
    )
    assert r == {"prevented": True, "inCard": True}


def test_escape_inside_a_page_dialog_leaves_the_tour_open():
    r = _trap(
        OPEN_OVERLAYS
        + """
const s = makeActive(true); let _active = s.active;
const d = openShareDialog();
const e = keyEvent('Escape'); e.target = d.second; _onKeyDown(e);
console.log(JSON.stringify({ stillOpen: endedWith === 'never' }));
"""
    )
    assert r == {"stillOpen": True}


def test_the_tour_steps_aside_only_while_an_overlay_is_open_on_an_interactive_step():
    r = _trap(
        OPEN_OVERLAYS
        + """
const s = makeActive(true); let _active = s.active;
body.appendChild(s.pop); s.pop.setAttribute('role', 'dialog');
_syncYield();
const idle = rootClasses.has('tour-yielding');
const d = openShareDialog();
_syncYield();
const open = rootClasses.has('tour-yielding');
d.dialog.hidden = true;
_syncYield();
const closed = rootClasses.has('tour-yielding');
d.dialog.hidden = false; _active.steps[0].interactive = false;
_syncYield();
const informational = rootClasses.has('tour-yielding');
console.log(JSON.stringify({ idle, open, closed, informational }));
"""
    )
    assert r == {"idle": False, "open": True, "closed": False, "informational": False}



def test_a_dialog_closed_without_any_user_event_brings_the_tour_back():
    js = TOUR_JS.read_text(encoding="utf-8")
    observer_source = "\n".join(
        [
            re.search(r"^let _yieldTimer = null;$", js, re.MULTILINE).group(0),
            re.search(r"^let _overlayObserver = null;$", js, re.MULTILINE).group(0),
            _fn_source("_syncYieldSoon"),
            _fn_source("_observeOverlays"),
            _fn_source("_stopObservingOverlays"),
        ]
    )
    r = _trap(
        OPEN_OVERLAYS
        + """
let notify = null; let watched = null; let disconnected = false;
class MutationObserver {
  constructor(cb) { notify = cb; }
  observe(target, opts) { watched = { target, opts }; }
  disconnect() { disconnected = true; }
}
"""
        + observer_source
        + """
const s = makeActive(true); let _active = s.active;
const d = openShareDialog();
_observeOverlays();
notify();
setTimeout(() => {
  const open = rootClasses.has('tour-yielding');
  d.dialog.hidden = true;
  notify(); notify();
  setTimeout(() => {
    const closed = rootClasses.has('tour-yielding');
    _stopObservingOverlays();
    console.log(JSON.stringify({
      open, closed, disconnected,
      watchesBody: watched.target === body && watched.opts.subtree && watched.opts.attributeFilter.includes('hidden'),
    }));
  }, 0);
}, 0);
"""
    )
    assert r == {"open": True, "closed": False, "disconnected": True, "watchesBody": True}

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


ASKS_THE_USER_TO_ACT = re.compile(r"\bclick\b|\btype right now\b", re.IGNORECASE)


@pytest.mark.parametrize("named", ["true", "false"])
def test_every_step_that_asks_the_reader_to_act_on_its_target_is_interactive(named):
    import base64

    source = base64.b64encode(TOUR_JS.read_bytes()).decode()
    script = (
        f"globalThis.window = {{ _agNamedDestinations: {named} }};\n"
        f"import('data:text/javascript;base64,{source}').then((m) => {{\n"
        "  const out = [];\n"
        "  for (const [id, steps] of Object.entries(m.TOURS)) for (const s of steps) out.push({\n"
        "    id, key: s.key, interactive: !!s.interactive, selector: s.selector || null,\n"
        "    copy: [s.desc, ...(s.points || [])].join(' '),\n"
        "  });\n"
        "  console.log(JSON.stringify(out));\n"
        "});\n"
    )
    steps = _run(script)
    assert steps
    wrong = [
        f"{s['id']}/{s['key']}"
        for s in steps
        if s["selector"] and bool(ASKS_THE_USER_TO_ACT.search(s["copy"])) != s["interactive"]
    ]
    assert not wrong, wrong
    keys = {s["key"] for s in steps if s["interactive"]}
    assert {"ask", "in-stack", "add", "share"} <= keys
