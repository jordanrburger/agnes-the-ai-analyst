from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path("app/web/static/js")
RAIL_JS = JS / "rail_history.js"
CHAT_JS = JS / "chat.js"
MENU_JS = JS / "components" / "chat_row_menu.js"
MARK_JS = JS / "components" / "agent_mark.js"
STATUS_JS = JS / "chat_session_status.js"
RAIL_CSS = Path("app/web/static/css/rail.css")
CHAT_CSS = Path("app/web/static/css/chat.css")

DOM = r"""
class ClassList {
  constructor() { this.s = new Set(); }
  add(...c) { c.forEach((x) => this.s.add(x)); }
  remove(...c) { c.forEach((x) => this.s.delete(x)); }
  contains(c) { return this.s.has(c); }
  toggle(c, on) { if (on === undefined) on = !this.s.has(c); on ? this.s.add(c) : this.s.delete(c); return on; }
}
class El {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.parentNode = null; this.attrs = {};
    this.dataset = {}; this.listeners = {}; this.classList = new ClassList(); this.style = {};
    this.textContent = ""; this.html = ""; this.hidden = false;
  }
  get className() { return [...this.classList.s].join(" "); }
  set className(v) { this.classList.s = new Set(String(v).split(/\s+/).filter(Boolean)); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  hasAttribute(k) { return k in this.attrs; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  after(n) { const p = this.parentNode; n.parentNode = p; p.children.splice(p.children.indexOf(this) + 1, 0, n); }
  remove() { const p = this.parentNode; if (p) p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; }
  set innerHTML(v) { this.html = v; if (v === "") this.children = []; }
  get innerHTML() { return this.html; }
  insertAdjacentHTML(_where, v) { this.html += v; }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  get isConnected() { return true; }
  focus() {}
  walk() { return [this, ...this.children.flatMap((c) => c.walk())]; }
  matches(sel) {
    if (sel.startsWith(".")) return this.classList.contains(sel.slice(1));
    if (sel === "li[data-id]") return this.tagName === "LI" && "id" in this.dataset;
    throw new Error("unsupported selector " + sel);
  }
  querySelectorAll(sel) { return this.walk().slice(1).filter((e) => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  click(init) {
    const e = Object.assign({ type: "click", button: 0, metaKey: false, ctrlKey: false, shiftKey: false,
      altKey: false, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; },
      stopPropagation() {} }, init || {});
    for (const f of this.listeners.click || []) f.call(this, e);
    return e;
  }
}
const byId = {};
globalThis.window = globalThis;
globalThis.document = {
  body: new El("body"),
  createElement: (t) => new El(t),
  createElementNS: (_ns, t) => new El(t),
  title: "Agnes",
  visibilityState: "visible",
  getElementById: (id) => byId[id] || null,
  querySelector: () => null,
  addEventListener() {},
};
globalThis.addEventListener = () => {};
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.fetch = (url) => String(url).startsWith("/api/chat/sessions")
  ? Promise.resolve({ ok: true, status: 200, headers: { get: () => null }, json: async () => SESSIONS })
  : new Promise(() => {});
const list = (id) => { byId[id] = new El("ul"); return byId[id]; };
const shape = (el) => ({
  tag: el.tagName, cls: el.className, attrs: el.attrs, href: el.href === undefined ? null : el.href,
  title: el.title === undefined ? null : el.title,
  tabIndex: el.tabIndex === undefined ? null : el.tabIndex,
  listens: Object.keys(el.listeners), children: el.children.map(shape),
});
"""

SESSIONS = [
    {
        "id": "pin 1/a?b",
        "title": "Pinned report",
        "pinned": True,
        "message_count": 3,
        "unattended": True,
        "agent_is_default": True,
        "status": {"state": "running", "at": "2026-10-05T12:00:00+00:00"},
    },
    {
        "id": "s2",
        "title": "Second",
        "pinned": False,
        "message_count": 2,
        "surface": "slack_dm",
        "agent_name": "Delivery Health",
        "agent_initials": "DH",
    },
    {"id": "s3", "title": "Third", "pinned": False, "message_count": 4},
]


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    return node


