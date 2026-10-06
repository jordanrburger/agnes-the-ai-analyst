from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "app" / "web" / "static" / "js" / "enforcement_mode.js"
REPOINT = ROOT / "app" / "web" / "static" / "js" / "connection_repoint.js"

PRELUDE = r"""
const calls = { fetch: [], confirm: [] };
let replies = [];
let confirmAnswer = true;
const window = {
  confirmModal: async (opts) => { calls.confirm.push(opts); return confirmAnswer; },
};
async function fetch(url, opts) {
  calls.fetch.push({ url, method: (opts || {}).method || "GET", body: (opts || {}).body || null });
  const next = replies.shift() || { status: 200, body: {} };
  return { ok: next.status < 400, status: next.status, json: async () => next.body };
}
globalThis.window = window;
globalThis.fetch = fetch;
"""


def run(body: str, helpers: tuple[Path, ...] = (HELPER,)):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    sources = "\n".join(h.read_text(encoding="utf-8") for h in helpers)
    script = f"""
{PRELUDE}
{sources}
let OUT;
(async () => {{
{body}
  console.log(JSON.stringify(OUT));
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
    done = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


WIDEN = {
    "status": 409,
    "body": {
        "detail": {
            "reason": "enforcement_mode_would_widen",
            "connection": "bigquery",
            "tables": ["bq.fin.invoices", "bq.hr.people"],
            "hint": "Resend with confirm_widen=true to apply it.",
        }
    },
}


def test_a_plain_success_is_sent_once():
    out = run(
        """
replies = [{ status: 200, body: { id: "c1" } }];
const res = await window.sendWithWidenConfirm("/api/x", { method: "PUT", payload: { enforcement_mode: "service" } });
OUT = { res, calls };
"""
    )
    assert out["res"]["ok"] is True
    assert len(out["calls"]["fetch"]) == 1
    assert out["calls"]["confirm"] == []


def test_a_widening_refusal_asks_and_resends_with_the_confirmation_in_the_body():
    out = run(
        f"""
replies = [{json.dumps(WIDEN)}, {{ status: 200, body: {{ id: "c1" }} }}];
const res = await window.sendWithWidenConfirm("/api/x", {{ method: "PUT", payload: {{ enforcement_mode: "service" }} }});
OUT = {{ res, calls }};
"""
    )
    assert out["res"]["ok"] is True
    first, second = out["calls"]["fetch"]
    assert json.loads(first["body"]) == {"enforcement_mode": "service"}
    assert json.loads(second["body"]) == {"enforcement_mode": "service", "confirm_widen": True}
    [asked] = out["calls"]["confirm"]
    assert asked["danger"] is True
    assert "bq.fin.invoices" in asked["message"] and "bq.hr.people" in asked["message"]
    assert "confirm_widen" not in asked["message"]


def test_a_widening_delete_resends_with_the_confirmation_as_a_query_parameter():
    out = run(
        f"""
replies = [{json.dumps(WIDEN)}, {{ status: 204, body: {{}} }}];
const res = await window.sendWithWidenConfirm("/api/admin/source-connections/c%201", {{ method: "DELETE" }});
OUT = {{ res, calls }};
"""
    )
    assert out["res"]["ok"] is True
    first, second = out["calls"]["fetch"]
    assert first["url"] == "/api/admin/source-connections/c%201"
    assert first["body"] is None
    assert second["url"] == "/api/admin/source-connections/c%201?confirm_widen=true"
    assert second["method"] == "DELETE"


def test_declining_the_widening_writes_nothing():
    out = run(
        f"""
replies = [{json.dumps(WIDEN)}];
confirmAnswer = false;
const res = await window.sendWithWidenConfirm("/api/x", {{ method: "PUT", payload: {{ is_default: true }} }});
OUT = {{ res, calls }};
"""
    )
    assert out["res"]["cancelled"] is True
    assert out["res"]["ok"] is False
    assert len(out["calls"]["fetch"]) == 1


def test_other_refusals_pass_through_without_asking():
    out = run(
        """
