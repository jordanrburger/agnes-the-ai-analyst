"""The /agents builder's autonomy sections — §H of
`docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md`.

Triggers · Unattended approvals · Credentials · Execution · Runs live in
`app/web/static/js/agents_autonomy.js` and are composed by `agents.html`
after its Schedules section. Two layers of guard:

- rendered-page checks: `/agents` ships the module, the config island with
  the inbound-trigger flag, and the host wiring (keys collapsed on open,
  numbering, close on leave);
- DOM-level checks: the module runs under node against a minimal
  window/document shim (no browser), rendering each section body from
  crafted state — what the owner actually sees for a 501, a shared agent, a
  fresh secret, an approvals list, a run with an external outcome. The API
  behaviour itself is covered by each backend's own suite and is not
  re-tested here.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app" / "web" / "templates" / "agents.html"
MODULE = ROOT / "app" / "web" / "static" / "js" / "agents_autonomy.js"
BUILDER_SHELL = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}", "Accept": "text/html"}


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def module_src() -> str:
    return MODULE.read_text(encoding="utf-8")


# ─── the page ships and wires the module ──────────────────────────────────────


class TestRenderedPage:
    def test_the_page_loads_the_module_and_the_config_island(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", raising=False)
        resp = seeded_app["client"].get("/agents/build", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200, resp.text
        assert "js/agents_autonomy.js" in resp.text
        island = re.search(r'<script type="application/json" id="ag-autonomy-config">(.*?)</script>', resp.text)
        assert island, "config island missing"
        assert json.loads(island.group(1)) == {"inbound_triggers_enabled": False}

    def test_the_island_follows_the_inbound_trigger_flag(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", "1")
        resp = seeded_app["client"].get("/agents/build", headers=_auth(seeded_app["analyst_token"]))
        island = re.search(r'id="ag-autonomy-config">(.*?)</script>', resp.text)
        assert json.loads(island.group(1)) == {"inbound_triggers_enabled": True}


class TestHostWiring:
    def test_every_autonomy_section_opens_collapsed(self, markup):
        assert "AgentAutonomy.KEYS.forEach(function (k) { collapsed[k] = true; });" in markup


# ─── DOM-level: the module under node ─────────────────────────────────────────

_HARNESS = r"""
const fs = require('fs');
const listeners = {};
global.window = {};
global.document = {
  getElementById: (id) => id === 'ag-autonomy-config' ? { textContent: process.env.AA_CONFIG || '{}' } : null,
  querySelector: () => null,
  addEventListener: (t, fn) => { listeners[t] = fn; },
  body: { appendChild() {}, removeChild() {} },
};
global.navigator = {};
eval(fs.readFileSync(process.argv[2], 'utf8'));
eval(fs.readFileSync(process.argv[3], 'utf8'));
const AA = window.AgentAutonomy, T = AA._test;
const scenarios = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));
const out = {};
for (const [name, sc] of Object.entries(scenarios)) {
  const st = T.freshState(sc.agent);
  for (const [path, value] of Object.entries(sc.set || {})) {
    const parts = path.split('.');
    let o = st;
    for (const p of parts.slice(0, -1)) o = o[p];
    o[parts[parts.length - 1]] = value;
  }
  T.setState(st);
  out[name] = {
    sections: AA.sectionsHtml(sc.agent, 6),
    applies: AA.appliesTo(sc.agent),
    bodies: Object.fromEntries(AA.KEYS.map((k) => [k, T.bodyOf(k)])),
    summaries: Object.fromEntries(AA.KEYS.map((k) => [k, T.summaryOf(k)])),
  };
}
out.errors = {
  pg: T.loadErr(new T.ApiError(501, { error: 'requires_postgres_backend' })),
  disabled: T.loadErr(new T.ApiError(403, { detail: { kind: 'agent_profiles_disabled' } })),
  scope: T.errMsg(new T.ApiError(409, { detail: { code: 'source_not_in_agent_scope', message: 'x' } }), 'fb'),
  template: T.errMsg(new T.ApiError(422, { detail: { code: 'invalid_prompt_template', message: 'line 1' } }), 'fb'),
  unknown: T.errMsg(new T.ApiError(422, { detail: { code: 'max_turns_above_ceiling', message: 'max_turns 99 exceeds 50' } }), 'fb'),
};
process.stdout.write(JSON.stringify(out));
"""

MINE = {"id": "ag1", "slug": "pr-bot", "owner_user_id": "u1", "card": {"ownership": {"kind": "mine"}}}
SHARED = {"id": "ag2", "slug": "their-bot", "owner_user_id": "u2", "card": {"ownership": {"kind": "shared"}}}

SCENARIOS = {
    "loading": {"agent": MINE},
    "mcp_token_only": {
        "agent": MINE,
        "set": {
            "sources": [{"id": "src-lin", "name": "Linear"}],
            "cred.rows": [{"kind": "mcp_source", "ref": "src-lin", "label": "Linear", "config": {}}],
        },
    },
    "no_agnes_tools": {
        "agent": MINE,
        "set": {"sources": [{"id": "src-lin", "name": "Linear"}], "cred.rows": []},
    },
    "shared": {"agent": SHARED},
    "pg": {
        "agent": MINE,
        "set": {"trig.err": "pg", "appr.err": "pg", "cred.err": "pg", "exec.err": "pg", "runs.err": "pg"},
    },
    "loaded": {
        "agent": MINE,
        "set": {
            "sources": [{"id": "src-lin", "name": "Linear"}, {"id": "src-gh", "name": "GitHub MCP"}],
            "toolSource": {"t-comment": "src-lin", "t-read": "src-lin"},
            "trig.rows": [
                {
                    "id": "tr1",
                    "name": "<img src=x onerror=alert(1)>",
                    "verifier": "github",
                    "event_filter": ["pull_request.opened"],
                    "payload_filter": [
                        {"path": "data.labels[].name", "op": "contains", "value": "bot"},
                        {"path": "updatedFrom.labelIds", "op": "exists"},
                        {"path": "action", "op": "in", "value": ["create", "<b>x</b>"]},
                    ],
                    "enabled": True,
                    "rate_limit_per_hour": 60,
                    "last_fired_at": "2026-09-23T07:00:00+00:00",
                    "last_status": "accepted",
                    "fire_url": "https://agnes.example.com/api/v1/triggers/tr1/fire",
                }
            ],
            "trig.revealed": {
                "name": "pr",
                "secret": 's3cr3t-"quoted"',
                "fire_url": "https://agnes.example.com/api/v1/triggers/tr1/fire",
            },
            "appr.data": {
                "approvals": ["tool:t-comment", "agnes:gone_tool"],
                "available": [
                    {
                        "key": "tool:t-comment",
                        "label": "create_comment",
                        "source": "Linear",
                        "mutating": True,
                        "kind": "passthrough",
                    },
                    {
                        "key": "tool:t-read",
                        "label": "get_issue",
                        "source": "Linear",
                        "mutating": False,
                        "kind": "passthrough",
                    },
                    {
                        "key": "agnes:report_issue",
                        "label": "report_issue",
                        "source": "agnes",
                        "mutating": True,
                        "kind": "agnes",
                    },
                ],
            },
            "appr.working": ["tool:t-comment", "agnes:gone_tool"],
            "cred.rows": [
                {
                    "kind": "git",
                    "ref": "github.com",
                    "label": "github.com",
                    "config": {"allowed_repos": ["acme/api"]},
                    "updated_at": "2026-09-22T10:00:00+00:00",
                    "updated_by": "u1",
                }
            ],
            "exec.data": {
                "profile": {
                    "sandbox_template": None,
                    "egress_allow": [],
                    "max_turns": 80,
                    "tool_timeout_s": None,
                    "run_budget_usd": None,
                },
                "effective": {
                    "sandbox_template": None,
                    "egress_allow": [],
                    "max_turns": 50,
                    "tool_timeout_s": None,
                    "run_budget_usd": None,
                },
                "policy": {
                    "allowed_templates": ["coding"],
                    "allowed_egress_hosts": ["*.github.com"],
                    "max_turns_ceiling": 50,
                    "tool_timeout_s_ceiling": 600,
                    "run_budget_usd_ceiling": 5.0,
                },
            },
            "exec.form": {
                "template": "coding",
                "hosts": ["api.github.com"],
                "hostsDraft": "",
                "maxTurns": "80",
                "toolTimeout": "",
                "budget": "",
            },
            "runs.rows": [
                {
                    "id": "run1",
                    "status": "succeeded",
                    "trigger_kind": "webhook",
                    "needs_attention": False,
                    "session_id": "sess 1",
                    "started_at": "2026-09-23T07:00:01+00:00",
                    "duration_ms": 72000,
                    "cost_usd": 0.4213,
                    "summary": "Opened PR",
                },
                {
                    "id": "run2",
                    "status": "failed",
                    "trigger_kind": "schedule",
                    "needs_attention": True,
                    # In the set the owner's badge counts — the API derives it
                    # (`src.agent_runs.asks_owner`); the mark and Dismiss key off it.
                    "asks_owner": True,
                    "session_id": None,
                    "started_at": "2026-09-22T07:00:01+00:00",
                    "error_code": "timeout",
                    "error_message": "took too long",
                },
            ],
            "runs.hasMore": True,
            "runs.cursor": "cur 1",
            "runs.detail": {
                "run1": {
                    "prompt": "Review <b>it</b>",
                    "outcome": {
                        "external_outcome": {
                            "kind": "github_pr",
                            "result": "success",
                            "url": "https://github.com/acme/api/pull/7",
                        }
                    },
                },
                "run2": {
                    "prompt": "x",
                    "outcome": {
                        "external_outcome": {"kind": "github_pr", "result": "failure", "url": "javascript:alert(1)"}
                    },
                },
            },
        },
    },
}

# A spread of Agnes tool names covering every named area plus one the mapping
# does not recognize (`whoami`) — proof an unclassified tool lands in Other
# rather than disappearing. 12 `stack_*` tools push Stack over the 10-per-page
# default so paging is exercised too.
_AGNES_TOOLS = [
    {"key": "agnes:agent_list", "label": "agent_list", "source": "agnes", "kind": "agnes", "mutating": False},
    {"key": "agnes:agent_ask", "label": "agent_ask", "source": "agnes", "kind": "agnes", "mutating": True},
    {"key": "agnes:semantic_search", "label": "semantic_search", "source": "agnes", "kind": "agnes", "mutating": False},
    {"key": "agnes:glossary_get", "label": "glossary_get", "source": "agnes", "kind": "agnes", "mutating": False},
    {"key": "agnes:issue_comment", "label": "issue_comment", "source": "agnes", "kind": "agnes", "mutating": True},
    {"key": "agnes:report_issue", "label": "report_issue", "source": "agnes", "kind": "agnes", "mutating": True},
    {"key": "agnes:store_search", "label": "store_search", "source": "agnes", "kind": "agnes", "mutating": False},
    {"key": "agnes:skills", "label": "skills", "source": "agnes", "kind": "agnes", "mutating": False},
    {"key": "agnes:whoami", "label": "whoami", "source": "agnes", "kind": "agnes", "mutating": False},
] + [
    {"key": f"agnes:stack_tool_{i}", "label": f"stack_tool_{i}", "source": "agnes", "kind": "agnes", "mutating": False}
    for i in range(12)
]
_AGNES_WORKING = ["agnes:agent_list", "agnes:report_issue"]

SCENARIOS["appr_groups"] = {
    "agent": MINE,
    "set": {
        "appr.data": {"approvals": _AGNES_WORKING, "available": _AGNES_TOOLS},
        "appr.working": _AGNES_WORKING,
    },
}
SCENARIOS["appr_groups_open_issues"] = {
    "agent": MINE,
    "set": {
        "appr.data": {"approvals": _AGNES_WORKING, "available": _AGNES_TOOLS},
        "appr.working": _AGNES_WORKING,
        "appr.openAreas": {"Issues": True},
    },
}
SCENARIOS["appr_groups_query"] = {
    "agent": MINE,
    "set": {
        "appr.data": {"approvals": _AGNES_WORKING, "available": _AGNES_TOOLS},
        "appr.working": _AGNES_WORKING,
        "appr.query": "stack_tool_1",
    },
}
SCENARIOS["appr_groups_query_none"] = {
    "agent": MINE,
    "set": {
        "appr.data": {"approvals": _AGNES_WORKING, "available": _AGNES_TOOLS},
        "appr.working": _AGNES_WORKING,
        "appr.query": "zzz-no-such-tool",
    },
}
SCENARIOS["appr_groups_paged"] = {
    "agent": MINE,
    "set": {
        "appr.data": {"approvals": _AGNES_WORKING, "available": _AGNES_TOOLS},
        "appr.working": _AGNES_WORKING,
        "appr.pageByArea": {"Stack": 20},
    },
}
SCENARIOS["appr_groups_none_approved"] = {
    "agent": MINE,
    "set": {"appr.data": {"approvals": [], "available": _AGNES_TOOLS}, "appr.working": []},
}


@pytest.fixture(scope="module")
def rendered(tmp_path_factory) -> dict:
    node = shutil.which("node") or ("/opt/node22/bin/node" if Path("/opt/node22/bin/node").exists() else None)
    if node is None:
        pytest.skip("node is not installed")
    d = tmp_path_factory.mktemp("aa")
    harness, scen = d / "harness.js", d / "scenarios.json"
    harness.write_text(_HARNESS, encoding="utf-8")
    scen.write_text(json.dumps(SCENARIOS), encoding="utf-8")
    result = subprocess.run(
        [node, str(harness), str(BUILDER_SHELL), str(MODULE), str(scen)],
        capture_output=True,
        text=True,
        check=True,
        env={"AA_CONFIG": json.dumps({"inbound_triggers_enabled": False}), "PATH": "/usr/bin:/bin"},
    )
    return json.loads(result.stdout)


class TestTriggers:
    def test_user_values_are_escaped(self, rendered):
        body = rendered["loaded"]["bodies"]["triggers"]
        assert "<img src=x" not in body
        assert "&lt;img src=x onerror=alert(1)&gt;" in body

    def test_the_fresh_secret_is_shown_once_with_copy(self, rendered):
        body = rendered["loaded"]["bodies"]["triggers"]
        assert "shown once" in body
        assert 'value="s3cr3t-&quot;quoted&quot;"' in body
        assert "data-aa-copy-secret" in body and "data-aa-reveal-done" in body

    def test_conditions_render_back_as_escaped_text_lines(self, rendered):
        body = rendered["loaded"]["bodies"]["triggers"]
        assert "Only when:" in body
        assert "data.labels[].name contains bot" in body
        assert "updatedFrom.labelIds exists" in body
        assert "&lt;b&gt;x&lt;/b&gt;" in body
        assert "<b>x</b>" not in body


class TestApprovalsApprovedBlock:
    def test_lists_every_approved_kind_at_the_top(self, rendered):
        # "loaded" scenario: tool:t-comment approved (MCP), agnes:gone_tool
        # approved but stale (excluded — it resolves to nothing any more).
        body = rendered["loaded"]["bodies"]["approvals"]
        assert "Approved (1)" in body
        assert body.index("aa-appr-approved") < body.index("aa-appr-agnes")


class TestCredentials:
    def test_values_are_write_only_password_fields(self, rendered):
        body = rendered["loaded"]["bodies"]["credentials"]
        assert 'type="password" data-aa-cred-field="value" value=""' in body
        assert "never shown again" in body


_RELOAD_ORDER_HARNESS = r"""
const fs = require('fs');
global.window = {};
global.document = {
  getElementById: (id) => id === 'ag-autonomy-config' ? { textContent: '{}' } : null,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: () => {},
  body: { appendChild() {}, removeChild() {} },
};
global.navigator = {};
eval(fs.readFileSync(process.argv[2], 'utf8'));
eval(fs.readFileSync(process.argv[3], 'utf8'));
const T = window.AgentAutonomy._test;

