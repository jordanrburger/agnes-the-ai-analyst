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

import re
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html"


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


class TestCreateFormCopy:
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

    def test_schedgen_counter_is_module_scope(self, markup):
        assert re.search(r"^  var schedGen = 0;", markup, re.M), (
            "no module-scope schedGen counter — nothing ties a schedules response to the agent it was issued for"
        )

    def test_load_takes_a_generation_token_at_entry(self, markup):
        body = re.search(r"function loadSchedules\(a\)(.*?)\n  \}", markup, re.S)
        assert body, "loadSchedules not found"
        assert "var gen = ++schedGen;" in body.group(0), "loadSchedules does not claim a generation at entry"

    def test_every_arm_of_the_load_drops_a_superseded_response(self, markup):
        """The response arm (ok / 403 / other), the json() continuation and the
        .catch arm each have to bail when a newer load has taken over."""
        body = re.search(r"function loadSchedules\(a\)(.*?)\n  \}", markup, re.S)
        assert body, "loadSchedules not found"
        text = body.group(0)
        assert text.count("gen !== schedGen") >= 3, (
            "not every arm of loadSchedules checks the generation token "
            f"(found {text.count('gen !== schedGen')} checks, expected >= 3)"
        )
        json_arm = re.search(r"if \(r\.ok\) return r\.json\(\)\.then\(function \(d\) \{(.*?)\}\)", text, re.S)
        assert json_arm and "gen !== schedGen" in json_arm.group(1), (
            "the ok arm assigns `schedules` without re-checking the token — "
            "json() resolves a tick later, after a newer load may have started"
        )
        catch_arm = re.search(r"\.catch\(function \(e\) \{(.*?)\n      \}\)", text, re.S)
        assert catch_arm and "gen !== schedGen" in catch_arm.group(1), (
            "a superseded failure still writes schedulesErr over a live load"
        )

    def test_toggle_does_not_map_over_a_reset_schedules(self, markup):
        body = re.search(r"function toggleSchedule\(a, id, btn\)(.*?)\n  \}", markup, re.S)
        assert body, "toggleSchedule not found"
        assert "Array.isArray(schedules)" in body.group(0), (
            "toggleSchedule maps over `schedules` in its .then — null after a "
            "newer loadSchedules reset it, which throws into the catch arm and "
            "shows 'Could not update the schedule' for a PATCH that succeeded"
        )

    def test_delete_does_not_filter_a_reset_schedules(self, markup):
        body = re.search(r"function deleteSchedule\(a, id\)(.*?)\n  \}", markup, re.S)
        assert body, "deleteSchedule not found"
        assert "Array.isArray(schedules)" in body.group(0), (
            "deleteSchedule filters `schedules` in its .then — null after a "
            "newer loadSchedules reset it, which throws into the catch arm and "
            "shows 'Could not delete the schedule' for a DELETE that succeeded"
        )

    def test_create_reads_the_generation_and_drops_superseded_arms(self, markup):
        """createSchedule's POST can also settle after the panel moved on: the
        success arm pushed the created row into whatever array the panel
        renders NOW (coercing a fresh one over a mid-load null — agent A's row
        inside B's list), and the error arm wrote A's failure into B's form.
        Both arms must drop a superseded continuation, reading the generation
        (without bumping it — a create is not a load and must not invalidate
        one in flight)."""
        body = re.search(r"function createSchedule\(a, btn\)(.*?)\n  \}", markup, re.S)
        assert body, "createSchedule not found"
        text = body.group(0)
        assert "var gen = schedGen;" in text, (
            "createSchedule does not read the generation at entry — its continuations cannot tell they were superseded"
        )
        assert "var gen = ++schedGen;" not in text, (
            "createSchedule must READ the generation, not claim a new one — "
            "bumping it would make an in-flight load drop its own response"
        )
        assert text.count("gen !== schedGen") >= 2, (
            "both the success arm and the error arm must drop a superseded "
            f"continuation (found {text.count('gen !== schedGen')} checks, expected >= 2)"
        )
        assert "schedules || []" not in text, (
            "the success arm coerces `schedules` — under the generation guard "
            "a current-generation continuation always sees the owning array, "
            "and coercion is exactly the write-into-the-wrong-agent bug"
        )
