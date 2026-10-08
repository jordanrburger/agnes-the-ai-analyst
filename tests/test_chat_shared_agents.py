"""Agents shared with the caller in /chat — the picker group and the header line.

Rendered through node against a small fake document (same approach as
`test_chat_reach_line.py`): the functions only use createElement, appendChild,
setAttribute and textContent.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT = Path("app/web/static/js/chat.js")
TEMPLATE = Path("app/web/templates/chat.html")

_FAKE_DOM = r"""
function mkEl(tag) {
  const el = {
    tagName: tag, children: [], _text: "", className: "", hidden: false,
    id: "", href: "", tabIndex: -1, dataset: {}, _attrs: {}, _on: {},
    classList: {
      _own: new Set(),
      add(c) { this._own.add(c); }, remove(c) { this._own.delete(c); },
      contains(c) { return this._own.has(c); },
    },
    appendChild(c) { this.children.push(c); return c; },
    addEventListener(n, fn) { this._on[n] = fn; },
    setAttribute(k, v) { this._attrs[k] = v; },
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v); this.children = []; },
    get innerHTML() { return ""; },
    set innerHTML(v) { this.children = []; this._text = ""; },
  };
  return el;
}
function text(el) {
  if (!el) return "";
  let out = el._text || "";
  for (const c of el.children) out += text(c);
  return out;
}
function walk(el, fn) { fn(el); for (const c of el.children) walk(c, fn); }
const REGISTRY = {};
const $ = (id) => REGISTRY[id] || null;
const document = {
  createElement: mkEl,
  createElementNS: (_ns, tag) => mkEl(tag),
  getElementById: (id) => REGISTRY[id] || null,
};
"""


def _slice(src: str, opener: str) -> str:
    start = src.index(opener)
    end = src.index("\n}\n", start) + 3
    return src[start:end]


def _run(script: str):
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    out = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return json.loads(out.stdout)


def _src() -> str:
    return CHAT.read_text(encoding="utf-8")


def _own(id_: str, name: str) -> dict:
    return {"id": id_, "slug": name.lower(), "name": name, "role": f"{name} role", "mine": True, "status": "ready"}


def _shared(id_: str, name: str, owner: str = "Dana Novak", **extra) -> dict:
    return {
        "id": id_,
        "slug": name.lower().replace(" ", "-"),
        "name": name,
        "role": "hidden role",
        "mine": False,
        "status": "ready",
        "owner_name": owner,
        **extra,
    }


def _picker(own: list, runnable: list, *, sessions=(), current_id=None) -> dict:
    src = _src()
    script = "\n".join(
        [
            _FAKE_DOM,
            "const AGENT_BLOCKED_STATES = {};",
            "const _reachFor = () => null;",
            "let _sessionsCache = %s;" % json.dumps(list(sessions)),
            "let _agentsCache = %s;" % json.dumps(own),
            "let _runnableAgents = %s;" % json.dumps(runnable),
            "let _pendingAgentSlug = null, _pendingAgentId = null, _pendingAgentPicked = false;",
            "const _selectedAgent = () => null;",
            "const _closeAgentSelect = () => {}, _setAgentRefusal = () => {}, _syncAgentSelect = () => {};",
            "const _syncMemoryControl = () => {}, _renderAgentHero = () => {};",
            "REGISTRY['chat-agent-select'] = mkEl('div'); REGISTRY['chat-agent-select'].dataset.brand = 'Agnes';",
            "REGISTRY['chat-agent-select-list'] = mkEl('ul');",
            _slice(src, "function _agentLabel("),
            _slice(src, "function _defaultAgent() {"),
            _slice(src, "function _rankedNamedAgents() {"),
            _slice(src, "function _rankedSharedAgents() {"),
            _slice(src, "function _agentPostKey(a) {"),
            _slice(src, "function _rankByRecency(named) {"),
            _slice(src, "function _agentSelectRows() {"),
            _slice(src, "function _renderAgentSelectMenu(filter) {"),
            "_renderAgentSelectMenu('');",
            "const list = REGISTRY['chat-agent-select-list'];",
            """const rows = [];
            walk(list, (e) => { if (e._attrs.role === 'option') rows.push({
              name: text(e.children[1].children[0]), secondary: text(e.children[1].children[1] || null),
              tabIndex: e.tabIndex }); });
            const groups = [];
            walk(list, (e) => { if (e.className === 'cloud-chat-agent-select-group') groups.push({
              role: e._attrs.role, head: text(e.children[0]), tabIndex: e.children[0].tabIndex,
              listRole: e.children[1]._attrs.role, labelledby: e.children[1]._attrs['aria-labelledby'],
              headId: e.children[0].id, options: e.children[1].children.length }); });
            const top = list.children.map((c) => c.className);
            // pick the last option and report what it would post
            let picked = null;
            walk(list, (e) => { if (e._attrs.role === 'option') picked = e; });
            picked._on.click();
            console.log(JSON.stringify({rows, groups, top,
              pending: [_pendingAgentSlug, _pendingAgentId, _pendingAgentPicked]}));""",
        ]
    )
    return _run(script)


class TestPicker:
    def test_shared_group_sits_under_own_agents_with_owner_as_secondary_text(self):
        got = _picker(
            [_own("a1", "Mine")],
            [_own("a1", "Mine"), _shared("s1", "Pipeline digest")],
        )
        assert [r["name"] for r in got["rows"]] == ["Agnes", "Mine", "Pipeline digest"]
        assert got["rows"][2]["secondary"] == "Dana Novak"
        assert got["rows"][1]["secondary"] == "Mine role"
        assert got["groups"][0]["head"] == "Shared with you"
        assert got["groups"][0]["options"] == 1
        # group is last, after every own row
        assert got["top"][-1] == "cloud-chat-agent-select-group"

    def test_heading_is_not_an_option_and_not_focusable(self):
        got = _picker([], [_shared("s1", "Pipeline digest")])
        g = got["groups"][0]
        assert g["role"] == "presentation"
        assert g["tabIndex"] == -1
        assert g["listRole"] == "group"
        assert g["labelledby"] == g["headId"]
        assert all(r["tabIndex"] == 0 for r in got["rows"])
        assert len(got["rows"]) == 2  # default + the shared agent, heading excluded

    def test_picker_is_usable_with_only_shared_agents(self):
        got = _picker([], [_shared("s1", "Pipeline digest")])
        assert [r["name"] for r in got["rows"]] == ["Agnes", "Pipeline digest"]

    def test_no_group_when_nothing_is_shared(self):
        got = _picker([_own("a1", "Mine")], [_own("a1", "Mine")])
        assert got["groups"] == []

    def test_picking_a_shared_agent_posts_its_id_like_the_deep_link(self):
        got = _picker([], [_shared("agt_shared", "Pipeline digest")])
        assert got["pending"] == ["agt_shared", "agt_shared", True]

    def test_picking_an_own_agent_still_posts_its_slug(self):
        got = _picker([_own("a1", "Mine")], [_own("a1", "Mine")])
        assert got["pending"] == ["mine", "a1", True]

    def test_shared_agents_rank_by_recent_conversation(self):
        got = _picker(
            [],
            [_shared("s1", "Alpha"), _shared("s2", "Beta")],
            sessions=[{"agent_id": "s2", "last_message_at": "2026-01-02"}],
        )
        assert [r["name"] for r in got["rows"]] == ["Agnes", "Beta", "Alpha"]


def _line(agent: dict) -> dict:
    src = _src()
    script = "\n".join(
        [
            _FAKE_DOM,
            _slice(src, "function _viaGroupsPhrase(groups) {"),
            _slice(src, "function _paintSharedAgentLine(host, agent) {"),
            "const host = mkEl('p');",
            "const painted = _paintSharedAgentLine(host, %s);" % json.dumps(agent),
            """console.log(JSON.stringify({painted, text: text(host),
                links: host.children.filter(c => c.href).map(c => [c.href, c._text, c.className])}));""",
        ]
    )
    return _run(script)


def _owner(**kw) -> dict:
    return {"kind": "shared", "owner_name": "Dana Novak", "via_groups": [], "via_everyone": False, **kw}


class TestSharedHeaderLine:
    def test_one_group(self):
        got = _line(_shared("s1", "P", ownership=_owner(via_groups=[{"id": "g", "name": "Sales Ops"}])))
        assert got["text"] == "Dana Novak's agent · via Sales Ops · About"
        assert got["links"] == [["/agents?open=s1", "About", "cloud-chat-shared-line-about"]]

    def test_two_and_many_groups(self):
        two = _line(_shared("s1", "P", ownership=_owner(via_groups=[{"name": "Sales Ops"}, {"name": "Finance"}])))
        assert two["text"] == "Dana Novak's agent · via Sales Ops and Finance · About"
        many = _line(_shared("s1", "P", ownership=_owner(via_groups=[{"name": "A"}, {"name": "B"}, {"name": "C"}])))
        assert many["text"] == "Dana Novak's agent · via A +2 · About"

    def test_everyone_only(self):
        got = _line(_shared("s1", "P", ownership=_owner(via_everyone=True)))
        assert got["text"] == "Dana Novak's agent · shared with everyone · About"

    def test_named_group_wins_over_everyone(self):
        got = _line(_shared("s1", "P", ownership=_owner(via_groups=[{"name": "Sales Ops"}], via_everyone=True)))
        assert got["text"] == "Dana Novak's agent · via Sales Ops · About"

    def test_degrades_when_ownership_details_are_absent(self):
        got = _line(_shared("s1", "P"))
        assert got["text"] == "Dana Novak's agent · About"

    def test_tools_unavailable_chip_links_to_about(self):
        one = _line(_shared("s1", "P", tools_unavailable=[{"connection": "K", "tool": "t"}]))
        assert one["text"].endswith("1 tool isn't available to you")
        assert one["links"][-1] == ["/agents?open=s1", "1 tool isn't available to you", "cloud-chat-shared-line-warn"]
        two = _line(_shared("s1", "P", tools_unavailable=[{}, {}]))
        assert two["text"].endswith("2 tools aren't available to you")

    def test_no_chip_when_nothing_is_unavailable(self):
        assert "available" not in _line(_shared("s1", "P", tools_unavailable=[]))["text"]

    def test_own_agent_gets_no_line(self):
        got = _line(_own("a1", "Mine"))
        assert got["painted"] is False
        assert got["text"] == ""


class TestWiring:
    def test_stale_404_comment_is_gone(self):
        assert "would produce a 404" not in _src()

    def test_template_has_the_thread_meta_slot(self):
        assert 'id="chat-thread-agent-meta"' in TEMPLATE.read_text(encoding="utf-8")

    def test_pending_pick_compares_on_the_post_key(self):
        src = _src()
        body = _slice(src, "function _pendingPickChangesAgent() {")
        assert "_agentPostKey(bound)" in body
