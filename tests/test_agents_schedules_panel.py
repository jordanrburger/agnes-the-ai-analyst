"""The builder's Schedules panel (agent-schedules UI, fast follow to #1404).

Template-level guards in the style of `test_agents_preview_is_not_a_chat.py`:
the panel is fetch-driven client JS, so what a test can pin is the markup and
JS the page ships — the API behavior itself is covered end-to-end in
`tests/test_agent_schedules_api.py` and is deliberately NOT re-tested here.

What must hold:

- the panel exists as a numbered builder section wired to the owner CRUD
  routes (`/api/v1/agents/{slug}/schedules`);
- `backlogged` gets a DISTINCT warning treatment — it is the one status that
  means "no worker is claiming agent_response jobs", which an owner must
  notice rather than skim past as just another grey label;
- the create form says a new schedule does not fire immediately (the cadence
  anchors at creation) and names the schedule grammar including the `cron `
  prefix footgun — both straight from the design doc;
- every server error code the API can return has an owner-readable message;
- user-authored values (names, cadences, prompts, skill names) are escaped
  before landing in innerHTML.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html"


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def builder_css() -> str:
    """The builder workspace's rules. The schedules panel is a section BODY
    inside that workspace, so its status accents travelled with the shell when
    it was extracted out of the page's inline <style>."""
    return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "builder.css").read_text(
        encoding="utf-8"
    )


_SCHED_FUNCTIONS = (
    "loadSchedules",
    "schedUrl",
    "schedFetch",
    "withOutcome",
    "toggleSchedule",
    "deleteSchedule",
    "createSchedule",
)

_SCHED_STATE = ("schedules", "schedulesErr", "schedGen", "schedRunsAvailable", "schedForm")

_SCHED_PRELUDE = r"""
let pending = [], toasts = [], schedErrs = [];
global.fetch = (url, opts) => new Promise((resolve, reject) => pending.push({ url, opts, resolve, reject }));
global.window = { confirm: () => true, appToast: (t) => toasts.push(t.msg) };
global.document = { querySelector: () => null };
console.error = () => {};
function cardOf(a) { return { ownership: { kind: 'mine' } }; }
function refreshSchedulesRows() {}
function renderBuilder() {}
function blankSchedForm() { return { name: '', schedule: '', prompt: '', enabled: true, busy: false }; }
function setSchedErr(msg) { schedErrs.push(msg); }
function schedErrorMessage(d) { return (d && d.message) || 'failed'; }
"""

