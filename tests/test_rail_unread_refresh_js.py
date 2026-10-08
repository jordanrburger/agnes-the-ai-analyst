from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RAIL_JS = ROOT / "app" / "web" / "static" / "js" / "rail_menu.js"

_HARNESS = r"""
function el(id) {
  const node = {
    id, attrs: {}, children: [], parent: null, textContent: "", className: "",
    classList: { set: new Set(), toggle(c, on) { on ? this.set.add(c) : this.set.delete(c); }, contains(c) { return this.set.has(c); } },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
    querySelector(sel) { const m = sel.match(/\[([^=]+)="([^"]+)"\]/); return this.children.find((c) => c.attrs[m[1]] === m[2]) || null; },
    appendChild(c) { c.parent = this; this.children.push(c); },
    insertBefore(c, ref) { if (!ref) return this.appendChild(c); c.parent = this; this.children.splice(this.children.indexOf(ref), 0, c); },
    remove() { this.parent.children = this.parent.children.filter((x) => x !== this); },
  };
  return node;
}
function page(opts) {
  const nodes = {};
  if (opts.bell) nodes["nav-notifications"] = el("nav-notifications");
  nodes["rail-collapse-toggle"] = el("rail-collapse-toggle");
  const listeners = {};
  const doc = {
    readyState: "loading", visibilityState: opts.hidden ? "hidden" : "visible",
    getElementById: (id) => nodes[id] || null,
    createElement: () => el(null),
    addEventListener: (name, fn) => { (listeners["doc:" + name] = listeners["doc:" + name] || []).push(fn); },
  };
  const fetched = [];
  const timers = [];
  const win = {
    fetch: (url) => { fetched.push(url); return Promise.resolve({ ok: true, json: () => Promise.resolve({ count: opts.count, needs_you: opts.count, needs_you_new: opts.count, updates_unread: 0 }) }); },
    setInterval: (fn, ms) => { timers.push(ms); win.tick = fn; },
    addEventListener: (name, fn) => { (listeners["win:" + name] = listeners["win:" + name] || []).push(fn); },
  };
  return { nodes, doc, win, fetched, timers, listeners };
}
function badge(p) {
  const row = p.nodes["nav-notifications"];
  const b = row && row.querySelector('[data-rail-badge="notifications"]');
  return b ? b.textContent : null;
}
global.window = global;
global.addEventListener = () => {};
global.location = { pathname: "/", search: "", hash: "", href: "http://x/" };
global.history = { pushState() {}, replaceState() {} };
global.document = { readyState: "loading", addEventListener() {}, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] };
"""


def _run(body: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = (
        _HARNESS
        + RAIL_JS.read_text(encoding="utf-8")
        + "\n(async () => {\n"
        + body
        + "\n})().catch((e) => { console.error(e); process.exit(1); });"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_visible_page_refreshes_the_bell_every_minute_and_on_focus():
    result = _run(
        """
        const p = page({ bell: true, count: 3 });
        window.AgnesRailUnread.wire(p.win, p.doc);
        p.win.tick();
        await new Promise((r) => setTimeout(r, 0));
        const afterTick = badge(p);
        p.listeners["win:focus"][0]();
        await new Promise((r) => setTimeout(r, 0));
        console.log(JSON.stringify({
          timers: p.timers, fetched: p.fetched, afterTick,
          label: p.nodes["nav-notifications"].getAttribute("aria-label"),
          dot: p.nodes["rail-collapse-toggle"].classList.contains("has-unread"),
        }));
        """
    )
    assert result["timers"] == [60000]
    assert result["fetched"] == ["/api/notifications/unread-count", "/api/notifications/unread-count"]
    assert result["afterTick"] == "3"
    assert result["label"] == "Notifications — 3 need you, 3 new"
    assert result["dot"] is True


def test_a_hidden_tab_does_not_ask_the_server():
    result = _run(
        """
        const p = page({ bell: true, hidden: true, count: 3 });
        window.AgnesRailUnread.wire(p.win, p.doc);
        p.win.tick();
        await new Promise((r) => setTimeout(r, 0));
        console.log(JSON.stringify({ fetched: p.fetched }));
        """
    )
    assert result["fetched"] == []


def test_without_a_bell_nothing_is_wired():
    result = _run(
        """
        const p = page({ bell: false, count: 3 });
        window.AgnesRailUnread.wire(p.win, p.doc);
        console.log(JSON.stringify({ timers: p.timers, listeners: Object.keys(p.listeners) }));
        """
    )
    assert result == {"timers": [], "listeners": []}


def test_the_badge_stops_at_99_plus_and_disappears_at_zero():
    result = _run(
        """
        const p = page({ bell: true, count: 0 });
        window.AgnesRailUnread.sync({ needs_you: 99, needs_you_new: 0, updates_unread: 0 }, p.doc);
        const edge = badge(p);
        window.AgnesRailUnread.sync({ needs_you: 100, needs_you_new: 0, updates_unread: 0 }, p.doc);
        const many = badge(p);
        window.AgnesRailUnread.sync({ needs_you: 0, needs_you_new: 0, updates_unread: 0 }, p.doc);
        console.log(JSON.stringify({
          edge, many, gone: badge(p),
          label: p.nodes["nav-notifications"].getAttribute("aria-label"),
          dot: p.nodes["rail-collapse-toggle"].classList.contains("has-unread"),
          menu: p.nodes["rail-collapse-toggle"].getAttribute("aria-label"),
        }));
        """
    )
    assert result == {"edge": "99", "many": "99+", "gone": None, "label": "Notifications", "dot": False, "menu": "Menu"}


def test_the_number_stays_before_the_dot_and_the_phone_dot_is_quiet_for_updates_only():
    result = _run(
        """
        const p = page({ bell: true, count: 0 });
        window.AgnesRailUnread.sync({ needs_you: 0, needs_you_new: 0, updates_unread: 2 }, p.doc);
        const quiet = p.nodes["rail-collapse-toggle"].classList.contains("is-quiet");
        window.AgnesRailUnread.sync({ needs_you: 1, needs_you_new: 1, updates_unread: 2 }, p.doc);
        console.log(JSON.stringify({
          quiet,
          loud: !p.nodes["rail-collapse-toggle"].classList.contains("is-quiet"),
          order: p.nodes["nav-notifications"].children.map((c) => c.className),
        }));
        """
    )
    assert result == {"quiet": True, "loud": True, "order": ["rail-i-attn", "rail-i-dot"]}