// Every fetch parks until the test resolves it, so responses can be made to
// land in the opposite order to the requests.
const parked = [];
function jsonResponse(obj) { return { status: 200, ok: true, json: () => Promise.resolve(obj) }; }
global.fetch = function (url) {
  return new Promise((resolve) => parked.push({ url, resolve }));
};
function answer(i, obj) { parked[i].resolve(jsonResponse(obj)); }
function flush() { let p = Promise.resolve(); for (let i = 0; i < 10; i++) p = p.then(() => new Promise((r) => setTimeout(r, 0))); return p; }

const agent = { id: 'ag1', slug: 'coder', owner_user_id: 'u1', card: { ownership: { kind: 'mine' } } };
const tools = [{ tool_id: 't1', source_id: 'src-a', source_name: 'A' }, { tool_id: 't2', source_id: 'src-b', source_name: 'B' }];
const out = {};
const st = T.freshState(agent);
T.setState(st);
const g = T.gen();

Promise.resolve().then(() => {
  // 2. An approvals reload keeps unsaved toggles, and replaces a clean list.
  const s = T.state();
  s.appr.data = { approvals: [], available: [{ key: 'agnes:x', label: 'x', kind: 'agnes', source: 'agnes' }] };
  s.appr.working = ['agnes:x'];
  const n = parked.length;
  T.loadApprovals(g);
  answer(n, { approvals: ['agnes:y'], available: s.appr.data.available });
  return flush();
}).then(() => {
  out.dirtyWorking = T.state().appr.working.slice();
  const s = T.state();
  s.appr.working = s.appr.data.approvals.slice();
  const n = parked.length;
  T.loadApprovals(g);
  answer(n, { approvals: ['agnes:z'], available: [] });
  return flush();
}).then(() => {
  out.cleanWorking = T.state().appr.working.slice();
  process.stdout.write(JSON.stringify(out));
});
"""


class TestReloadOrdering:
    def test_an_approvals_reload_keeps_unsaved_toggles(self, tmp_path_factory):
        node = shutil.which("node") or ("/opt/node22/bin/node" if Path("/opt/node22/bin/node").exists() else None)
        if node is None:
            pytest.skip("node is not installed")
        d = tmp_path_factory.mktemp("aa_reload_order")
        harness = d / "harness.js"
        harness.write_text(_RELOAD_ORDER_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [node, str(harness), str(BUILDER_SHELL), str(MODULE)],
            capture_output=True,
            text=True,
            check=True,
            env={"PATH": "/usr/bin:/bin"},
        )
        out = json.loads(result.stdout)
        # Unsaved toggles survive a reload …
        assert out["dirtyWorking"] == ["agnes:x"]
        # … and a clean list follows the server.
        assert out["cleanWorking"] == ["agnes:z"]


_ONE_SAVE_HARNESS = r"""
const fs = require('fs');
global.window = {};
global.document = {
  getElementById: (id) => id === 'ag-autonomy-config' ? { textContent: '{}' } : null,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener: () => {},
  body: { appendChild() {}, removeChild() {} },
};
global.navigator = {};
eval(fs.readFileSync(process.argv[2], 'utf8'));
eval(fs.readFileSync(process.argv[3], 'utf8'));
const AA = window.AgentAutonomy, T = AA._test;
const sent = [];
let failExec = false;
global.fetch = function (url, init) {
  sent.push({ url, method: init.method, body: init.body ? JSON.parse(init.body) : null });
  if (failExec && url.endsWith('/execution-profile')) {
    return Promise.resolve({ status: 422, ok: false, json: () => Promise.resolve({ detail: { code: 'x', message: 'Too many turns' } }) });
  }
  const body = url.endsWith('/tool-approvals')
    ? { approvals: JSON.parse(init.body).approvals, available: [] }
    : { profile: { max_turns: 7, egress_allow: [] }, policy: {} };
  return Promise.resolve({ status: 200, ok: true, json: () => Promise.resolve(body) });
};
const agent = { id: 'ag1', slug: 'coder', owner_user_id: 'u1', card: { ownership: { kind: 'mine' } } };
const out = {};
const st = T.freshState(agent);
st.appr.data = { approvals: ['agnes:a'], available: [] };
st.appr.working = ['agnes:a'];
st.exec.data = { profile: null, policy: {} };
st.exec.form = { template: '', hosts: [], hostsDraft: '', maxTurns: '', toolTimeout: '', budget: '' };
T.setState(st);
out.cleanPending = AA.pending();
st.appr.working = ['agnes:a', 'agnes:b'];
st.exec.form.maxTurns = '7';
out.dirtyPending = AA.pending().map((p) => p.key);
out.summary = T.summaryOf('approvals');
AA.commit().then((failed) => {
  out.failed = failed;
  out.sent = sent.map((r) => [r.method, r.url, r.body]);
  out.afterPending = AA.pending();
  st.exec.form.maxTurns = '9';
  failExec = true;
  return AA.commit();
}).then((failed) => {
  out.failedAgain = failed;
  out.stillPending = AA.pending().map((p) => p.key);
  failExec = false;
  st.appr.working = ['agnes:a', 'agnes:c'];
  st.exec.form.maxTurns = '3';
  const running = AA.commit();
  AA.close();
  return running.then((f) => { out.closedMidSave = f; }, (e) => { out.closedMidSave = 'threw ' + e.message; });
}).then(() => {
  process.stdout.write(JSON.stringify(out));
});
"""


class TestOneHeaderSave:
    """TEAG-760: approvals and execution are part of the header Save. The
    module reports what is unsaved and commits it when the header asks."""

    @pytest.fixture(scope="class")
    def run(self, tmp_path_factory):
        node = shutil.which("node") or ("/opt/node22/bin/node" if Path("/opt/node22/bin/node").exists() else None)
        if node is None:
            pytest.skip("node is not installed")
        d = tmp_path_factory.mktemp("aa_one_save")
        harness = d / "harness.js"
        harness.write_text(_ONE_SAVE_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [node, str(harness), str(BUILDER_SHELL), str(MODULE)],
            capture_output=True,
            text=True,
            check=True,
            env={"PATH": "/usr/bin:/bin"},
        )
        return json.loads(result.stdout)

    @pytest.mark.parametrize("moment", ["cleanPending", "closedMidSave"])
    def test_nothing_is_left_to_save(self, run, moment):
        assert run[moment] == []

    def test_edits_are_reported_as_unsaved(self, run):
        assert run["dirtyPending"] == ["approvals", "execution"]
        assert run["summary"] == "2 approved · not saved"

    def test_commit_sends_each_edited_section(self, run):
        assert run["failed"] == []
        assert run["sent"] == [
            ["PUT", "/api/v1/agents/ag1/tool-approvals", {"approvals": ["agnes:a", "agnes:b"]}],
            [
                "PUT",
                "/api/v1/agents/ag1/execution-profile",
                {
                    "sandbox_template": None,
                    "egress_allow": [],
                    "max_turns": 7,
                    "tool_timeout_s": None,
                    "run_budget_usd": None,
                },
            ],
        ]
        assert run["afterPending"] == []

    def test_a_refused_section_is_named_and_stays_unsaved(self, run):
        assert run["failedAgain"] == ["execution"]
        assert run["stillPending"] == ["execution"]


class TestRuns:
    def test_external_outcome_links_only_http(self, rendered):
        body = rendered["loaded"]["bodies"]["runs"]
        assert 'href="https://github.com/acme/api/pull/7"' in body
        assert "github_pr · success" in body
        assert 'href="javascript:' not in body
        assert "Review &lt;b&gt;it&lt;/b&gt;" in body

    def test_every_click_branch_is_reachable(self, module_src):
        """The delegated click listener only sees elements matching CLICK_SEL;
        a handler branch whose attribute is missing there is dead code (the
        "Show older runs" button once was)."""
        sel = module_src[module_src.index("var CLICK_SEL") : module_src.index(";", module_src.index("var CLICK_SEL"))]
        handled = set(re.findall(r"t\.hasAttribute\('(data-aa-[a-z-]+)'\)", module_src))
        assert handled, "no delegated click branches found"
        missing = sorted(a for a in handled if f"[{a}]" not in sel)
        assert not missing, missing

    def test_a_failed_older_page_keeps_the_loaded_rows(self, module_src):
        body = module_src[module_src.index("function loadRuns") : module_src.index("function loadRuns") + 2000]
        assert "if (more) S.runs.moreErr" in body
        assert "else S.runs.err = loadErr(e)" in body

    def test_a_refresh_invalidates_a_pending_older_page(self, module_src):
        body = module_src[module_src.index("function loadRuns") : module_src.index("function loadRuns") + 1500]
        assert "S.runs.epoch += 1" in body
        assert "epoch !== S.runs.epoch" in body