_SCHED_SCENARIOS = r"""
const A = { slug: 'agent-a' }, B = { slug: 'agent-b' };
const resp = (status, body) => ({ ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) });
const flush = () => new Promise((r) => setImmediate(r));
const ids = () => (Array.isArray(schedules) ? schedules.map((s) => s.id) : null);
const form = () => ({ name: 'n', schedule: 'every 30m', prompt: 'p', enabled: true, busy: false });
function reset() { schedules = null; schedulesErr = null; schedForm = null; pending = []; toasts = []; schedErrs = []; }
async function loaded(agent, rows) { loadSchedules(agent); pending[pending.length - 1].resolve(resp(200, { data: rows })); await flush(); }
async function twoLoads() {
  loadSchedules(A);
  loadSchedules(B);
  pending[1].resolve(resp(200, { data: [{ id: 'b1' }] }));
  await flush();
}
const out = {};
(async () => {
  reset();
  loadSchedules({ slug: 'a b' });
  out.url = pending[0].url;

  reset();
  await twoLoads();
  pending[0].resolve(resp(200, { data: [{ id: 'a1' }] }));
  await flush();
  out.latest_wins = { ids: ids(), err: schedulesErr };

  reset();
  await twoLoads();
  pending[0].resolve(resp(403, {}));
  await flush();
  out.stale_403 = { ids: ids(), err: schedulesErr };

  reset();
  let lateJson;
  loadSchedules(A);
  pending[0].resolve({ ok: true, status: 200, json: () => new Promise((r) => { lateJson = r; }) });
  await flush();
  loadSchedules(B);
  pending[1].resolve(resp(200, { data: [{ id: 'b1' }] }));
  await flush();
  lateJson({ data: [{ id: 'a1' }] });
  await flush();
  out.stale_json = { ids: ids(), err: schedulesErr };

  reset();
  await twoLoads();
  pending[0].reject(new Error('network down'));
  await flush();
  out.stale_reject = { ids: ids(), err: schedulesErr };

  reset();
  await loaded(A, [{ id: 's1', enabled: true }]);
  toggleSchedule(A, 's1', {});
  pending[1].resolve(resp(200, { id: 's1', enabled: false }));
  await flush();
  out.toggle_control = { rows: schedules, toasts };

  reset();
  await loaded(A, [{ id: 's1', enabled: true }]);
  toggleSchedule(A, 's1', {});
  loadSchedules(B);
  pending[1].resolve(resp(200, { id: 's1', enabled: false }));
  await flush();
  pending[2].resolve(resp(200, { data: [{ id: 'b1' }] }));
  await flush();
  out.toggle_after_reset = { rows: schedules, toasts };

  reset();
  await loaded(A, [{ id: 's1' }]);
  deleteSchedule(A, 's1');
  pending[1].resolve(resp(204, null));
  await flush();
  out.delete_control = { rows: schedules, toasts };

  reset();
  await loaded(A, [{ id: 's1' }]);
  deleteSchedule(A, 's1');
  loadSchedules(B);
  pending[1].resolve(resp(204, null));
  await flush();
  pending[2].resolve(resp(200, { data: [{ id: 'b1' }] }));
  await flush();
  out.delete_after_reset = { rows: schedules, toasts };

  reset();
  await loaded(A, [{ id: 'a1' }]);
  schedForm = form();
  createSchedule(A, {});
  loadSchedules(B);
  pending[2].resolve(resp(200, { data: [{ id: 'b1' }] }));
  await flush();
  pending[1].resolve(resp(201, { id: 'a2' }));
  await flush();
  out.create_stale_ok = { ids: ids(), sched_errs: schedErrs };

  reset();
  await loaded(A, [{ id: 'a1' }]);
  schedForm = form();
  createSchedule(A, {});
  loadSchedules(B);
  pending[2].resolve(resp(200, { data: [{ id: 'b1' }] }));
  await flush();
  pending[1].resolve(resp(400, { detail: { message: 'boom' } }));
  await flush();
  out.create_stale_err = { ids: ids(), sched_errs: schedErrs };

  reset();
  loadSchedules(A);
  schedForm = form();
  createSchedule(A, {});
  pending[0].resolve(resp(200, { data: [{ id: 'a1' }] }));
  await flush();
  pending[1].resolve(resp(201, { id: 'a2' }));
  await flush();
  out.create_keeps_inflight_load = { ids: ids(), sched_errs: schedErrs };

  process.stdout.write(JSON.stringify(out));
})();
"""


def _sched_harness(markup: str) -> str:
    state = []
    for name in _SCHED_STATE:
        decl = re.search(r"^  var " + name + r" = [^;\n]*;", markup, re.MULTILINE)
        assert decl, f"module-scope `var {name}` not found"
        state.append(decl.group(0))
    funcs = []
    for name in _SCHED_FUNCTIONS:
        fn = re.search(r"^  function " + name + r"\(.*?\n  \}\n", markup, re.DOTALL | re.MULTILINE)
        assert fn, f"{name} not found"
        funcs.append(fn.group(0))
    return "\n".join([_SCHED_PRELUDE, *state, *funcs, _SCHED_SCENARIOS])


@pytest.fixture(scope="module")
def schedules_run(markup, tmp_path_factory) -> dict:
    node = shutil.which("node") or ("/opt/node22/bin/node" if Path("/opt/node22/bin/node").exists() else None)
    if node is None:
        pytest.skip("node is not installed")
    harness = tmp_path_factory.mktemp("sched") / "harness.js"
    harness.write_text(_sched_harness(markup), encoding="utf-8")
    result = subprocess.run([node, str(harness)], capture_output=True, text=True, check=True, timeout=60)
    return json.loads(result.stdout)