replies = [{ status: 409, body: { detail: { reason: "passthrough_blocked_by_materialized", tables: ["t1"], hint: "h" } } }];
const res = await window.sendWithWidenConfirm("/api/x", { method: "PUT", payload: {} });
OUT = { res, calls };
"""
    )
    assert out["res"]["status"] == 409
    assert out["calls"]["confirm"] == []


@pytest.mark.parametrize(
    ("reason", "fragment"),
    [
        ("passthrough_blocked_by_materialized", "materialized"),
        ("passthrough_blocked_by_ducklake_file_catalog", "DuckLake"),
        ("local_copy_forbidden", "copy"),
        ("enforcement_mode_would_widen", "service identity"),
        ("enforcement_change_in_progress", "Another change"),
    ],
)
def test_refusal_text_names_the_reason_the_tables_and_the_hint(reason, fragment):
    out = run(
        f"""
OUT = window.enforcementRefusalText({{ reason: "{reason}", tables: ["t1", "t2"], hint: "Do the thing." }});
"""
    )
    assert fragment in out
    assert "t1, t2" in out
    assert out.endswith("Do the thing.")


def test_refusal_text_ignores_other_details():
    out = run(
        """
OUT = [window.enforcementRefusalText("plain"), window.enforcementRefusalText({ reason: "other" }), window.enforcementRefusalText(null)];
"""
    )
    assert out == [None, None, None]


def test_mode_labels():
    out = run(
        """
OUT = [window.enforcementModeLabel("service"), window.enforcementModeLabel("passthrough"), window.enforcementModeLabel(null)];
"""
    )
    assert out == ["Service", "Passthrough", "Service"]


def test_the_helper_is_loaded_on_every_page():
    scripts = (ROOT / "app" / "web" / "templates" / "_app_scripts.html").read_text(encoding="utf-8")
    assert "js/enforcement_mode.js" in scripts
    assert scripts.index("js/modal.js") < scripts.index("js/enforcement_mode.js")


REPOINT_REFUSAL = {
    "status": 409,
    "body": {
        "detail": {
            "error": "connection_change_affects_registrations",
            "source": "bigquery",
            "affected_tables": 1,
            "changes": [{"field": "project", "before": "a", "after": "b"}],
        }
    },
}


def test_a_server_config_save_answers_the_repoint_and_then_the_widening():
    out = run(
        f"""
replies = [{json.dumps(REPOINT_REFUSAL)}, {json.dumps(WIDEN)}, {{ status: 200, body: {{ status: "ok" }} }}];
const res = await window.saveConnectionConfig("/api/admin/server-config", {{ sections: {{ data_source: {{}} }} }});
OUT = {{ res, calls }};
""",
        helpers=(REPOINT, HELPER),
    )
    assert out["res"]["ok"] is True
    bodies = [json.loads(c["body"]) for c in out["calls"]["fetch"]]
    assert bodies[1] == {"sections": {"data_source": {}}, "confirm_connection_change": True}
    assert bodies[2] == {"sections": {"data_source": {}}, "confirm_connection_change": True, "confirm_widen": True}
    assert len(out["calls"]["confirm"]) == 2
    assert "bq.fin.invoices" in out["calls"]["confirm"][1]["message"]


def test_declining_the_widening_on_a_server_config_save_writes_nothing():
    out = run(
        f"""
replies = [{json.dumps(WIDEN)}];
confirmAnswer = false;
const res = await window.saveConnectionConfig("/api/admin/server-config", {{ sections: {{ data_source: {{}} }} }});
OUT = {{ res, calls }};
""",
        helpers=(REPOINT, HELPER),
    )
    assert out["res"]["cancelled"] is True
    assert len(out["calls"]["fetch"]) == 1
