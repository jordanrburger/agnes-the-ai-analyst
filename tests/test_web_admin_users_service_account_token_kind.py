from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "admin_users.html"


def _function_source(src: str, signature: str) -> str:
    start = src.index(signature)
    depth, j, started = 0, start, False
    while j < len(src):
        if src[j] == "{":
            depth += 1
            started = True
        elif src[j] == "}":
            depth -= 1
            if started and depth == 0:
                return src[start : j + 1]
        j += 1
    raise AssertionError(f"unterminated {signature}")


@pytest.fixture(scope="module")
def template_source() -> str:
    return _TEMPLATE.read_text(encoding="utf-8")


def test_dialog_offers_general_as_default_and_session_telemetry(template_source):
    select = re.search(r'<select id="sa-token-kind">(.*?)</select>', template_source, re.S)
    assert select, "the mint dialog has no kind choice"
    options = re.findall(r'<option value="([^"]+)"([^>]*)>([^<]+)</option>', select.group(1))
    assert [o[0] for o in options] == ["general", "telemetry"]
    assert "selected" in options[0][1]
    assert options[0][2] == "General (expires in 90 days)"
    assert options[1][2].startswith("Session telemetry (never expires")


def test_setup_snippet_is_built_from_text_only(template_source):
    body = _function_source(template_source, "function renderTelemetrySetup(")
    assert "innerHTML" not in body
    assert "textContent" in body


def _run_mint(kind: str, name_input: str, label: str = "Fleet Bot") -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    src = _TEMPLATE.read_text(encoding="utf-8")
    mint = _function_source(src, "async function saMintToken(")
    setup = _function_source(src, "function renderTelemetrySetup(")
    script = f"""
const SA_API = "/api/admin/service-accounts";
const els = {{}};
function el(id) {{
  if (!els[id]) els[id] = {{ id, value: "", hidden: false, textContent: "", classList: {{ add() {{}}, remove() {{}} }} }};
  return els[id];
}}
global.document = {{ getElementById: el }};
global.window = {{ location: {{ origin: "https://agnes.example.com" }} }};
let saTokenTargetId = "sa-1";
let saTokenTargetLabel = {json.dumps(label)};
let sent = null;
global.fetch = async (url, init) => {{
  sent = {{ url, body: JSON.parse(init.body) }};
  return {{ ok: true, json: async () => ({{ token: "TOK" }}) }};
}};
async function errorText() {{ return "err"; }}
async function copyToClipboard() {{}}
function toast() {{}}
function loadServiceAccounts() {{}}
{setup}
{mint}
el("sa-token-kind").value = {json.dumps(kind)};
el("sa-token-name").value = {json.dumps(name_input)};
saMintToken().then(() => process.stdout.write(JSON.stringify({{
  sent,
  setupHidden: el("sa-token-setup").hidden,
  setupText: el("sa-token-setup-text").textContent,
  setupNote: el("sa-token-setup-note").textContent,
}})));
"""
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_general_kind_posts_only_the_name_and_shows_no_setup():
    got = _run_mint("general", "ci")
    assert got["sent"]["url"] == "/api/admin/service-accounts/sa-1/tokens"
    assert got["sent"]["body"] == {"name": "ci"}
    assert got["setupHidden"] is True


def test_telemetry_kind_posts_scope_and_null_expiry_and_shows_setup():
    got = _run_mint("telemetry", "telemetry · Fleet Bot")
    assert got["sent"]["body"] == {"name": "telemetry · Fleet Bot", "scope": "telemetry", "expires_in_days": None}
    assert got["setupHidden"] is False
    lines = got["setupText"].splitlines()
    assert "OTEL_EXPORTER_OTLP_ENDPOINT=https://agnes.example.com/api/otlp" in lines
    assert "OTEL_EXPORTER_OTLP_HEADERS=Authorization=Bearer TOK" in lines
    assert "[otel.exporter.otlp-http]" in lines
    assert 'endpoint = "https://agnes.example.com/api/otlp/v1/logs"' in lines
    assert 'headers = { "Authorization" = "Bearer TOK" }' in lines
    assert not any(line.startswith("Authorization:") for line in lines)
    assert "OTEL_RESOURCE_ATTRIBUTES=agnes.user=" in got["setupNote"]


def test_switching_to_telemetry_prefills_an_empty_name_only(template_source):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    handler = re.search(
        r'document\.getElementById\("sa-token-kind"\)\.addEventListener\("change", (\(event\) => \{.*?\n\})\);',
        template_source,
        re.S,
    )
    assert handler, "kind change handler not found"
    script = f"""
let saTokenTargetLabel = "Fleet Bot";
let handler;
const nameInput = {{ value: "" }};
global.document = {{ getElementById: (id) => id === "sa-token-name" ? nameInput : {{ addEventListener: (_, fn) => {{ handler = fn; }} }} }};
document.getElementById("sa-token-kind").addEventListener("change", {handler.group(1)});
const out = [];
handler({{ target: {{ value: "telemetry" }} }});
out.push(nameInput.value);
nameInput.value = "mine";
handler({{ target: {{ value: "telemetry" }} }});
out.push(nameInput.value);
nameInput.value = "";
handler({{ target: {{ value: "general" }} }});
out.push(nameInput.value);
process.stdout.write(JSON.stringify(out));
"""
    res = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout) == ["telemetry · Fleet Bot", "mine", ""]
