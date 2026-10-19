"""Agents shared with the caller in /chat — the picker group and the header line.

Rendered through node against a small fake document (same approach as
`test_chat_reach_line.py`): the functions only use createElement, appendChild,
setAttribute and textContent.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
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


def _shared(id_: str, name: str, owner: str = "Dana Novak", ownership=None, **extra) -> dict:
    """A shared row in the REAL API shape: no top-level owner_name, and the
    ownership block nested under `card` (as `GET /api/v1/agents` returns it)."""
    return {
        "id": id_,
        "slug": name.lower().replace(" ", "-"),
        "name": name,
        "role": "hidden role",
        "mine": False,
        "status": "ready",
        "tools_unavailable": [],
        "card": {
            "status": "ready",
            "ownership": {
                "kind": "shared",
                "owner_name": owner,
                "owner_active": True,
                "via_groups": [],
                "via_everyone": False,
                **(ownership or {}),
            },
        },
        **extra,
    }


def _picker(own: list, runnable: list, *, sessions=(), current_id=None, filter_text="") -> dict:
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
            "const _opened = []; const _openAgentConversationOrFail = (ref) => _opened.push(ref);",
            "REGISTRY['chat-agent-select'] = mkEl('div'); REGISTRY['chat-agent-select'].dataset.brand = 'Agnes';",
            "REGISTRY['chat-agent-select-list'] = mkEl('ul');",
            _slice(src, "function _agentOwnership(a) {"),
            _slice(src, "function _sharedOwnerName(a) {"),
            _slice(src, "function _agentLabel("),
            _slice(src, "function _defaultAgent() {"),
            _slice(src, "function _rankedNamedAgents() {"),
            _slice(src, "function _rankedSharedAgents() {"),
            _slice(src, "function _agentPostKey(a) {"),
            _slice(src, "function _rankByRecency(named) {"),
            _slice(src, "function _agentSelectRows() {"),
            _slice(src, "function _renderAgentSelectMenu(filter) {"),
            "_renderAgentSelectMenu(%s);" % json.dumps(filter_text),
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
            const ownGroup = (c) => c.className === 'cloud-chat-agent-select-group' && c.children[0].className.includes('own-head');
            const heads = list.children.filter(ownGroup).map((c) => text(c.children[0]));
            const headAt = list.children.findIndex(ownGroup);
            // pick the last option and report what it would post
            let picked = null;
            walk(list, (e) => { if (e._attrs.role === 'option') picked = e; });
            if (picked) picked._on.click();
            console.log(JSON.stringify({rows, groups, top, heads, headAt,
              pending: [_pendingAgentSlug, _pendingAgentId, _pendingAgentPicked], opened: _opened}));""",
        ]
    )
    return _run(script)


