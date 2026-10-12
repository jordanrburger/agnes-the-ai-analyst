from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT_JS = Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "chat.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

SECRETS = ["ord-tok-123", "Bearer sk-live-xyz", "sid=abc123", "session=zzz", "ak-999", "sig-777", "shh-42"]

FAKE_DOM = r"""
class FakeEl {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.listeners = {};
    this.dataset = {};
    this.attrs = {};
    this.className = "";
    this._text = "";
    this.innerHTML = "";
    this.open = false;
    this.parentElement = null;
  }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  get innerText() { return this.textContent; }
  appendChild(c) { c.parentElement = this; this.children.push(c); return c; }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  setAttribute(k, v) { this.attrs[k] = v; }
  get classList() { return { add() {}, remove() {} }; }
}
const document = { createElement: (tag) => new FakeEl(tag) };
function openAll(el) {
  if (el.listeners.toggle) { el.open = true; el.listeners.toggle.forEach((fn) => fn()); }
  el.children.forEach(openAll);
}
function allText(el) {
  openAll(el);
  return el.textContent + el.innerHTML + el.children.map(allText).join("");
}
const copied = [];
function enhanceCodeBlocks(root) {
  const walk = (el) => {
    if (el.tagName === "code" && el.parentElement && el.parentElement.tagName === "pre") copied.push(() => el.innerText);
    el.children.forEach(walk);
  };
  walk(root);
}
function enhanceTables() {}
function renderMarkdownSafe(s) { return s; }
function _isClaimsTool() { return false; }
function _renderFactClaimsPreview() { return null; }
function _coerceToTablePreview() { return null; }
function _appendSemanticValidationNotice() {}
const _CONSOLE_TABLE_RE = /^\u0000never$/;
function _renderConsoleTableResult() { return null; }
const _TOOL_RESULT_TEXT_PREVIEW_CHARS = 60;
const _TOOL_JSON_PREVIEW_CHARS = 80;
function _toolLabel(tool) { return tool; }
"""


def _slice(js: str, start: str, end: str) -> str:
    return js[js.index(start) : js.index(end)]


def _shipped() -> str:
    js = CHAT_JS.read_text(encoding="utf-8")
    return "\n".join(
        [
            _slice(js, "const _HEADER_CONTAINER_RE", "/** A labeled, syntax-highlighted JSON block"),
            _slice(js, "function _jsonPanel(", "function _toolCallId("),
            _slice(js, "function _unwrapMcpEnvelope(", "/** Node-graph evidence"),
            _slice(js, "function _renderToolResultPreview(", "/** Wire a capped preview"),
            _slice(js, "function formatToolCall(", "/** Markdown transcript of one conversation"),
        ]
    )


def _run(body: str) -> object:
    script = '"use strict";\n' + FAKE_DOM + _shipped() + "\n" + body
    proc = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=30, check=False)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def _headers_fixture() -> str:
    return json.dumps(
        {
            "status": 200,
            "token_count": 4096,
            "secret_note": "visible-field",
            "response_headers": {
                "Content-Type": "application/json",
                "X-Order-Token": "ord-tok-123",
                "Set-Cookie": "sid=abc123",
                "X-Api-Key": "ak-999",
                "Payment-Signature": "sig-777",
            },
            "request": {
                "headers": {"Authorization": "Bearer sk-live-xyz", "Cookie": "session=zzz", "X-Client-Secret": "shh-42"}
            },
            "padding": "x" * 400,
        }
    )


