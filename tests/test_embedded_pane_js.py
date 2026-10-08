from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app" / "web" / "templates" / "_embedded_pane.html"

_PANE = [r"^/admin/store/submissions$", r"^/admin/store/submissions/[^/]+$", r"^/marketplace/flea/[^/]+$"]

_HARNESS = r"""
const docHandlers = {}, winHandlers = {};
const posted = [], topAssigned = [], assigned = [], replaced = [];
const here = new URL(HERE);
const loc = {
  get href() { return here.href; }, get origin() { return here.origin; },
  get pathname() { return here.pathname; }, get search() { return here.search; },
  get hash() { return here.hash; },
  assign: (u) => assigned.push(u), replace: (u) => replaced.push(u),
};
global.window = global;
Object.defineProperty(globalThis, 'location', { value: loc, configurable: true, writable: true });
const topWindow = { location: { assign: (u) => topAssigned.push(u) } };
global.top = FRAMED ? topWindow : global;
global.parent = { postMessage: (m, o) => posted.push({ m, o }) };
global.HTMLFormElement = class {};
const fetched = [];
global.fetch = (input, init) => { fetched.push(input); return Promise.resolve({ ok: !String(input).includes('fail') }); };
const store = {};
global.sessionStorage = { getItem: (k) => store[k] || null, setItem: (k, v) => { store[k] = v; }, removeItem: (k) => { delete store[k]; } };
global.getComputedStyle = () => ({ display: 'block', visibility: 'visible' });
const openPopups = [];
global.document = {
  referrer: REFERRER,
  getElementById: (id) => id === 'agnes-embed-config' ? { textContent: JSON.stringify(CONFIG) } : null,
  querySelectorAll: () => openPopups,
  addEventListener: (n, f, c) => { (docHandlers[n] ||= []).push({ f, c: !!c }); },
  createElement: () => ({}),
};
window.addEventListener = (n, f) => { (winHandlers[n] ||= []).push(f); };
function link(href, attrs) {
  attrs = Object.assign({ href }, attrs || {});
  const a = {
    getAttribute: (k) => k in attrs ? attrs[k] : null,
    hasAttribute: (k) => k in attrs,
    set href(v) { attrs.href = v; }, get href() { return attrs.href; },
    set target(v) { attrs.target = v; }, get target() { return attrs.target; },
  };
  a.closest = (sel) => sel === 'a[href]' ? a : null;
  return a;
}
function click(a) {
  const ev = { defaultPrevented: false, button: 0, target: a };
  (docHandlers.click || []).forEach((h) => h.f(ev));
  return { href: a.getAttribute('href'), target: a.getAttribute('target') };
}
function escape(target, prevented) {
  const ev = { key: 'Escape', defaultPrevented: false, target: target || { closest: () => null } };
  (docHandlers.keydown || []).filter((h) => h.c).forEach((h) => h.f(ev));
  if (prevented) ev.defaultPrevented = true;
  (winHandlers.keydown || []).forEach((f) => f(ev));
}
const out = {};
"""


def _script() -> str:
    text = TEMPLATE.read_text(encoding="utf-8")
    start = text.index("<script>\n(function")
    return text[start + len("<script>") : text.index("</script>", start)]


def _run(
    body: str,
    *,
    here: str = "http://agnes.test/admin/store/submissions/s1?embedded=1",
    framed: bool = True,
    referrer: str = "",
    before: str = "",
) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    prelude = (
        f"const HERE = {json.dumps(here)}; const FRAMED = {json.dumps(framed)};"
        f" const REFERRER = {json.dumps(referrer)}; const CONFIG = {json.dumps({'pane': _PANE})};"
    )
    script = prelude + _HARNESS + before + "\n" + _script() + "\n" + body + "\nconsole.log(JSON.stringify(out));"
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_a_link_in_the_same_section_stays_in_the_pane():
    out = _run("out.r = click(link('/marketplace/flea/e1'));")
    assert out["r"] == {"href": "http://agnes.test/marketplace/flea/e1?embedded=1", "target": None}


def test_a_link_elsewhere_opens_in_the_main_window_without_the_flag():
    out = _run("out.r = click(link('/admin/users?embedded=1'));")
    assert out["r"] == {"href": "http://agnes.test/admin/users", "target": "_top"}


def test_a_link_to_another_origin_opens_in_the_main_window():
    out = _run("out.r = click(link('https://elsewhere.example.com/x'));")
    assert out["r"]["target"] == "_top"


@pytest.mark.parametrize(
    "href", [" javascript:alert(1)", "java\nscript:alert(1)", "JAVASCRIPT:alert(1)", "mailto:a@b.c"]
)
def test_a_non_http_link_is_left_alone(href):
    out = _run(f"out.r = click(link({json.dumps(href)}));")
    assert out["r"] == {"href": href, "target": None}