class TestPanelExists:
    def test_schedules_is_a_builder_section(self, markup):
        assert re.search(r"section\('schedules',\s*\d+,\s*'Schedules'", markup)

    def test_crud_rides_the_agent_schedules_api(self, schedules_run):
        assert schedules_run["url"] == "/api/v1/agents/a%20b/schedules"

    def test_disabled_instance_is_named_not_generic(self, markup):
        """The 403 {"kind": "agent_profiles_disabled"} answer must say what is
        off and who can change it, not render a retry-me error."""
        assert "agents are disabled" in markup


class TestBackloggedIsAWarning:
    def test_backlogged_has_its_own_status_class(self, markup):
        assert "ag-sch-status--backlogged" in markup

    def test_backlogged_wears_the_warn_accent(self, builder_css):
        rule = re.search(r"\.ag-sch-status--backlogged\s*\{([^}]*)\}", builder_css)
        assert rule, "backlogged status rule not found"
        body = rule.group(1)
        assert "--ds-accent-warn-ink" in body
        assert "--ds-accent-warn-bg" in body

    def test_backlogged_explains_the_stuck_worker(self, markup):
        """The badge's title must say what backlogged MEANS — the previous run
        is still queued because nothing is claiming agent_response jobs."""
        assert "no worker is picking up agent_response jobs" in markup

    def test_the_other_statuses_do_not_share_the_warn_treatment(self, builder_css):
        for cls in ("ag-sch-status--enqueued", "ag-sch-status--failed"):
            rule = re.search(r"\." + re.escape(cls) + r"\s*\{([^}]*)\}", builder_css)
            assert rule, f"{cls} rule not found"
            assert "warn" not in rule.group(1)


class TestCreateFormCopy:
    def test_says_a_new_schedule_does_not_fire_immediately(self, markup):
        assert "doesn’t fire immediately" in markup
        assert "next cadence tick" in markup

    def test_grammar_hint_names_all_three_forms_and_utc(self, markup):
        assert "every 30m" in markup
        assert "daily 07:00" in markup
        assert "cron 0 7 * * 1-5" in markup
        assert "UTC" in markup

    def test_grammar_hint_names_the_cron_prefix_footgun(self, markup):
        assert re.search(r"literal <code>cron\s", markup)

    def test_every_server_error_code_has_a_friendly_message(self, markup):
        """The API's documented error codes — each must map to something a
        person can act on. A new code landing without a message here falls
        back to the server text, which is acceptable but worth noticing."""
        err_map = re.search(r"var SCHED_ERR = \{(.*?)\};", markup, re.S)
        assert err_map, "SCHED_ERR map not found"
        for code in (
            "invalid_name",
            "invalid_schedule",
            "invalid_prompt",
            "invalid_enabled",
            "schedule_name_taken",
            "schedule_limit",
        ):
            assert code + ":" in err_map.group(1), f"no friendly message for {code}"


class TestSkillAwareCreation:
    def test_skill_dropdown_exists_and_reads_the_v2_skills_endpoint(self, markup):
        assert "data-ag-sch-skill" in markup
        assert "/api/v2/marketplace/skills" in markup

    def test_selecting_a_skill_templates_the_prompt(self, markup):
        assert "'Run the ' + label + ' skill'" in markup

    def test_skills_from_the_agents_own_plugins_are_grouped_first(self, markup):
        """The split keys off the capability picker's id vocabulary
        (`curated-{marketplace_id}/{plugin_name}`) against the agent's picked
        plugins — the closest client-side stand-in for the profile-side
        plugins_mode='selected' scope, which has no read API."""
        assert "'curated-' + s.marketplace_id + '/' + s.plugin_name" in markup
        assert "From this agent" in markup


