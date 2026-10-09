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


def test_the_helper_is_loaded_on_every_page():
    scripts = (ROOT / "app" / "web" / "templates" / "_app_scripts.html").read_text(encoding="utf-8")
    assert "js/enforcement_mode.js" in scripts
    assert scripts.index("js/modal.js") < scripts.index("js/enforcement_mode.js")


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
