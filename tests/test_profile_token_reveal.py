from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "_profile_tokens.html"

_HARNESS = """
const elements = {};
const element = (id) => elements[id] ??= {
  id,
  value: "",
  open: false,
  listeners: {},
  classes: new Set(),
  classList: {
    add: (c) => elements[id].classes.add(c),
    remove: (c) => elements[id].classes.delete(c),
  },
  addEventListener(type, fn) { this.listeners[type] = fn; },
  focus(opts) { elements.__focused = { id, opts }; },
  select() { elements.__selected = id; },
  scrollIntoView() { elements.__scrolled = id; },
};
const toasts = [];
const clipboard = [];
globalThis.document = {
  getElementById: element,
  execCommand: () => __EXEC_COPY_OK__,
};
Object.defineProperty(globalThis, "navigator", { value: { clipboard: { writeText: async (v) => { if (!__CLIPBOARD_OK__) throw new Error("denied"); clipboard.push(v); } } }, configurable: true });
globalThis.window = { location: { origin: "https://agnes.example.test" } };
globalThis.API_CREATE = "/auth/tokens";
globalThis.fetch = async () => ({ ok: true, json: async () => ({ token: "pat.jwt.value" }), text: async () => "" });
globalThis.toast = (msg, kind) => toasts.push([msg, kind]);
globalThis.openModal = () => {};
globalThis.closeModal = () => {};
globalThis.loadTokens = async () => {};
globalThis.syncDropdownFromSelect = () => {};
element("new-token-btn");
element("create-form");
element("create-name").value = "ci";
element("create-ttl").value = "90";

__FLOW__

const result = {};
await element("create-form").listeners.submit({ preventDefault() {} });
result.sectionOpen = element("tokens").open;
result.bannerOpen = element("reveal-banner").classes.has("is-open");
result.token = element("reveal-token").value;
result.command = element("reveal-cli-command").value;
result.scrolled = elements.__scrolled;
result.focused = elements.__focused;
result.selected = elements.__selected;
await element("reveal-cli-copy-btn").listeners.click();
result.clipboard = clipboard.slice();
result.toasts = toasts.slice();
element("reveal-hide-btn").listeners.click();
result.afterHide = [element("reveal-token").value, element("reveal-cli-command").value];
process.stdout.write(JSON.stringify(result));
"""


def _flow_source() -> str:
    text = TEMPLATE.read_text(encoding="utf-8")
    start = text.index("(function bindCreateFlow() {")
    end = text.index("\n})();", start) + len("\n})();")
    return text[start:end]


def _run_submit_flow(clipboard_ok: bool = True, exec_copy_ok: bool = True) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available - the create-flow test needs a runtime")
    script = (
        _HARNESS.replace("__FLOW__", _flow_source())
        .replace("__CLIPBOARD_OK__", json.dumps(clipboard_ok))
        .replace("__EXEC_COPY_OK__", json.dumps(exec_copy_ok))
    )
    out = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def test_reveal_banner_lives_inside_the_collapsible_tokens_section():
    text = TEMPLATE.read_text(encoding="utf-8")
    section_start = text.index('<details id="tokens"')
    section_end = text.index("</details>", section_start)
    banner = text.index('id="reveal-banner"')
    assert section_start < banner < section_end


def test_reveal_banner_carries_cli_sign_in_command_field():
    text = TEMPLATE.read_text(encoding="utf-8")
    banner = text[text.index('id="reveal-banner"') : text.index("TOOLBAR")]
    assert 'id="reveal-cli-command"' in banner
    assert 'id="reveal-cli-copy-btn"' in banner
    assert "<code>agnes</code>" in banner


def test_create_opens_the_collapsed_section_and_shows_banner():
    result = _run_submit_flow()
    assert result["sectionOpen"] is True
    assert result["bannerOpen"] is True
    assert result["token"] == "pat.jwt.value"
    assert result["scrolled"] == "reveal-banner"
    assert result["focused"]["id"] == "reveal-token"
    assert result["selected"] == "reveal-token"


def test_create_fills_cli_command_from_page_origin_without_the_token():
    result = _run_submit_flow()
    assert result["command"] == "agnes auth import-token --server https://agnes.example.test"
    assert "pat.jwt.value" not in result["command"]


def test_copy_command_button_copies_the_cli_command():
    result = _run_submit_flow()
    assert result["clipboard"] == [result["command"]]
    assert ["Command copied to clipboard", "success"] in result["toasts"]


def test_copy_falls_back_to_exec_command_when_the_clipboard_api_is_denied():
    result = _run_submit_flow(clipboard_ok=False, exec_copy_ok=True)
    assert result["clipboard"] == []
    assert ["Command copied to clipboard", "success"] in result["toasts"]


def test_copy_reports_an_error_when_both_copy_paths_fail():
    result = _run_submit_flow(clipboard_ok=False, exec_copy_ok=False)
    assert result["clipboard"] == []
    assert ["Command copied to clipboard", "success"] not in result["toasts"]
    assert any(kind == "error" and msg.startswith("Could not copy") for msg, kind in result["toasts"])


def test_hide_clears_token_and_command():
    result = _run_submit_flow()
    assert result["afterHide"] == ["", ""]


def test_cli_command_matches_import_token_signature():
    from cli.commands.auth import auth_app
    from tests._cli import command_for

    params = {opt: param for param in command_for(auth_app).commands["import-token"].params for opt in param.opts}
    assert {"--token", "--server"} <= set(params)
    assert params["--token"].required is False