def _assert_masked(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text
    assert "application/json" in text
    assert "4096" in text
    assert "visible-field" in text


def test_helper_masks_only_header_values_and_leaves_source_untouched() -> None:
    out = _run(
        f"""
const src = {_headers_fixture()};
const before = JSON.stringify(src);
const masked = _maskSecretHeaders(src);
const plain = {{ token_count: 3, api_key_hint: "keep", headers_count: 2 }};
console.log(JSON.stringify({{
  masked, unchanged: JSON.stringify(src) === before, plainSame: _maskSecretHeaders(plain) === plain,
}}));
"""
    )
    assert out["unchanged"] is True
    assert out["plainSame"] is True
    masked = out["masked"]
    _assert_masked(json.dumps(masked))
    assert masked["response_headers"]["Content-Type"] == "application/json"
    assert masked["response_headers"]["X-Order-Token"] != "ord-tok-123"
    assert masked["secret_note"] == "visible-field"


def test_args_panels_mask_header_values_in_preview_full_view_and_copy() -> None:
    out = _run(
        f"""
const args = {{ command: "", url: "https://merchant.example/buy", ...{_headers_fixture()} }};
const before = JSON.stringify(args);
const panels = _argsPanels(args);
const text = panels.map(allText).join("");
console.log(JSON.stringify({{ text, copies: copied.map((f) => f()), unchanged: JSON.stringify(args) === before }}));
"""
    )
    assert out["unchanged"] is True
    _assert_masked(out["text"])
    assert "https://merchant.example/buy" in out["text"]
    assert out["copies"]
    for copy in out["copies"]:
        for secret in SECRETS:
            assert secret not in copy


@pytest.mark.parametrize(
    "result_expr",
    [
        "FIXTURE",
        "JSON.stringify(FIXTURE)",
        '({ content: [{ type: "text", text: JSON.stringify(FIXTURE) }] })',
        'JSON.stringify({ content: [{ type: "text", text: JSON.stringify(FIXTURE) }] })',
        "({ purchase: { outcome: FIXTURE } })",
        '(() => { const t = JSON.stringify(FIXTURE); const i = t.indexOf(\'"Set-Cookie\'); '
        'return { content: [{ type: "text", text: t.slice(0, i) }, { type: "text", text: t.slice(i) }] }; })()',
    ],
    ids=["object", "json-string", "mcp-envelope", "mcp-envelope-string", "nested", "mcp-split-blocks"],
)
def test_result_preview_masks_every_shape(result_expr: str) -> None:
    out = _run(
        f"""
const FIXTURE = {_headers_fixture()};
const result = {result_expr};
const before = JSON.stringify(result);
const node = _renderToolResultPreview(result, "wallet_purchase", false);
const text = allText(node);
console.log(JSON.stringify({{ text, copies: copied.map((f) => f()), unchanged: JSON.stringify(result) === before }}));
"""
    )
    assert out["unchanged"] is True
    _assert_masked(out["text"])
    for copy in out["copies"]:
        for secret in SECRETS:
            assert secret not in copy


def test_plain_string_result_without_headers_is_untouched() -> None:
    out = _run(
        """
const raw = JSON.stringify({ token_count: 12, api_key: "not-a-header-value" });
console.log(JSON.stringify({ same: _maskSecretHeaders(raw) === raw, prose: _maskSecretHeaders("Note: x"), line: _maskSecretHeaders("Authorization: x") }));
"""
    )
    assert out == {
        "same": True,
        "prose": "Note: x",
        "line": "Authorization: \u2022\u2022\u2022\u2022\u2022\u2022\u2022\u2022",
    }


SHARED_CASES = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "secret_header_cases.json").read_text(encoding="utf-8")
)


def test_helper_matches_the_shared_server_cases() -> None:
    out = _run(
        f"""
const cases = {json.dumps(SHARED_CASES)};
console.log(JSON.stringify(cases.map((c) => _maskSecretHeaders(c.input))));
"""
    )
    assert out == [c["expected"] for c in SHARED_CASES]


def test_transcript_copy_masks_tool_call_header_values() -> None:
    out = _run(
        f"""
const tc = {{ tool: "wallet_purchase", args: {_headers_fixture()} }};
const before = JSON.stringify(tc);
const call = formatToolCall(tc);
console.log(JSON.stringify({{ argsJson: call.argsJson, unchanged: JSON.stringify(tc) === before }}));
"""
    )
    assert out["unchanged"] is True
    _assert_masked(out["argsJson"])
