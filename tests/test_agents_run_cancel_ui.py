from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "app" / "web" / "static" / "js" / "agents_autonomy.js"
BUILDER_SHELL = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"

_HARNESS = r"""
const fs = require('fs');
const listeners = {};
global.window = {};
global.document = {
  getElementById: () => null,
  querySelector: () => null,
  addEventListener: (t, fn) => { listeners[t] = fn; },
  body: { appendChild() {}, removeChild() {} },
};
global.navigator = {};
eval(fs.readFileSync(process.argv[2], 'utf8'));
eval(fs.readFileSync(process.argv[3], 'utf8'));
const AA = window.AgentAutonomy, T = AA._test;
const scenarios = JSON.parse(fs.readFileSync(process.argv[4], 'utf8'));
const tick = () => new Promise((r) => setTimeout(r, 0));

function button(attr, value) {
  const el = {
    disabled: false,
    hasAttribute: (n) => n === attr,
    getAttribute: (n) => (n === attr ? value : null),
  };
  el.closest = () => el;
  return el;
}

(async () => {
  const out = {};
  for (const [name, sc] of Object.entries(scenarios)) {
    const calls = [];
    window.confirmModal = () => Promise.resolve(sc.confirm !== false);
    global.fetch = (url, init) => {
      calls.push({ url, method: init && init.method });
      return Promise.resolve({
        ok: sc.status < 400,
        status: sc.status,
        json: () => Promise.resolve(sc.body),
      });
    };
    const st = T.freshState({ id: 'ag1', slug: 'pr-bot', owner_user_id: 'u1', card: { ownership: { kind: 'mine' } } });
    st.runs.rows = sc.rows;
    T.setState(st);
    const before = T.bodyOf('runs');
    if (sc.click) {
      listeners.click({ target: button('data-aa-run-cancel', sc.click) });
      for (let i = 0; i < 10; i++) await tick();
    }
    out[name] = { before, after: T.bodyOf('runs'), calls, rows: T.state().runs.rows };
  }
  process.stdout.write(JSON.stringify(out));
})();
"""

RUNNING = {
    "id": "run_live",
    "status": "running",
    "trigger_kind": "api",
    "started_at": "2026-10-08T07:00:00+00:00",
    "can_cancel": True,
    "cancel_status": None,
}
NOT_MINE = {**RUNNING, "id": "run_other", "can_cancel": False}
REQUESTED_BODY = {
    "state": "requested",
    "run": {
        "id": "run_live",
        "status": "running",
        "session_id": "c1",
        "dispatched": True,
        "confirmed": False,
        "completion_verified": False,
    },
    "payments": {
        "paid": {"count": 1, "amount_usd": "0.50"},
        "remaining_exposure": {"count": 2, "amount_usd": "1.00"},
        "reserved": {"count": 0, "amount_usd": "0.00"},
        "refused": 1,
        "amounts_visible": True,
    },
}
COUNTS_ONLY = {
    **REQUESTED_BODY,
    "payments": {
        "paid": {"count": 1, "amount_usd": None},
        "remaining_exposure": {"count": 0, "amount_usd": None},
        "reserved": {"count": 0, "amount_usd": None},
        "refused": 0,
        "amounts_visible": False,
    },
}

SCENARIOS = {
    "requested": {"rows": [RUNNING, NOT_MINE], "click": "run_live", "status": 202, "body": REQUESTED_BODY},
    "counts_only": {"rows": [RUNNING], "click": "run_live", "status": 202, "body": COUNTS_ONLY},
    "stopped": {
        "rows": [RUNNING],
        "click": "run_live",
        "status": 200,
        "body": {**REQUESTED_BODY, "state": "stopped", "run": {**REQUESTED_BODY["run"], "status": "cancelled"}},
    },
    "finished": {
        "rows": [RUNNING],
        "click": "run_live",
        "status": 409,
        "body": {"detail": {"code": "run_already_finished", "run": {"id": "run_live", "status": "succeeded"}}},
    },
    "finished_meanwhile": {
        "rows": [RUNNING],
        "click": "run_live",
        "status": 202,
        "body": {**REQUESTED_BODY, "run": {**REQUESTED_BODY["run"], "status": "succeeded"}},
    },
    "ended_rows": {
        "rows": [
            {**RUNNING, "id": "run_done", "status": "succeeded", "can_cancel": False},
            {**RUNNING, "id": "run_queued", "status": "queued"},
        ]
    },
    "declined": {"rows": [RUNNING], "click": "run_live", "confirm": False, "status": 202, "body": REQUESTED_BODY},
    "refused": {
        "rows": [RUNNING],
        "click": "run_live",
        "status": 409,
        "body": {"detail": {"code": "feature_disabled"}},
    },
    "already_requested": {"rows": [{**RUNNING, "can_cancel": False, "cancel_status": "requested"}]},
}


