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
        resp = seeded_app["client"].get("/agents", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200, resp.text
        assert "js/agents_autonomy.js" in resp.text
        island = re.search(r'<script type="application/json" id="ag-autonomy-config">(.*?)</script>', resp.text)
        assert island, "config island missing"
        assert json.loads(island.group(1)) == {"inbound_triggers_enabled": False}

    def test_the_island_follows_the_inbound_trigger_flag(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", "1")
        resp = seeded_app["client"].get("/agents", headers=_auth(seeded_app["analyst_token"]))
        island = re.search(r'id="ag-autonomy-config">(.*?)</script>', resp.text)
        assert json.loads(island.group(1)) == {"inbound_triggers_enabled": True}

    def test_the_module_loads_before_the_page_script(self, markup):
        """Sync, like builder_shell.js: the builder renders on boot and
        cfgBodyHtml calls AgentAutonomy directly."""
        tag = markup.index("js/agents_autonomy.js")
        assert "defer" not in markup[tag : markup.index("</script>", tag)]
        assert tag < markup.index("(function () {\n  'use strict';")


class TestHostWiring:
    def test_every_autonomy_section_opens_collapsed(self, markup):
        assert "AgentAutonomy.KEYS.forEach(function (k) { collapsed[k] = true; });" in markup

    def test_open_and_close_follow_the_builder(self, markup):
        assert "AgentAutonomy.open(current()" in markup
        close = re.search(r"function closeBuilder\(opts\) \{(.*?)\n  \}", markup, re.DOTALL)
        assert "AgentAutonomy.close()" in close.group(1)

    def test_sections_sit_between_schedules_and_boundaries(self, markup):
        body = re.search(r"function cfgBodyHtml\(a\) \{(.*?)\n  \}", markup, re.DOTALL).group(1)
        # Boundaries renders through `boundariesSection(no)` so it can also be
        # redrawn alone in place (the daily-limit readout, #3048).
        assert body.index("section('schedules'") < body.index("autonomy +") < body.index("boundariesSection(")
        assert "section('boundaries'" in markup.split("function boundariesSection(no) {", 1)[1][:200]
        assert "autonomy ? 6 + AgentAutonomy.KEYS.length + (spendingRendered ? 1 : 0) : 6" in body

    def test_the_module_calls_the_real_backend_routes(self, module_src):
        for route in ("/triggers", "/tool-approvals", "/credentials/", "/execution-profile", "/runs"):
            assert route in module_src, route
        assert "/rotate-secret" in module_src
        assert "/deliveries?limit=" in module_src
        # Slugs and ids are user-influenced — always URL-encoded into a path.
        assert "encodeURIComponent(a.slug)" in module_src
        assert "encodeURIComponent(a.id)" in module_src

    def test_no_native_dialogs(self, module_src):
        """The design-system guard only walks templates; hold the extracted
        module to the same rule (modal.js's confirmModal)."""
        assert not re.search(r"\b(?:window\.)?(?:alert|confirm|prompt)\(", module_src)
        assert "window.confirmModal" in module_src


class TestDesignTokens:
    def test_page_css_for_the_sections_uses_tokens_only(self, markup):
        style = markup[markup.index("/* ── Autonomy sections") : markup.index("</style>")]
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b", style)
        assert "var(--primary)" not in style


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
    # A builder-made agent narrows its connections (connections_mode
    # 'selected'); a source outside the scope would earn a 409
    # source_not_in_agent_scope on a credential save, so the Credentials
    # section's own "Connections in scope" panel is what an owner uses to
    # widen it — no other builder section edits `connection` scope items.
    "conn_scoped": {
        "agent": MINE,
        "set": {
            "sources": [{"id": "src-lin", "name": "Linear"}, {"id": "src-gh", "name": "GitHub MCP"}],
            "connScope": {"src-lin": 1},
            "cred.rows": [],
        },
    },
    "conn_none": {
        "agent": MINE,
        "set": {"sources": [{"id": "src-gh", "name": "GitHub MCP"}], "connScope": {}, "cred.rows": []},
    },
    "conn_all": {
        # connections_mode='all' — loadSources leaves S.connScope null.
        "agent": MINE,
        "set": {"sources": [{"id": "src-gh", "name": "GitHub MCP"}], "connScope": None, "cred.rows": []},
    },
    "conn_busy": {
        "agent": MINE,
        "set": {
            "sources": [{"id": "src-lin", "name": "Linear"}, {"id": "src-gh", "name": "GitHub MCP"}],
            "connScope": {"src-lin": 1},
            "connBusy": {"src-gh": True},
            "cred.rows": [],
        },
    },
    "conn_err": {
        "agent": MINE,
        "set": {
            "sources": [{"id": "src-lin", "name": "Linear"}],
            "connScope": {},
            "connErr": "Could not update this agent’s connections — try again.",
            "cred.rows": [],
        },
    },
    # Seven sources (over the 5-source filter threshold), already name-sorted
    # the way loadSources leaves them — Bravo and Foxtrot are in scope.
    "conn_many": {
        "agent": MINE,
        "set": {
            "sources": [
                {"id": "src-alpha", "name": "Alpha"},
                {"id": "src-bravo", "name": "Bravo"},
                {"id": "src-charlie", "name": "Charlie"},
                {"id": "src-delta", "name": "Delta"},
                {"id": "src-echo", "name": "Echo"},
                {"id": "src-foxtrot", "name": "Foxtrot"},
                {"id": "src-golf", "name": "Golf"},
            ],
            "connScope": {"src-bravo": 1, "src-foxtrot": 1},
            "cred.rows": [],
        },
    },
    "conn_many_query": {
        "agent": MINE,
        "set": {
            "sources": [
                {"id": "src-alpha", "name": "Alpha"},
                {"id": "src-bravo", "name": "Bravo"},
                {"id": "src-charlie", "name": "Charlie"},
                {"id": "src-delta", "name": "Delta"},
                {"id": "src-echo", "name": "Echo"},
                {"id": "src-foxtrot", "name": "Foxtrot"},
                {"id": "src-golf", "name": "Golf"},
            ],
            "connScope": {"src-bravo": 1, "src-foxtrot": 1},
            "connQuery": "CHA",  # case-insensitive substring — matches only Charlie
            "cred.rows": [],
        },
    },
    "conn_many_query_none": {
        "agent": MINE,
        "set": {
            "sources": [
                {"id": "src-alpha", "name": "Alpha"},
                {"id": "src-bravo", "name": "Bravo"},
                {"id": "src-charlie", "name": "Charlie"},
                {"id": "src-delta", "name": "Delta"},
                {"id": "src-echo", "name": "Echo"},
                {"id": "src-foxtrot", "name": "Foxtrot"},
                {"id": "src-golf", "name": "Golf"},
            ],
            "connScope": {"src-bravo": 1, "src-foxtrot": 1},
            "connQuery": "zzz-no-such-source",
            "cred.rows": [],
        },
    },
    # A busy toggle plus a query set at once — a re-render triggered by the
    # in-flight toggle must not lose the typed filter.
    "conn_many_query_busy": {
        "agent": MINE,
        "set": {
            "sources": [
                {"id": "src-alpha", "name": "Alpha"},
                {"id": "src-bravo", "name": "Bravo"},
                {"id": "src-charlie", "name": "Charlie"},
                {"id": "src-delta", "name": "Delta"},
                {"id": "src-echo", "name": "Echo"},
                {"id": "src-foxtrot", "name": "Foxtrot"},
                {"id": "src-golf", "name": "Golf"},
            ],
            "connScope": {"src-bravo": 1, "src-foxtrot": 1},
            "connQuery": "cha",
            "connBusy": {"src-charlie": True},
            "cred.rows": [],
        },
    },
    # Exactly five sources — at the threshold, so the filter stays hidden.
    "conn_five": {
        "agent": MINE,
        "set": {
            "sources": [
                {"id": "src-a", "name": "Alpha"},
                {"id": "src-b", "name": "Bravo"},
                {"id": "src-c", "name": "Charlie"},
                {"id": "src-d", "name": "Delta"},
                {"id": "src-e", "name": "Echo"},
            ],
            "connScope": {},
            "cred.rows": [],
        },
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


class TestSectionScaffold:
    def test_five_numbered_sections_in_order(self, rendered):
        html = rendered["loading"]["sections"]
        found = re.findall(r'data-sec="([a-z]+)".*?<span class="ag-sec-no">(\d+)</span>', html)
        assert found == [
            ("triggers", "6"),
            ("approvals", "7"),
            ("credentials", "8"),
            ("execution", "9"),
            ("runs", "10"),
        ]
        # Collapsed unless the host says otherwise (the harness host says nothing).
        assert html.count('class="ag-sec collapsed"') == 5

    def test_each_body_has_its_own_refresh_target(self, rendered):
        html = rendered["loading"]["sections"]
        for key in ("triggers", "approvals", "credentials", "execution", "runs"):
            assert f'data-aa-body="{key}"' in html

    def test_a_shared_agent_gets_none_of_them(self, rendered):
        assert rendered["shared"]["applies"] is False
        assert rendered["shared"]["sections"] == ""

    def test_loading_state_is_named(self, rendered):
        assert all(v == "…" for v in rendered["loading"]["summaries"].values())


class TestErrors:
    def test_501_is_one_friendly_postgres_notice(self, rendered):
        bodies = rendered["pg"]["bodies"]
        for key, body in bodies.items():
            assert "needs the Postgres app-state backend" in body, key
            assert "ag-note--err" not in body, key
        assert set(rendered["pg"]["summaries"].values()) == {"Needs Postgres"}

    def test_error_classification(self, rendered):
        e = rendered["errors"]
        assert e["pg"] == "pg"
        assert e["disabled"] == "disabled"
        assert "connection scope" in e["scope"]
        # The builder's Capabilities section holds plugins and skills only —
        # pointing there sent the owner to a place that cannot fix it.
        assert "Capabilities" not in e["scope"]
        assert e["template"].endswith(": line 1")
        # An unmapped code falls back to the server's own message.
        assert e["unknown"] == "max_turns 99 exceeds 50"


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

    def test_fire_url_copy_rotate_deliveries_toggle_delete(self, rendered):
        body = rendered["loaded"]["bodies"]["triggers"]
        assert 'data-aa-copy-url="https://agnes.example.com/api/v1/triggers/tr1/fire"' in body
        for attr in ("data-aa-trig-rotate", "data-aa-trig-deliv", "data-aa-trig-toggle", "data-aa-trig-del"):
            assert f'{attr}="tr1"' in body

    def test_the_form_hints_the_template_variables(self, rendered):
        body = rendered["loaded"]["bodies"]["triggers"]
        for var in ("{{ payload... }}", "{{ event }}", "{{ delivery_id }}"):
            assert var in body
        for verifier in ("agnes", "github", "linear"):
            assert f'<option value="{verifier}"' in body

    def test_conditions_render_back_as_escaped_text_lines(self, rendered):
        body = rendered["loaded"]["bodies"]["triggers"]
        assert "Only when:" in body
        assert "data.labels[].name contains bot" in body
        assert "updatedFrom.labelIds exists" in body
        assert "&lt;b&gt;x&lt;/b&gt;" in body
        assert "<b>x</b>" not in body

    def test_the_form_takes_one_condition_per_line(self, rendered):
        body = rendered["loaded"]["bodies"]["triggers"]
        assert 'data-aa-trig-field="when"' in body
        assert "Run only when" in body
        assert "one condition per line" in body

    def test_conditions_are_sent_as_non_empty_lines(self, module_src):
        assert "payload_filter = conditions" in module_src
        assert "whenLines(f.when)" in module_src

    def test_the_inbound_flag_notice(self, rendered):
        assert "data-aa-inbound-off" in rendered["loaded"]["bodies"]["triggers"]
        assert "agents.inbound_triggers.enabled" in rendered["loaded"]["bodies"]["triggers"]


class TestApprovals:
    def test_grouped_by_source_with_a_source_wide_toggle(self, rendered):
        body = rendered["loaded"]["bodies"]["approvals"]
        assert body.index("Linear") < body.index("Agnes tools")
        assert 'data-aa-appr="source:src-lin"' in body
        # Agnes tools have no source id — no source-wide key for them.
        assert "source:agnes" not in body

    def test_mutating_is_flagged_with_the_allow_mutating_caveat(self, rendered):
        body = rendered["loaded"]["bodies"]["approvals"]
        assert ">mutating</span>" in body
        assert "allow_mutating" in body

    def test_toggle_state_and_stale_keys(self, rendered):
        body = rendered["loaded"]["bodies"]["approvals"]
        assert re.search(r'class="ag-tglbtn on" data-aa-appr="tool:t-comment"', body)
        assert re.search(r'class="ag-tglbtn" data-aa-appr="tool:t-read"', body)
        assert "1 earlier approval is for tools this agent can no longer reach" in body
        # Unchanged working copy = nothing to save.
        assert re.search(r"data-aa-appr-save disabled", body)


class TestApprovalsAgnesToolsGrouping:
    """The ~80-Agnes-tool part of Unattended approvals, reworked from one
    flat list into named, collapsible, paged areas (variant A + B search)."""

    def test_unknown_tool_lands_in_other(self, rendered):
        body = rendered["appr_groups"]["bodies"]["approvals"]
        assert 'data-aa-appr-area="Other"' in body
        assert "whoami" in body

    def test_group_meta_shows_tool_and_approved_counts(self, rendered):
        body = rendered["appr_groups"]["bodies"]["approvals"]
        # Agents: agent_list (approved) + agent_ask (not).
        assert "2 tools · 1 approved" in body
        # Stack: 12 tools, none approved — no "· N approved" suffix.
        assert "12 tools</span>" in body

    def test_groups_are_collapsed_by_default(self, rendered):
        body = rendered["appr_groups"]["bodies"]["approvals"]
        assert re.search(
            r'<details class="aa-appr-group" data-aa-ctx="area:Agents">\s*<summary data-aa-appr-area="Agents"', body
        )

    def test_open_area_state_is_per_area_and_survives_rerender(self, rendered):
        body = rendered["appr_groups_open_issues"]["bodies"]["approvals"]
        assert re.search(
            r'<details class="aa-appr-group" data-aa-ctx="area:Issues" open>\s*<summary data-aa-appr-area="Issues"',
            body,
        )
        # Agents was not opened — stays collapsed.
        assert re.search(
            r'<details class="aa-appr-group" data-aa-ctx="area:Agents">\s*<summary data-aa-appr-area="Agents"', body
        )

    def test_toggle_is_wired_through_the_delegated_click_selector(self, module_src):
        sel = module_src[module_src.index("var CLICK_SEL") : module_src.index(";", module_src.index("var CLICK_SEL"))]
        assert "[data-aa-appr-area]" in sel
        assert "[data-aa-appr-more]" in sel


class TestApprovalsApprovedBlock:
    def test_lists_every_approved_kind_at_the_top(self, rendered):
        # "loaded" scenario: tool:t-comment approved (MCP), agnes:gone_tool
        # approved but stale (excluded — it resolves to nothing any more).
        body = rendered["loaded"]["bodies"]["approvals"]
        assert "Approved (1)" in body
        assert body.index("aa-appr-approved") < body.index("aa-appr-agnes")

    def test_agnes_approvals_appear_in_the_block_too(self, rendered):
        body = rendered["appr_groups"]["bodies"]["approvals"]
        assert "Approved (2)" in body
        assert "agent_list" in body and "report_issue" in body

    def test_nothing_approved_renders_no_block(self, rendered):
        body = rendered["appr_groups_none_approved"]["bodies"]["approvals"]
        assert "aa-appr-approved" not in body


class TestApprovalsSearch:
    def test_query_filters_to_matching_groups_and_opens_them(self, rendered):
        body = rendered["appr_groups_query"]["bodies"]["approvals"]
        # "stack_tool_1" matches stack_tool_1, stack_tool_10, stack_tool_11.
        assert "stack_tool_1<" in body
        assert "stack_tool_10" in body and "stack_tool_11" in body
        assert "stack_tool_2" not in body
        # Non-matching groups vanish entirely rather than showing empty.
        assert 'data-aa-appr-area="Agents"' not in body
        assert re.search(
            r'<details class="aa-appr-group" data-aa-ctx="area:Stack" open>\s*<summary data-aa-appr-area="Stack"', body
        )
        # Search results are never paged.
        assert "Show more" not in body

    def test_no_matches_says_so(self, rendered):
        body = rendered["appr_groups_query_none"]["bodies"]["approvals"]
        assert "Nothing matches" in body

    def test_search_box_is_present_only_when_there_are_agnes_tools(self, rendered):
        assert "data-aa-appr-query" in rendered["appr_groups"]["bodies"]["approvals"]
        # "conn_scoped" has no agnes-kind items in `available` at all.
        assert "data-aa-appr-query" not in rendered["conn_scoped"]["bodies"]["approvals"]

    def test_typing_refreshes_through_a_focus_preserving_helper(self, module_src):
        assert "refreshApprovalsSearch" in module_src
        fn = module_src[
            module_src.index("function refreshApprovalsSearch") : module_src.index("function refreshApprovalsSearch")
            + 700
        ]
        assert "el2.setSelectionRange(pos, pos)" in fn


class TestApprovalsPaging:
    def test_a_group_over_the_page_size_shows_ten_and_a_counter(self, rendered):
        body = rendered["appr_groups"]["bodies"]["approvals"]
        assert "Show more (2 left)" in body
        assert "stack_tool_9" in body
        assert "stack_tool_10" not in body

    def test_show_more_reveals_the_rest(self, rendered):
        body = rendered["appr_groups_paged"]["bodies"]["approvals"]
        assert "stack_tool_11" in body
        assert "Show more" not in body


class TestApprovalsSavePayloadUnchanged:
    def test_save_still_sends_the_working_list_verbatim(self, module_src):
        assert "body: { approvals: p.working.slice() }" in module_src


class TestCredentials:
    def test_list_shows_kind_repos_and_updated(self, rendered):
        body = rendered["loaded"]["bodies"]["credentials"]
        assert "Git host" in body and "acme/api" in body
        assert "Updated 2026-09-22 10:00 UTC by you" in body
        assert 'data-aa-cred-replace="git:github.com"' in body
        assert 'data-aa-cred-del="git:github.com"' in body

    def test_values_are_write_only_password_fields(self, rendered):
        body = rendered["loaded"]["bodies"]["credentials"]
        assert 'type="password" data-aa-cred-field="value" value=""' in body
        assert "never shown again" in body

    def test_mcp_sources_offered_from_the_reachable_list(self, rendered):
        body = rendered["loaded"]["bodies"]["credentials"]
        assert '<option value="src-lin">Linear</option>' in body
        assert '<option value="src-gh">GitHub MCP</option>' in body
        # The list is derived from the passthrough tool listing — say so.
        assert "Only sources with at least one tool you can use are listed." in body
        assert "outside this agent" not in body

    def test_sources_outside_the_connection_scope_are_not_offered(self, rendered):
        body = rendered["conn_scoped"]["bodies"]["credentials"]
        assert '<option value="src-lin">Linear</option>' in body
        # The credential picker's <select> still excludes it — the fix is the
        # "Connections in scope" panel below (TestConnections), not widening
        # this dropdown.
        assert '<option value="src-gh">GitHub MCP</option>' not in body
        assert "1 more is outside this agent’s connection scope" in body
        assert "under “Connections in scope” above" in body

    def test_no_source_in_scope_says_why_the_picker_is_empty(self, rendered):
        body = rendered["conn_none"]["bodies"]["credentials"]
        assert 'data-aa-cred-field="source"' not in body
        assert "1 more is outside this agent’s connection scope" in body


class TestConnections:
    """The "Connections in scope" panel — the fix for the bug this task is
    about: a `connections_mode='selected'` agent had no UI to grant it an
    MCP source, only `agnes agent scope set`. Lives inside Credentials (see
    the module comment above `connectionsPanelHtml`)."""

    def test_in_scope_source_shows_as_in_scope(self, rendered):
        body = rendered["conn_scoped"]["bodies"]["credentials"]
        assert "data-aa-conn-panel" in body
        assert re.search(r'class="ag-tglbtn on" data-aa-conn-toggle="src-lin" data-aa-conn-add="0"', body)
        assert "✓ In scope" in body

    def test_out_of_scope_source_offers_add(self, rendered):
        body = rendered["conn_scoped"]["bodies"]["credentials"]
        assert re.search(r'class="ag-tglbtn" data-aa-conn-toggle="src-gh" data-aa-conn-add="1"', body)
        assert "+ Add to scope" in body

    def test_mode_all_shows_no_toggles(self, rendered):
        body = rendered["conn_all"]["bodies"]["credentials"]
        assert "data-aa-conn-toggle" not in body
        assert "connection scope is “all”" in body

    def test_a_pending_toggle_is_disabled_and_says_saving(self, rendered):
        body = rendered["conn_busy"]["bodies"]["credentials"]
        assert re.search(r'data-aa-conn-toggle="src-gh"[^>]*disabled', body)
        assert "Saving…" in body

    def test_a_failed_toggle_shows_its_error(self, rendered):
        body = rendered["conn_err"]["bodies"]["credentials"]
        assert 'data-aa-err="connections"' in body
        assert "Could not update this agent’s connections" in body

    def test_toggle_is_in_the_delegated_click_selector(self, module_src):
        sel = module_src[module_src.index("var CLICK_SEL") : module_src.index(";", module_src.index("var CLICK_SEL"))]
        assert "[data-aa-conn-toggle]" in sel

    def test_toggle_reads_current_scope_before_writing_it_back(self, module_src):
        """The PUT replaces the WHOLE scope — this must read the agent's own
        current scope fresh and only touch the one connection item, never
        clobber plugins/tables/data packages/collections/memory domains/slack
        channel bindings already granted."""
        fn = module_src[module_src.index("function toggleConnection") : module_src.index("function saveNewCredential")]
        assert "api(idUrl(st.agent, ''))" in fn  # fresh GET of the agent, not the cached S.connScope
        assert "SCOPE_ITEM_TYPES.indexOf(it.item_type) >= 0" in fn
        assert "api(idUrl(st.agent, '/scope'), { method: 'PUT'" in fn
        # audience_class is never sent — omitting it is what preserves a pin.
        assert "audience_class" not in fn

    def test_edits_are_serialized_through_a_per_agent_queue(self, module_src):
        """Two toggles fired before the first's PUT resolves must not both
        read the pre-edit scope — the second has to wait for the first's
        write, or it silently drops it (the last PUT wins)."""
        fn = module_src[module_src.index("function toggleConnection") : module_src.index("function saveNewCredential")]
        assert "st.connQueue = (st.connQueue || Promise.resolve()).then(run, run)" in fn

    def test_toggle_refreshes_credentials_and_approvals_on_success(self, module_src):
        fn = module_src[module_src.index("function toggleConnection") : module_src.index("function saveNewCredential")]
        assert "Promise.all([loadSources(g), loadApprovals(g)])" in fn

    def test_toggle_is_a_noop_in_all_mode(self, module_src):
        fn = module_src[module_src.index("function toggleConnection") : module_src.index("function saveNewCredential")]
        assert "if (!S || S.connScope === null) return;" in fn


class TestConnectionsFilter:
    """The name filter added to "Connections in scope" — in-scope sources
    always first, a filter row only past the noise threshold, and the
    typed query surviving whatever re-render a toggle triggers."""

    def test_in_scope_sources_come_first_each_block_sorted_by_name(self, rendered):
        body = rendered["conn_many"]["bodies"]["credentials"]
        # In scope: Bravo, Foxtrot (name order). Then out of scope, name order.
        order = ["Bravo", "Foxtrot", "Alpha", "Charlie", "Delta", "Echo", "Golf"]
        positions = [body.index(">" + name + "<") for name in order]
        assert positions == sorted(positions)

    def test_filter_hidden_at_or_below_the_threshold(self, rendered):
        body = rendered["conn_five"]["bodies"]["credentials"]
        assert "data-aa-conn-query" not in body

    def test_filter_shown_above_the_threshold_with_a_count(self, rendered):
        body = rendered["conn_many"]["bodies"]["credentials"]
        assert "data-aa-conn-query" in body
        assert "7 of 7" in body

    def _conn_panel(self, body: str) -> str:
        """The "Connections in scope" panel's own markup, so an assertion
        here cannot be satisfied by an unrelated source name that also
        happens to appear further down in the credential picker's <select>."""
        start = body.index("data-aa-conn-panel")
        end = body.index('<div class="ag-rows" data-aa-cred-rows>', start)
        return body[start:end]

    def test_query_narrows_every_block_and_updates_the_count(self, rendered):
        body = rendered["conn_many_query"]["bodies"]["credentials"]
        panel = self._conn_panel(body)
        assert "1 of 7" in panel
        assert ">Charlie<" in panel
        for other in ("Alpha", "Bravo", "Delta", "Echo", "Foxtrot", "Golf"):
            assert f">{other}<" not in panel

    def test_query_filters_in_scope_rows_too(self, rendered):
        # "Bravo" and "Foxtrot" are in scope but the query "CHA" matches
        # neither — the filter narrows everything, not just the "rest" list.
        # (Both names can legitimately still appear further down the same
        # Credentials body, in the unrelated "Add a credential" source
        # picker — this only asserts about the "Connections in scope" panel.)
        body = rendered["conn_many_query"]["bodies"]["credentials"]
        panel = self._conn_panel(body)
        assert 'data-aa-conn-toggle="src-bravo"' not in panel
        assert 'data-aa-conn-toggle="src-foxtrot"' not in panel

    def test_no_match_says_so(self, rendered):
        body = rendered["conn_many_query_none"]["bodies"]["credentials"]
        assert "Nothing matches “zzz-no-such-source”" in body
        assert "data-aa-conn-toggle" not in body

    def test_query_survives_a_toggle_in_flight(self, rendered):
        """A toggle re-renders Credentials (busy state, then the reload) —
        the typed filter must still be applied and visible afterwards."""
        body = rendered["conn_many_query_busy"]["bodies"]["credentials"]
        assert "1 of 7" in body
        assert ">Charlie<" in body
        assert 'value="cha"' in body

    def test_filter_is_wired_to_a_focus_preserving_input_handler(self, module_src):
        assert (
            "if (el.hasAttribute('data-aa-conn-query')) { S.connQuery = el.value; refreshConnQuery(); return; }"
            in module_src
        )
        fn = module_src[
            module_src.index("function refreshConnQuery") : module_src.index("function refreshConnQuery") + 700
        ]
        assert "el2.setSelectionRange(pos, pos)" in fn

    def test_filter_row_reuses_the_builder_search_pattern(self, module_src):
        fn = module_src[module_src.index("function connectionsPanelHtml") : module_src.index("function credKey")]
        assert 'class="ag-toolbar' in fn
        assert 'class="ag-search"' in fn
        # No dedicated CSS of its own — it reuses the approvals search's
        # margin utility rather than duplicating it.
        assert "aa-appr-search" in fn


# ─── behavioral: two rapid connection toggles must not race ──────────────────

_CONN_RACE_HARNESS = r"""
const fs = require('fs');
const listeners = {};
global.window = {};
global.document = {
  getElementById: (id) => id === 'ag-autonomy-config' ? { textContent: '{}' } : null,
  querySelector: () => null,
  addEventListener: (t, fn) => { listeners[t] = fn; },
  body: { appendChild() {}, removeChild() {} },
};
global.navigator = {};
eval(fs.readFileSync(process.argv[2], 'utf8'));
eval(fs.readFileSync(process.argv[3], 'utf8'));
const AA = window.AgentAutonomy, T = AA._test;

// A fake backend: GET the agent returns whatever the last PUT /scope wrote
// (starting from one pre-existing, unrelated item); PUT /scope records the
// body and becomes the new truth. Both resolve as plain, already-settled
// promises — the race this guards against is a same-tick ordering bug, not
// a slow-network one, so the mock must not need real I/O timing to expose it.
let scope = [{ item_type: 'table', item_id: 'existing-table' }];
const putBodies = [];
function jsonResponse(obj) { return { status: 200, ok: true, json: () => Promise.resolve(obj) }; }
global.fetch = function (url, init) {
  init = init || {};
  const method = init.method || 'GET';
  if (method === 'PUT' && /\/scope$/.test(url)) {
    const body = JSON.parse(init.body);
    putBodies.push(body.items);
    scope = body.items.slice();
    return Promise.resolve(jsonResponse({ items: body.items }));
  }
  if (/\/tool-approvals$/.test(url)) return Promise.resolve(jsonResponse({ approvals: [], available: [] }));
  if (/\/passthrough\/tools$/.test(url)) return Promise.resolve(jsonResponse([]));
  // GET /api/v1/agents/{id}
  return Promise.resolve(jsonResponse({ id: 'ag1', slug: 'coder', connections_mode: 'selected', scope: scope.slice() }));
};

const agent = { id: 'ag1', slug: 'coder', owner_user_id: 'u1', card: { ownership: { kind: 'mine' } } };
const st = T.freshState(agent);
st.sources = [{ id: 'src-a', name: 'A' }, { id: 'src-b', name: 'B' }];
st.connScope = {};
T.setState(st);

function toggleTarget(sourceId) {
  const attrs = { 'data-aa-conn-toggle': sourceId, 'data-aa-conn-add': '1' };
  const el = {
    disabled: false,
    getAttribute: (n) => attrs[n],
    hasAttribute: (n) => Object.prototype.hasOwnProperty.call(attrs, n),
  };
  el.closest = () => el;
  return el;
}

// Fired back to back, in the SAME synchronous tick — before either's GET
// (let alone PUT) has had a chance to resolve. Without per-agent
// serialization both would read the pre-edit scope and B's PUT would land
// last, silently dropping A.
listeners.click({ target: toggleTarget('src-a'), preventDefault() {} });
listeners.click({ target: toggleTarget('src-b'), preventDefault() {} });

function flush(n) {
  let p = Promise.resolve();
  for (let i = 0; i < n; i++) p = p.then(() => new Promise((r) => setTimeout(r, 0)));
  return p;
}

flush(30).then(() => {
  process.stdout.write(JSON.stringify({ putBodies: putBodies }));
});
"""


class TestConnectionEditRace:
    def test_two_rapid_toggles_both_land(self, tmp_path_factory):
        node = shutil.which("node") or ("/opt/node22/bin/node" if Path("/opt/node22/bin/node").exists() else None)
        if node is None:
            pytest.skip("node is not installed")
        d = tmp_path_factory.mktemp("aa_conn_race")
        harness = d / "harness.js"
        harness.write_text(_CONN_RACE_HARNESS, encoding="utf-8")
        result = subprocess.run(
            [node, str(harness), str(BUILDER_SHELL), str(MODULE)],
            capture_output=True,
            text=True,
            check=True,
            env={"PATH": "/usr/bin:/bin"},
        )
        out = json.loads(result.stdout)
        put_bodies = out["putBodies"]
        assert len(put_bodies) == 2
        ids = lambda items: {i["item_id"] for i in items if i["item_type"] == "connection"}
        assert ids(put_bodies[0]) == {"src-a"}
        # The second PUT — B's — must still carry A's connection: it was only
        # supposed to read the scope AFTER A's write landed.
        assert ids(put_bodies[1]) == {"src-a", "src-b"}
        # Neither PUT drops the pre-existing, unrelated item.
        for items in put_bodies:
            assert {"item_type": "table", "item_id": "existing-table"} in items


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

// 1. Two source reloads in flight; the OLDER one (scope = A only) answers last.
T.loadSources(g);   // fetches 0 (agent), 1 (tools)
T.loadSources(g);   // fetches 2 (agent), 3 (tools)
const agentReq = parked.map((p, i) => [p.url, i]).filter(([u]) => !/passthrough/.test(u)).map(([, i]) => i);
const toolReq = parked.map((p, i) => [p.url, i]).filter(([u]) => /passthrough/.test(u)).map(([, i]) => i);
answer(agentReq[1], { connections_mode: 'selected', scope: [{ item_type: 'connection', item_id: 'src-a' }, { item_type: 'connection', item_id: 'src-b' }] });
answer(toolReq[1], tools);
flush().then(() => {
  answer(agentReq[0], { connections_mode: 'selected', scope: [{ item_type: 'connection', item_id: 'src-a' }] });
  answer(toolReq[0], tools);
  return flush();
}).then(() => {
  out.connScope = Object.keys(T.state().connScope || {}).sort();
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
    """The reloads a connection edit triggers must not let a stale response
    win, nor wipe approval toggles the owner has not saved."""

    def test_stale_source_reload_and_unsaved_approvals(self, tmp_path_factory):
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
        # The newer reload (A and B in scope) stands; the older one landing
        # last is ignored.
        assert out["connScope"] == ["src-a", "src-b"]
        # Unsaved toggles survive a reload …
        assert out["dirtyWorking"] == ["agnes:x"]
        # … and a clean list follows the server.
        assert out["cleanWorking"] == ["agnes:z"]


class TestExecution:
    def test_template_select_from_the_allowlist_and_ceilings(self, rendered):
        body = rendered["loaded"]["bodies"]["execution"]
        assert '<option value="coding" selected>coding</option>' in body
        assert "at most 50" in body and "at most 600 seconds" in body and "at most 5 USD" in body
        assert "<code>*.github.com</code>" in body
        assert "api.github.com" in body

    def test_the_tool_timeout_says_what_each_engine_enforces(self, rendered):
        body = rendered["loaded"]["bodies"]["execution"]
        assert "Per tool call on the kai engine; a per-turn allowance on the native runner." in body

    def test_a_clamped_value_is_disclosed(self, rendered):
        body = rendered["loaded"]["bodies"]["execution"]
        assert "tightened the bounds" in body and "max turns → 50" in body
        assert "data-aa-exec-clear" in body
        assert rendered["loaded"]["summaries"]["execution"] == "Customized"


class TestRuns:
    def test_status_trigger_cost_duration_and_transcript_link(self, rendered):
        body = rendered["loaded"]["bodies"]["runs"]
        assert ">succeeded</span>" in body and ">webhook</span>" in body
        assert "$0.42" in body and "1m 12s" in body
        assert 'href="/chat?session=sess%201"' in body
        assert "needs you" in body and "timeout: took too long" in body
        assert 'data-aa-run-dismiss="run2"' in body, "a run asking the owner can be dismissed here"
        assert 'data-aa-run-dismiss="run1"' not in body

    def test_external_outcome_links_only_http(self, rendered):
        body = rendered["loaded"]["bodies"]["runs"]
        assert 'href="https://github.com/acme/api/pull/7"' in body
        assert "github_pr · success" in body
        assert 'href="javascript:' not in body
        assert "Review &lt;b&gt;it&lt;/b&gt;" in body

    def test_older_runs_can_be_paged_in(self, rendered, module_src):
        body = rendered["loaded"]["bodies"]["runs"]
        assert "data-aa-runs-more" in body and "Show older runs" in body
        # The keyset cursor from the previous page is sent, URL-encoded.
        assert "'&cursor=' + encodeURIComponent(S.runs.cursor)" in module_src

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

    def test_summary_counts_attention(self, rendered):
        assert rendered["loaded"]["summaries"]["runs"] == "1 needs you"