def _slice(src: str, start: str, end: str = "\n}\n") -> str:
    i = src.index(start)
    return src[i : src.index(end, i) + len(end)]


def _modules() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in (MARK_JS, STATUS_JS, MENU_JS))


def _run(body: str) -> dict:
    prelude = f"const SESSIONS = {json.dumps(SESSIONS)};\n"
    out = subprocess.run([_node(), "-e", prelude + DOM + body], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _rail_rows() -> dict:
    return _run(
        f"""
        list("chat-list"); list("pinned-chat-list");
        {_modules()}
        {RAIL_JS.read_text(encoding="utf-8")}
        (async () => {{
          for (let i = 0; i < 5; i++) await new Promise((r) => setTimeout(r, 0));
          const rows = [...byId["pinned-chat-list"].children, ...byId["chat-list"].children];
          process.stdout.write(JSON.stringify({{ rows: rows.map(shape) }}));
        }})();
        """
    )


def _chat_renderer(setup: str, body: str) -> dict:
    src = CHAT_JS.read_text(encoding="utf-8")
    pin_svg = _slice(src, "const PIN_SVG =", '"</svg>";\n')
    make = _slice(src, "function _makeSidebarItem(s) {")
    mark_active = _slice(src, "function markActiveSidebar(chatId) {")
    host_rail = _slice(src, "function _hostRail() {")
    rows = _slice(src, "function _sidebarRows() {")
    rename = _slice(src, "function applySessionRename(frame) {")
    return _run(
        f"""
        let currentChatId = "s2";
        const opened = []; const journeys = [];
        function openSession(id) {{ opened.push(id); }}
        function _journeyStart(kind) {{ journeys.push(kind); }}
        async function setSessionPinned() {{}}
        async function renameSessionPrompt() {{}}
        async function archiveSession() {{}}
        async function loadSidebar() {{}}
        function setThreadTitle() {{}}
        function isSidebarCollapsed() {{ return false; }}
        function _firstInitial(s) {{ return (s.title || "?")[0]; }}
        const _sessionsCache = SESSIONS.map((s) => ({{ ...s }}));
        {_modules()}
        {pin_svg}
        {make}
        {host_rail}
        {mark_active}
        {rows}
        {rename}
        const sessions = SESSIONS;
        {setup}
        {body}
        """
    )


def _link(row: dict) -> dict:
    return row["children"][0]


def test_rail_rows_are_links_with_the_menu_beside_them():
    rows = _rail_rows()["rows"]
    assert [r["children"][0]["href"] for r in rows] == [
        "/chat?session=pin%201%2Fa%3Fb",
        "/chat?session=s2",
        "/chat?session=s3",
    ]
    for row in rows:
        assert row["tag"] == "LI"
        assert "role" not in row["attrs"] and row["tabIndex"] is None and row["listens"] == []
        assert [(c["tag"], c["cls"]) for c in row["children"]] == [
            ("A", "cloud-chat-list-link"),
            ("BUTTON", "chat-rowmenu-btn"),
        ]
        link = _link(row)
        assert link["listens"] == []
        assert "cloud-chat-list-label" in [c["cls"] for c in link["children"]]
        assert link["attrs"]["aria-label"] == link["title"]
    assert [c["cls"] for c in _link(rows[0])["children"]] == [
        "agent-mark agent-mark--default",
        "cloud-chat-list-label",
        "cloud-chat-list-status",
        "chat-origin-badge",
        "cloud-chat-pin-flag",
    ]
    assert [c["cls"] for c in _link(rows[1])["children"]] == [
        "agent-mark agent-mark--named",
        "cloud-chat-list-label",
        "cloud-chat-surface-badge",
    ]
    assert [_link(r)["title"] for r in rows] == ["Pinned report — Agnes", "Second — Delivery Health", "Third"]


def test_chat_rows_match_the_rail_rows():
    out = _chat_renderer(
        "",
        """
        process.stdout.write(JSON.stringify({ rows: sessions.map((s) => shape(_makeSidebarItem(s))) }));
        """,
    )
    rail = _rail_rows()["rows"]

    def skeleton(node):
        return (node["tag"], node["cls"].replace("is-active", "").strip(), [skeleton(c) for c in node["children"]])

    assert [skeleton(r) for r in out["rows"]] == [skeleton(r) for r in rail]
    assert [_link(r)["href"] for r in out["rows"]] == [_link(r)["href"] for r in rail]
    for row in out["rows"]:
        assert "role" not in row["attrs"] and row["tabIndex"] is None and row["listens"] == []


def test_chat_open_row_is_marked_current():
    out = _chat_renderer(
        "",
        """
        const rows = sessions.map((s) => _makeSidebarItem(s));
        process.stdout.write(JSON.stringify({
          active: rows.map((li) => li.classList.contains("is-active")),
          current: rows.map((li) => li.children[0].getAttribute("aria-current")),
        }));
        """,
    )
    assert out == {"active": [False, True, False], "current": [None, "page", None]}


@pytest.mark.parametrize(
    "init",
    [{"metaKey": True}, {"ctrlKey": True}, {"shiftKey": True}, {"altKey": True}, {"button": 1}],
)
def test_chat_modified_clicks_are_left_to_the_browser(init):
    out = _chat_renderer(
        "const li = _makeSidebarItem(sessions[2]);",
        f"""
        const link = li.children[0];
        const e = link.click({json.dumps(init)});
        process.stdout.write(JSON.stringify({{
          tag: link.tagName, listens: Object.keys(link.listeners), prevented: e.defaultPrevented, opened, journeys,
        }}));
        """,
    )
    assert out == {"tag": "A", "listens": ["click"], "prevented": False, "opened": [], "journeys": []}


def test_chat_plain_click_opens_in_place():
    out = _chat_renderer(
        "const li = _makeSidebarItem(sessions[2]);",
        """
        const e = li.children[0].click();
        process.stdout.write(JSON.stringify({ prevented: e.defaultPrevented, opened, journeys }));
        """,
    )
    assert out == {"prevented": True, "opened": ["s3"], "journeys": ["chat_open"]}


def test_chat_switching_moves_aria_current():
    out = _chat_renderer(
        """
        const ul = list("chat-list");
        for (const s of sessions) ul.appendChild(_makeSidebarItem(s));
        """,
        """
        markActiveSidebar("s3");
        process.stdout.write(JSON.stringify(ul.children.map((li) => [
          li.classList.contains("is-active"), li.children[0].getAttribute("aria-current"),
        ])));
        """,
    )
    assert out == [[False, None], [False, None], [True, "page"]]


@pytest.mark.parametrize("path", [RAIL_CSS, CHAT_CSS])
def test_focus_ring_follows_the_link(path):
    css = path.read_text(encoding="utf-8")
    assert ".cloud-chat-list-link:focus-visible {" in css
    assert "li:focus-visible" not in css and "li[data-id]:focus-visible" not in css
    assert ":has(> .cloud-chat-list-link:focus-visible) .chat-rowmenu-btn" in css


def test_chat_paused_badge_stays_inside_the_link():
    out = _chat_renderer(
        "",
        """
        const li = _makeSidebarItem({ ...sessions[2], paused: true });
        process.stdout.write(JSON.stringify(shape(li)));
        """,
    )
    assert [c["cls"] for c in out["children"]] == ["cloud-chat-list-link", "chat-rowmenu-btn"]
    assert "cloud-chat-paused-badge" in [c["cls"] for c in _link(out)["children"]]


def test_chat_rename_relabels_the_link():
    out = _chat_renderer(
        """
        const ul = list("chat-list");
        for (const s of sessions) ul.appendChild(_makeSidebarItem(s));
        """,
        """
        applySessionRename({ chat_id: "s2", title: "Renamed" });
        const li = ul.children[1];
        const link = li.children[0];
        process.stdout.write(JSON.stringify({
          title: link.title, aria: link.getAttribute("aria-label"), current: link.getAttribute("aria-current"),
          label: link.querySelector(".cloud-chat-list-label").textContent,
          menu: li.querySelector(".chat-rowmenu-btn").getAttribute("aria-label"),
        }));
        """,
    )
    assert out == {
        "title": "Renamed — Delivery Health",
        "aria": "Renamed — Delivery Health",
        "current": "page",
        "label": "Renamed",
        "menu": "More actions for Renamed",
    }