def test_links_that_set_their_own_target_or_download_are_left_alone():
    out = _run(
        "out.blank = click(link('/admin/users', { target: '_blank' }));"
        "out.dl = click(link('/api/x.zip', { download: '' }));"
    )
    assert out["blank"] == {"href": "/admin/users", "target": "_blank"}
    assert out["dl"] == {"href": "/api/x.zip", "target": None}


def test_going_back_to_the_list_keeps_the_filter_it_came_from():
    out = _run(
        "out.r = click(link('/admin/store/submissions'));",
        referrer="http://agnes.test/admin/store/submissions?status=blocked_llm&embedded=1",
    )
    assert out["r"]["href"] == "http://agnes.test/admin/store/submissions?status=blocked_llm&embedded=1"


def test_script_navigation_follows_the_same_rule():
    out = _run(
        "AgnesNav.go('/admin/store/submissions?status=approved');"
        "AgnesNav.go('/marketplace?tab=flea');"
        "AgnesNav.go('javascript:alert(1)');"
        "out.assigned = assigned; out.top = topAssigned;"
    )
    assert out["assigned"] == ["http://agnes.test/admin/store/submissions?status=approved&embedded=1"]
    assert out["top"] == ["http://agnes.test/marketplace?tab=flea"]


def test_the_frame_reports_its_plain_location_to_the_parent_only():
    out = _run("out.posted = posted;")
    assert out["posted"] == [
        {
            "m": {"type": "agnes:embedded-location", "url": "http://agnes.test/admin/store/submissions/s1"},
            "o": "http://agnes.test",
        }
    ]


def test_escape_closes_the_pane_only_when_nothing_on_the_page_owns_it():
    out = _run(
        "posted.length = 0;"
        "escape();"
        "out.free = posted.length;"
        "escape({ closest: (s) => s.includes('input') ? {} : null });"
        "out.field = posted.length;"
        "escape(null, true);"
        "out.prevented = posted.length;"
        "openPopups.push({ hidden: false });"
        "escape();"
        "out.popup = posted.length;"
    )
    assert out == {"free": 1, "field": 1, "prevented": 1, "popup": 1}


def test_opened_outside_a_frame_it_reloads_as_the_normal_page():
    out = _run("out.replaced = replaced; out.nav = typeof window.AgnesNav;", framed=False)
    assert out["replaced"] == ["http://agnes.test/admin/store/submissions/s1"]
    assert out["nav"] == "undefined"


def test_a_deep_link_opens_at_the_top_of_its_section_not_mid_card():
    out = _run(
        "const scrolled = [];"
        "const section = { scrollIntoView: (o) => scrolled.push(['section', o.block]) };"
        "const note = { closest: (sel) => sel === 'section, .det-card' ? section : null,"
        " scrollIntoView: () => scrolled.push(['note']) };"
        "document.getElementById = (id) => id === 'lifecycle' ? note : null;"
        "(winHandlers.load || []).forEach((f) => f());"
        "out.scrolled = scrolled;",
        here="http://agnes.test/artifacts/a1?embedded=1#lifecycle",
    )
    assert out["scrolled"] == [["section", "start"]]


def test_without_a_deep_link_the_page_keeps_its_own_scroll():
    out = _run(
        "let calls = 0; document.getElementById = () => ({ scrollIntoView: () => calls++ });"
        "(winHandlers.load || []).forEach((f) => f());"
        "out.calls = calls;",
        here="http://agnes.test/artifacts/a1?embedded=1",
    )
    assert out["calls"] == 0


def test_a_successful_save_inside_the_page_tells_the_inbox_to_refresh():
    out = _run(
        "(async () => {"
        "await window.fetch('/api/x', { method: 'POST' });"
        "await window.fetch('/api/fail', { method: 'POST' });"
        "await window.fetch('/api/y');"
        "await window.fetch('https://elsewhere.test/api', { method: 'POST' });"
        "await window.fetch(new URL('https://elsewhere.test/x'), { method: 'POST' });"
        "await window.fetch({ url: 'https://elsewhere.test/r', method: 'POST' });"
        "await window.fetch(new URL('/api/z', 'http://agnes.test'), { method: 'POST' });"
        "await new Promise((r) => setTimeout(r, 0));"
        "out.changed = posted.filter((p) => p.m.type === 'agnes:embedded-changed').length;"
        "console.log(JSON.stringify(out)); })();"
        "out.pending = true;"
    )
    assert out.get("changed") == 2


def test_a_form_post_is_reported_after_the_page_reloads():
    out = _run(
        "out.flag = sessionStorage.getItem('agnes:embedded-changed');"
        "out.changed = posted.filter((p) => p.m.type === 'agnes:embedded-changed').length;",
        before="sessionStorage.setItem('agnes:embedded-changed', '1');",
    )
    assert out == {"flag": None, "changed": 1}