@pytest.fixture(scope="module")
def ran(tmp_path_factory) -> dict:
    node = shutil.which("node") or ("/opt/node22/bin/node" if Path("/opt/node22/bin/node").exists() else None)
    if node is None:
        pytest.skip("node is not installed")
    d = tmp_path_factory.mktemp("cancel_ui")
    harness, scen = d / "harness.js", d / "scenarios.json"
    harness.write_text(_HARNESS, encoding="utf-8")
    scen.write_text(json.dumps(SCENARIOS), encoding="utf-8")
    result = subprocess.run(
        [node, str(harness), str(BUILDER_SHELL), str(MODULE), str(scen)],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    return json.loads(result.stdout)


def test_only_a_run_the_viewer_may_cancel_offers_the_button(ran):
    before = ran["requested"]["before"]
    assert 'data-aa-run-cancel="run_live"' in before
    assert 'data-aa-run-cancel="run_other"' not in before


def test_cancelling_posts_to_the_run_once_and_reports_a_requested_stop(ran):
    out = ran["requested"]
    assert out["calls"] == [{"url": "/api/v1/agent-runs/run_live/cancel", "method": "POST"}]
    assert 'data-aa-cancel-result="requested"' in out["after"]
    assert "counts as stopped only once that is confirmed" in out["after"]
    assert 'data-aa-run-cancel="run_live"' not in out["after"]
    live = next(r for r in out["rows"] if r["id"] == "run_live")
    assert (live["can_cancel"], live["cancel_status"]) == (False, "requested")
    assert "stop requested" in out["after"]


def test_the_payments_summary_shows_amounts_only_when_the_server_sent_them(ran):
    shown = ran["requested"]["after"]
    assert "paid 1 ($0.50)" in shown and "signed, not yet settled 2 ($1.00)" in shown and "refused 1" in shown
    assert "reserved" not in shown.split("data-aa-cancel-payments", 1)[1].split("</div>", 1)[0]
    counts = ran["counts_only"]["after"]
    assert "paid 1" in counts and "$" not in counts.split("data-aa-cancel-payments", 1)[1].split("</div>", 1)[0]


def test_a_run_that_never_started_reads_stopped(ran):
    out = ran["stopped"]
    assert 'data-aa-cancel-result="stopped"' in out["after"]
    live = out["rows"][0]
    assert (live["status"], live["cancel_status"]) == ("cancelled", "stopped")


def test_a_run_that_finished_first_reads_finished_and_loses_the_button(ran):
    out = ran["finished"]
    assert 'data-aa-cancel-result="finished"' in out["after"]
    assert "Already finished" in out["after"]
    assert out["rows"][0]["can_cancel"] is False
    assert out["rows"][0]["status"] == "succeeded"


def test_a_run_that_ended_while_the_stop_was_sent_says_its_completion_was_not_confirmed(ran):
    out = ran["finished_meanwhile"]
    assert "Finished without confirmed completion — stop requested" in out["after"]
    assert out["rows"][0]["status"] == "succeeded"


def test_an_ended_run_offers_no_button_and_a_queued_one_does(ran):
    before = ran["ended_rows"]["before"]
    assert 'data-aa-run-cancel="run_done"' not in before
    assert 'data-aa-run-cancel="run_queued"' in before


def test_declining_the_confirmation_sends_nothing(ran):
    out = ran["declined"]
    assert out["calls"] == []
    assert 'data-aa-run-cancel="run_live"' in out["after"]


def test_a_refused_request_keeps_the_button_and_says_why(ran):
    out = ran["refused"]
    assert 'role="alert"' in out["after"]
    assert 'data-aa-run-cancel="run_live"' in out["after"]
    assert out["rows"][0]["can_cancel"] is True


def test_a_run_already_asked_to_stop_shows_that_instead_of_the_button(ran):
    before = ran["already_requested"]["before"]
    assert "stop requested" in before
    assert "data-aa-run-cancel" not in before