class TestPicker:
    def test_own_agents_get_a_heading_under_the_default_row(self):
        got = _picker([_own("a1", "Mine")], [_own("a1", "Mine"), _shared("s1", "Pipeline digest")])
        assert got["heads"] == ["Your agents"]
        assert got["headAt"] == 1  # after the default row; own agents sit inside it
        own = got["groups"][0]
        assert own["listRole"] == "group" and own["labelledby"] == own["headId"] and own["options"] == 1
        assert got["top"][-1] == "cloud-chat-agent-select-group"

    def test_own_agents_get_a_heading_without_shared_agents_too(self):
        got = _picker([_own("a1", "Mine")], [_own("a1", "Mine")])
        assert got["heads"] == ["Your agents"]
        assert got["headAt"] == 1

    def test_no_own_heading_when_the_caller_owns_nothing(self):
        got = _picker([], [_shared("s1", "Pipeline digest")])
        assert got["heads"] == []

    def test_filter_matches_the_owner_name_of_shared_rows(self):
        runnable = [_own("a1", "Mine"), _shared("s1", "Pipeline digest"), _shared("s2", "Other", owner="Finn Ek")]
        got = _picker([_own("a1", "Mine")], runnable, filter_text="dana")
        assert [r["name"] for r in got["rows"]] == ["Pipeline digest"]
        got = _picker([_own("a1", "Mine")], runnable, filter_text="finn")
        assert [r["name"] for r in got["rows"]] == ["Other"]

    def test_owner_name_comes_from_card_ownership_in_the_picker(self):
        got = _picker([], [_shared("s1", "Pipeline digest")])
        assert got["rows"][1]["secondary"] == "Dana Novak"

    def test_shared_group_sits_under_own_agents_with_owner_as_secondary_text(self):
        got = _picker(
            [_own("a1", "Mine")],
            [_own("a1", "Mine"), _shared("s1", "Pipeline digest")],
        )
        assert [r["name"] for r in got["rows"]] == ["Agnes", "Mine", "Pipeline digest"]
        assert got["rows"][2]["secondary"] == "Dana Novak"
        assert got["rows"][1]["secondary"] == "Mine role"
        assert [g["head"] for g in got["groups"]] == ["Your agents", "Shared with you"]
        assert got["groups"][-1]["options"] == 1
        # group is last, after every own row
        assert got["top"][-1] == "cloud-chat-agent-select-group"

    def test_heading_is_not_an_option_and_not_focusable(self):
        got = _picker([], [_shared("s1", "Pipeline digest")])
        g = got["groups"][0]
        assert g["role"] == "presentation"
        assert g["tabIndex"] == -1
        assert g["listRole"] == "group"
        assert g["labelledby"] == g["headId"]
        assert [r["tabIndex"] for r in got["rows"]] == [0, -1]
        assert len(got["rows"]) == 2  # default + the shared agent, heading excluded

    def test_picker_is_usable_with_only_shared_agents(self):
        got = _picker([], [_shared("s1", "Pipeline digest")])
        assert [r["name"] for r in got["rows"]] == ["Agnes", "Pipeline digest"]

    def test_only_the_own_group_when_nothing_is_shared(self):
        got = _picker([_own("a1", "Mine")], [_own("a1", "Mine")])
        assert [(g["head"], g["options"]) for g in got["groups"]] == [("Your agents", 1)]

    def test_picking_a_shared_agent_posts_its_id_like_the_deep_link(self):
        got = _picker([], [_shared("agt_shared", "Pipeline digest")])
        assert got["opened"] == ["agt_shared"]

    def test_picking_an_own_agent_still_posts_its_slug(self):
        got = _picker([_own("a1", "Mine")], [_own("a1", "Mine")])
        assert got["opened"] == ["mine"]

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
            _slice(src, "function _agentOwnership(a) {"),
            _slice(src, "function _sharedOwnerName(a) {"),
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
    return kw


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
        row = _shared("s1", "P")
        row["card"]["ownership"] = {"kind": "shared", "owner_name": "Dana Novak"}
        got = _line(row)
        assert got["text"] == "Dana Novak's agent · About"

    def test_reads_ownership_from_the_card_where_the_api_puts_it(self):
        row = _shared("s1", "P", ownership=_owner(via_groups=[{"name": "Sales Ops"}]))
        assert "ownership" not in row and "owner_name" not in row
        assert _line(row)["text"] == "Dana Novak's agent · via Sales Ops · About"

    def test_row_level_ownership_still_wins_when_present(self):
        row = _shared("s1", "P", ownership=_owner(via_groups=[{"name": "Card"}]))
        row["ownership"] = {"owner_name": "Row Owner", "via_groups": [{"name": "Row"}]}
        assert _line(row)["text"] == "Row Owner's agent · via Row · About"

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


class TestDraftIdentity:
    def test_a_shared_draft_resolves_by_id_but_stays_out_of_the_picker(self):
        src = _src()
        draft = _shared("d1", "Half built")
        draft["status"] = "draft"
        script = "\n".join(
            [
                "let _agentsCache = [], _runnableAgents = [], _knownAgents = %s;" % json.dumps([draft]),
                _slice(src, "function _agentById(id) {"),
                "console.log(JSON.stringify({found: (_agentById('d1') || {}).name, none: _agentById('zz')}));",
            ]
        )
        assert _run(script) == {"found": "Half built", "none": None}

    def test_an_own_draft_opens_by_id_or_slug(self):
        src = _src()
        ready = _own("r1", "Digest")
        draft = _own("d1", "Board pack")
        draft["status"] = "draft"
        script = "\n".join(
            [
                f"let _agentsCache = {json.dumps([ready])}, _runnableAgents = {json.dumps([ready])};",
                f"let _knownAgents = {json.dumps([ready, draft])};",
                _slice(src, "function _agentFromRef(ref) {"),
                "console.log(JSON.stringify({byId: (_agentFromRef('d1') || {}).name, bySlug: (_agentFromRef('board pack') || {}).name, ready: (_agentFromRef('r1') || {}).name, none: _agentFromRef('zz')}));",
            ]
        )
        assert _run(script) == {"byId": "Board pack", "bySlug": "Board pack", "ready": "Digest", "none": None}

    def test_refresh_keeps_drafts_in_the_lookup_list_only(self):
        body = _slice(_src(), "async function _refreshAgents() {")
        assert "_knownAgents = (res.data || [])" in body
        assert "_runnableAgents = usable" in body
        assert 'a.status === "ready"' in body


class TestWiring:
    def test_warn_chip_uses_tokens_that_exist(self):
        css = Path("app/web/static/css/chat.css").read_text(encoding="utf-8")
        block = css[css.index(".cloud-chat-shared-line-warn {") :]
        block = block[: block.index("}")]
        for tok in ("--ds-accent-warn-bg", "--ds-accent-warn-ink", "--ds-accent-warn-line"):
            assert tok in block
        assert "--ds-warning-" not in block

    def test_stale_404_comment_is_gone(self):
        assert "would produce a 404" not in _src()

    def test_template_has_the_thread_meta_slot(self):
        assert 'id="chat-thread-agent-meta"' in TEMPLATE.read_text(encoding="utf-8")

    def test_pending_pick_compares_on_the_post_key(self):
        src = _src()
        body = _slice(src, "function _pendingPickChangesAgent() {")
        assert "_agentPostKey(bound)" in body