class TestUserInputIsEscaped:
    """Schedule names/cadences/prompts and skill names/plugins are user (or
    curator) authored and land in innerHTML — every interpolation must ride
    the page's esc() helper."""

    def test_schedule_row_escapes_name_cadence_and_prompt(self, markup):
        row = re.search(r"function scheduleRows\(\)(.*?)\n  \}", markup, re.S)
        assert row, "scheduleRows not found"
        body = row.group(0)
        for expr in ("esc(s.name)", "esc(s.schedule)", "esc(s.prompt)", "esc(s.id)"):
            assert expr in body, f"{expr} missing — raw interpolation into innerHTML?"

    def test_skill_options_escape_names_and_keys(self, markup):
        opts = re.search(r"var opt = function \(s\)(.*?)\n    \};", markup, re.S)
        assert opts, "skill option renderer not found"
        body = opts.group(0)
        assert "esc(key)" in body
        assert "esc(s.name || s.skill_name)" in body
        assert "esc(s.plugin_name)" in body

    def test_form_replays_typed_values_through_esc(self, markup):
        form = re.search(r"function scheduleFormHtml\(a\)(.*?)\n  \}", markup, re.S)
        assert form, "scheduleFormHtml not found"
        body = form.group(0)
        for expr in ("esc(schedForm.name)", "esc(schedForm.prompt)"):
            assert expr in body
        # The cadence field moved into the preset picker's own renderer; its
        # free-text value and every preset value are escaped there.
        cad = re.search(r"function cadenceHtml\(\)(.*?)\n  \}", markup, re.S)
        assert cad, "cadenceHtml not found"
        for expr in ("esc(schedForm.schedule)", "esc(c.time)", "esc(String(c.n))"):
            assert expr in cad.group(0)

    def test_error_messages_render_via_textcontent_not_innerhtml(self, markup):
        set_err = re.search(r"function setSchedErr\(msg\)(.*?)\n  \}", markup, re.S)
        assert set_err, "setSchedErr not found"
        assert "textContent" in set_err.group(0)
        assert "innerHTML" not in set_err.group(0)


class TestStaleResponsesCannotWriteAnotherAgentsRows:
    """`schedules` is page-wide, so an in-flight fetch settling AFTER the panel
    moved to another agent must not write it — otherwise agent A's rows render
    inside B's panel — and the two mutation callbacks must not assume it is
    still an array once a newer load reset it to null."""

    def test_load_takes_a_generation_token_at_entry(self, schedules_run):
        assert schedules_run["latest_wins"] == {"ids": ["b1"], "err": None}

    def test_every_arm_of_the_load_drops_a_superseded_response(self, schedules_run):
        """The response arm (ok / 403 / other), the json() continuation and the
        .catch arm each have to bail when a newer load has taken over."""
        assert schedules_run["stale_403"] == {"ids": ["b1"], "err": None}
        assert schedules_run["stale_json"] == {"ids": ["b1"], "err": None}
        assert schedules_run["stale_reject"] == {"ids": ["b1"], "err": None}

    def test_toggle_does_not_map_over_a_reset_schedules(self, schedules_run):
        assert schedules_run["toggle_control"] == {"rows": [{"id": "s1", "enabled": False}], "toasts": []}
        assert schedules_run["toggle_after_reset"] == {"rows": [{"id": "b1"}], "toasts": []}

    def test_delete_does_not_filter_a_reset_schedules(self, schedules_run):
        assert schedules_run["delete_control"] == {"rows": [], "toasts": []}
        assert schedules_run["delete_after_reset"] == {"rows": [{"id": "b1"}], "toasts": []}

    def test_create_reads_the_generation_and_drops_superseded_arms(self, schedules_run):
        """createSchedule's POST can also settle after the panel moved on: the
        success arm pushed the created row into whatever array the panel
        renders NOW (coercing a fresh one over a mid-load null — agent A's row
        inside B's list), and the error arm wrote A's failure into B's form.
        Both arms must drop a superseded continuation, reading the generation
        (without bumping it — a create is not a load and must not invalidate
        one in flight)."""
        assert schedules_run["create_stale_ok"] == {"ids": ["b1"], "sched_errs": [""]}
        assert schedules_run["create_stale_err"] == {"ids": ["b1"], "sched_errs": [""]}
        assert schedules_run["create_keeps_inflight_load"] == {"ids": ["a1", "a2"], "sched_errs": [""]}