FIXTURE = Path("tests/fixtures/chat_shared_agent_rows.json")


class TestRealApiRows:
    """Rows captured from `GET /api/v1/agents?runnable=true` as a recipient
    (trimmed, nesting kept): `via_*` live only under `card.ownership`."""

    def _rows(self) -> dict:
        return {r["name"]: r for r in json.loads(FIXTURE.read_text(encoding="utf-8"))}

    def test_fixture_has_the_real_nesting(self):
        row = self._rows()["Pipeline digest"]
        assert "ownership" not in row and "via_groups" not in row
        assert row["card"]["ownership"]["via_groups"][0]["name"] == "Sales Ops"

    def test_header_lines_for_every_real_row(self):
        rows = self._rows()
        assert _line(rows["Pipeline digest"])["text"] == "Dana Novak's agent · via Sales Ops · About"
        assert _line(rows["Monthly close checker"])["text"] == "Dana Novak's agent · via Finance and Sales Ops · About"
        assert _line(rows["Data catalog guide"])["text"] == "Admin's agent · shared with everyone · About"
        assert _line(rows["Table finder"])["text"] == "Finn Okafor's agent · via Finance · About"

    def test_shared_draft_line_links_to_about_by_id(self):
        row = self._rows()["Table finder"]
        got = _line(row)
        assert got["links"][0][0] == f"/agents?open={row['id']}"

    def test_picker_lists_ready_real_rows_with_owner_names(self):
        rows = [r for r in self._rows().values() if r["status"] == "ready"]
        got = _picker([], rows)
        names = [r["name"] for r in got["rows"]]
        assert "Table finder" not in names
        assert "Pipeline digest" in names
        secondary = {r["name"]: r["secondary"] for r in got["rows"]}
        assert secondary["Pipeline digest"] == "Dana Novak"
        assert secondary["Partner deal-desk"] == "Maximilian van den Berg-Oppenheimer"


def _trust(agent, open_ended=None, own_known=True, empty=False, other_open=False, unresolved=0) -> dict:
    src = _src()
    known = ""
    if unresolved:
        known = "_sharedAgentReach.set('s1', %s);" % json.dumps({"unresolved": True, "gen": 0, "at": unresolved})
    elif open_ended is not None:
        reach = {"dataOpen": open_ended, "otherOpen": other_open, "nothing": empty, "gen": 0}
        known = "_sharedAgentReach.set('s1', %s);" % json.dumps(reach)
    script = "\n".join(
        [
            _FAKE_DOM,
            "const _selectedAgent = () => null;",
            "const fetch = () => new Promise(() => {});",
            "const _sharedAgentReach = new Map(), _sharedAgentReachPending = new Set(); let _sharedAgentReachGen = 0;",
            known,
            _slice(src, "function _agentOwnership(a) {"),
            _slice(src, "function _sharedOwnerName(a) {"),
            _slice(src, "function _paintTrustLine(host, agent) {"),
            "const host = mkEl('p'); host.hidden = true;",
            "_paintTrustLine(host, %s);" % json.dumps(agent),
            "console.log(JSON.stringify({hidden: host.hidden, text: text(host), refetching: _sharedAgentReachPending.has('s1')}));",
        ]
    )
    return _run(script)


class TestTrustLine:
    def test_open_skills_with_selected_data_do_not_claim_all_data(self):
        got = _trust(_shared("s1", "Pipeline digest"), open_ended=False, other_open=True)
        assert "everything" not in got["text"]
        assert got["hidden"] is False

    def test_hidden_until_the_scope_is_known_and_for_own_agents(self):
        assert _trust(_shared("s1", "Pipeline digest"))["hidden"] is True
        assert _trust(_own("a1", "Mine"), open_ended=False)["hidden"] is True

    def test_an_unresolved_check_hides_the_line_instead_of_an_old_claim(self):
        got = _trust(_shared("s1", "Pipeline digest"), unresolved=int(time.time() * 1000))
        assert got["hidden"] is True and got["refetching"] is False

    def test_an_old_unresolved_check_is_retried_on_a_later_render(self):
        got = _trust(_shared("s1", "Pipeline digest"), unresolved=int(time.time() * 1000) - 120000)
        assert got["hidden"] is True and got["refetching"] is True

    def test_a_failed_retry_waits_before_trying_again(self):
        src = _src()
        start = src.index("function _paintTrustLine(host, agent) {")
        body = src[start : src.index("if (!reach || reach.unresolved)", start)]
        assert "if (retryUnresolved) reach.at = Date.now();" in body
        assert body.index("reach.at = Date.now()") < body.index("_sharedAgentReachPending.add(agent.id)")

    def test_deactivated_owner_says_paused(self):
        agent = _shared("s1", "Pipeline digest", ownership={"owner_active": False})
        got = _trust(agent)
        assert got["hidden"] is False
        assert got["text"] == "Paused because Dana Novak left. An admin can transfer it to someone or delete it."
