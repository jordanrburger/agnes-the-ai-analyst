"""Runner JSON-line protocol tests (Task 6.1).

Uses asyncio.run() per the project convention (no pytest-asyncio required).
"""

import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from app.chat.frames import ServerFrame
from app.chat.types import RELAY_PROTOCOL_VERSION
from tests.chat_fakes import _wait_until

# Project root as seen from this worktree — needed so the subprocess can
# import app.chat.runner when the editable install points at a different
# checkout (e.g. running tests from a git worktree).
_PROJECT_ROOT = str(Path(__file__).parent.parent)


server_frames = TypeAdapter(ServerFrame)
_MANAGER_ONLY_FRAMES = {"run_progress", "run_end"}


def test_runner_emits_ready_then_echoes_with_fake_agent(tmp_path: Path):
    async def _run():
        env = os.environ.copy()
        # Ensure the worktree's app package is importable inside the subprocess.
        env["PYTHONPATH"] = _PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["AGNES_RUNNER_FAKE_AGENT"] = "1"  # turns off real SDK call
        env["AGNES_SESSION_ID"] = "chat_test"
        env["AGNES_USER_EMAIL"] = "u@x"
        env["AGNES_API"] = "http://127.0.0.1:8000"
        env["AGNES_TOKEN"] = "fake"
        env["AGNES_DAILY_BUDGET_USD"] = "20"
        env["AGNES_PER_TOOL_CALL_SECONDS"] = "90"

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.chat.runner",
            "--session-id",
            "chat_test",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.stdin and proc.stdout

        line = await proc.stdout.readline()
        frame = json.loads(line)
        assert frame == {"type": "runner_ready", "relay_protocol_version": RELAY_PROTOCOL_VERSION, "harness": "fake"}

        proc.stdin.write((json.dumps({"type": "user_msg", "text": "hi"}) + "\n").encode())
        await proc.stdin.drain()

        # Fake-agent mode echoes back as assistant_message
        line = await proc.stdout.readline()
        frame = json.loads(line)
        assert frame["type"] == "assistant_message"
        assert "hi" in frame["content"]

        proc.stdin.close()
        rc = await proc.wait()
        assert rc == 0

    asyncio.run(_run())


def test_tool_call_budget_emits_confirmation_required(tmp_path: Path):
    """When the per-turn tool-call budget is exhausted, the runner emits a
    `confirmation_required` frame instead of continuing.

    Tested via fake-agent: feeding `__many_tools__:N` makes the fake agent
    fire N tool_call frames in a row; the budget gate stops at the configured
    cap.
    """

    async def _run():
        env = os.environ.copy()
        env["PYTHONPATH"] = _PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["AGNES_RUNNER_FAKE_AGENT"] = "1"
        env["AGNES_PER_TOOL_CALL_SECONDS"] = "5"
        env["AGNES_TOOL_CALLS_PER_TURN"] = "2"
        env["AGNES_SESSION_ID"] = "s"
        env["AGNES_USER_EMAIL"] = "u@x"
        env["AGNES_API"] = "http://127.0.0.1:8000"
        env["AGNES_TOKEN"] = "fake"

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.chat.runner",
            "--session-id",
            "s",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.stdin and proc.stdout

        line = await asyncio.wait_for(proc.stdout.readline(), timeout=5)
        assert json.loads(line) == {
            "type": "runner_ready",
            "relay_protocol_version": RELAY_PROTOCOL_VERSION,
            "harness": "fake",
        }

        proc.stdin.write((json.dumps({"type": "user_msg", "text": "__many_tools__:5"}) + "\n").encode())
        await proc.stdin.drain()

        tool_calls_seen = 0
        saw_budget = False
        for _ in range(20):
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=5)
            frame = json.loads(line)
            server_frames.validate_python(frame)
            if frame.get("type") == "tool_call":
                tool_calls_seen += 1
            if frame.get("type") == "confirmation_required":
                saw_budget = True
                assert frame.get("reason") == "tool_call_budget"
                break

        assert saw_budget, f"expected confirmation_required after tool budget; saw {tool_calls_seen} calls"
        # Budget capped emission at 2.
        assert tool_calls_seen == 2

        proc.stdin.close()
        await proc.wait()

    asyncio.run(_run())


@pytest.mark.parametrize("expected", [False, True])
def test_install_agnes_cli_noop_without_wheel(tmp_path: Path, monkeypatch, expected):
    from app.chat import runner

    monkeypatch.setattr(runner, "_SANDBOX_WHEEL_DIR", str(tmp_path / "empty"))
    monkeypatch.setattr(runner, "_WHEEL_WAIT_SECONDS", 0)
    called = []
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: called.append(a))

    if expected:
        with pytest.raises(RuntimeError, match="not staged"):
            runner._install_agnes_cli(expected_wheel_sha256="a" * 64)
    else:
        runner._install_agnes_cli()
    assert called == []


@pytest.mark.parametrize("artifact", ["selected", "decoy", "mismatch", "duplicate", "symlink"])
def test_install_agnes_cli_invokes_pip_no_deps_system(tmp_path: Path, monkeypatch, artifact):
    from app.chat import runner

    staging = tmp_path / "agnes-cli"
    staging.mkdir()
    wheel = staging / "agnes_the_ai_analyst-0.55.25-py3-none-any.whl"
    wheel.write_bytes(b"PK\x03\x04")
    expected = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if artifact in {"decoy", "duplicate"}:
        (staging / "agnes_the_ai_analyst-9.99-py3-none-any.whl").write_bytes(
            b"different wheel" if artifact == "decoy" else wheel.read_bytes()
        )
    elif artifact == "mismatch":
        wheel.write_bytes(b"same version, different content")
    elif artifact == "symlink":
        target = staging / "wheel-bytes"
        target.write_bytes(wheel.read_bytes())
        wheel.unlink()
        wheel.symlink_to(target)
    monkeypatch.setattr(runner, "_SANDBOX_WHEEL_DIR", str(staging))
    monkeypatch.setattr(runner, "_WHEEL_WAIT_SECONDS", 0)
    monkeypatch.setattr(runner, "_CLI_INSTALL_STATE_DIR", tmp_path)

    captured = {}
    clock_ns = [1_000_000]
    monkeypatch.setattr(runner.time, "monotonic_ns", lambda: clock_ns[0])

    def _fake_run(argv, **kwargs):
        clock_ns[0] += 7_000_000
        captured["argv"] = argv
        captured["kwargs"] = kwargs

        class _R:
            returncode = 0

        return _R()

    monkeypatch.setattr(runner.subprocess, "run", _fake_run)

    diagnostics = {}
    if artifact in {"mismatch", "duplicate", "symlink"}:
        with pytest.raises(RuntimeError, match="staged CLI artifact"):
            runner._install_agnes_cli(diagnostics, expected_wheel_sha256=expected)
        assert captured == {}
        assert diagnostics == {"wheel_wait_ms": 0}
        return
    runner._install_agnes_cli(diagnostics, expected_wheel_sha256=expected)
    assert diagnostics == {"wheel_wait_ms": 0, "wheel_install_ms": 7}

    argv = captured["argv"]
    assert argv[:4] == [sys.executable, "-m", "pip", "install"]
    assert "--no-deps" in argv
    assert "--force-reinstall" in argv
    assert "--no-compile" in argv
    assert "--user" not in argv  # system install → /usr/local/bin (on Bash tool PATH)
    assert "--break-system-packages" in argv
    assert str(wheel) == argv[-1]
    assert argv[-1].endswith("agnes_the_ai_analyst-0.55.25-py3-none-any.whl")
    captured.clear()
    runner._install_agnes_cli(expected_wheel_sha256=expected)
    assert captured == {}


@pytest.mark.parametrize("expected", [False, True])
def test_install_agnes_cli_swallows_pip_failure(tmp_path: Path, monkeypatch, capsys, expected):
    from app.chat import runner

    staging = tmp_path / "agnes-cli"
    staging.mkdir()
    wheel = staging / "agnes_the_ai_analyst-0.55.25-py3-none-any.whl"
    wheel.write_bytes(b"PK\x03\x04")
    monkeypatch.setattr(runner, "_SANDBOX_WHEEL_DIR", str(staging))
    monkeypatch.setattr(runner, "_WHEEL_WAIT_SECONDS", 0)
    monkeypatch.setattr(runner, "_CLI_INSTALL_STATE_DIR", tmp_path)

    def _boom(*a, **k):
        raise RuntimeError("pip exploded")

    monkeypatch.setattr(runner.subprocess, "run", _boom)

    if expected:
        with pytest.raises(RuntimeError, match="could not be installed"):
            runner._install_agnes_cli(expected_wheel_sha256=hashlib.sha256(wheel.read_bytes()).hexdigest())
    else:
        runner._install_agnes_cli()
    assert "agnes CLI install failed" in capsys.readouterr().err


@pytest.mark.parametrize("active", [False, True])
def test_preinstalled_cli_activation_preserves_interpreter_flags_and_prefix(monkeypatch, active):
    from app.chat import runner

    monkeypatch.setattr(runner.sys, "prefix", "/opt/agnes-cli/venv" if active else "/usr/local")
    monkeypatch.setattr(runner.sys, "orig_argv", ["python3", "-u", "-I", "/work/runner.py", "--session-id", "c"])
    monkeypatch.setenv("PATH", "/usr/local/bin:/usr/bin:/bin")
    monkeypatch.setenv("VIRTUAL_ENV", "/original-prefix")
    calls = []
    monkeypatch.setattr(runner.os, "execv", lambda binary, argv: calls.append((binary, argv)))
    runner._activate_preinstalled_cli()
    assert runner.os.environ["VIRTUAL_ENV"] == "/opt/agnes-cli/venv"
    assert runner.os.environ["PATH"] == "/opt/agnes-cli/venv/bin:/usr/local/bin:/usr/bin:/bin"
    assert calls == (
        []
        if active
        else [
            (
                "/opt/agnes-cli/venv/bin/python",
                ["/opt/agnes-cli/venv/bin/python", "-u", "-I", "/work/runner.py", "--session-id", "c"],
            )
        ]
    )


def test_per_tool_call_timeout_emits_synthetic_result(tmp_path: Path):
    """__slow_tool__ triggers a tool_call followed by tool_result: {timeout: true}."""

    async def _run():
        env = os.environ.copy()
        env["PYTHONPATH"] = _PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        env["AGNES_RUNNER_FAKE_AGENT"] = "1"
        env["AGNES_PER_TOOL_CALL_SECONDS"] = "0.5"  # very short cap for test speed
        env["AGNES_SESSION_ID"] = "s"
        env["AGNES_USER_EMAIL"] = "u@x"
        env["AGNES_API"] = "http://127.0.0.1:8000"
        env["AGNES_TOKEN"] = "fake"

        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.chat.runner",
            "--session-id",
            "s",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=str(tmp_path),
        )
        assert proc.stdin and proc.stdout

        line = await asyncio.wait_for(proc.stdout.readline(), timeout=5)
        assert json.loads(line) == {
            "type": "runner_ready",
            "relay_protocol_version": RELAY_PROTOCOL_VERSION,
            "harness": "fake",
        }

        proc.stdin.write((json.dumps({"type": "user_msg", "text": "__slow_tool__"}) + "\n").encode())
        await proc.stdin.drain()

        saw_call = False
        saw_timeout = False
        for _ in range(10):
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=5)
            frame = json.loads(line)
            server_frames.validate_python(frame)
            if frame.get("type") == "tool_call":
                saw_call = True
            if frame.get("type") == "tool_result" and frame.get("result", {}).get("timeout"):
                saw_timeout = True
                break

        assert saw_call, "expected tool_call frame"
        assert saw_timeout, "expected tool_result with timeout=true"

        proc.stdin.close()
        await proc.wait()

    asyncio.run(_run())


def test_agnes_mcp_servers_builds_stdio_config(monkeypatch):
    """With AGNES_SERVER set, the runner exposes the Agnes MCP stdio server
    to the sandbox agent so it sees passthrough tools. No token is placed in
    its env — the relay carries the credential (Task 8 / AC-F2b)."""
    from app.chat import runner

    monkeypatch.setenv("AGNES_SERVER", "http://localhost:8000")
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    monkeypatch.setenv("AGNES_SESSION_ID", "chat_abc")

    cfg = runner._agnes_mcp_servers()
    assert set(cfg) == {"agnes"}
    server = cfg["agnes"]
    assert server["type"] == "stdio"
    assert server["command"] == "agnes"
    assert server["args"] == ["mcp"]
    # Server + session are forwarded on the server's own env (not left to
    # inheritance across the claude-CLI hop).
    assert server["env"]["AGNES_SERVER"] == "http://localhost:8000"
    assert server["env"]["AGNES_SESSION_ID"] == "chat_abc"
    assert "PATH" in server["env"]
    # HOME is forwarded so `agnes mcp` can expanduser its config dir; env
    # inheritance across the claude-CLI spawn hop is not guaranteed.
    assert server["env"]["HOME"]


def _fake_playwright_mcp(monkeypatch, tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mcp = bin_dir / "playwright-mcp"
    mcp.write_text("#!/bin/sh\n")
    mcp.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    return mcp


def test_a_computer_conversation_gets_the_browser_server_with_its_allowed_sites(monkeypatch, tmp_path):
    from app.chat import runner

    chrome = tmp_path / "chromium-1247" / "chrome-linux64" / "chrome"
    chrome.parent.mkdir(parents=True)
    chrome.write_text("")
    mcp = _fake_playwright_mcp(monkeypatch, tmp_path)
    monkeypatch.setenv("AGNES_SERVER", "http://localhost:8000")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    monkeypatch.setenv("HOME", "/home/agent")
    assert "browser" not in runner._agnes_mcp_servers()
    assert not runner._mcp_tool_is_read_only("mcp__browser__browser_snapshot")

    monkeypatch.setenv("AGNES_COMPUTER_BROWSER", "1")
    monkeypatch.setenv("AGNES_COMPUTER_ALLOWED_SITES", "https://example.com;https://app.example.com")
    browser = runner._agnes_mcp_servers()["browser"]

    assert browser["command"] == str(mcp)
    args = browser["args"]
    assert args[args.index("--executable-path") + 1] == str(chrome)
    assert args[args.index("--user-data-dir") + 1] == "/home/agent/.agnes-browser"
    assert args[args.index("--allowed-origins") + 1] == "https://example.com;https://app.example.com"
    assert browser["env"]["DISPLAY"] == ":99"
    assert runner._mcp_tool_is_read_only("mcp__browser__browser_snapshot")
    assert not runner._mcp_tool_is_read_only("mcp__browser__browser_click")


def test_a_computer_with_saved_logins_loads_the_filler_extension_into_the_browser(monkeypatch, tmp_path):
    import json

    from app.chat import runner

    chrome = tmp_path / "chromium-1247" / "chrome-linux64" / "chrome"
    chrome.parent.mkdir(parents=True)
    chrome.write_text("")
    shipped = tmp_path / "shipped"
    shipped.mkdir()
    (shipped / "manifest.json").write_text("{}")
    _fake_playwright_mcp(monkeypatch, tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("AGNES_SERVER", "http://agnes.test")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_COMPUTER_BROWSER", "1")
    monkeypatch.setattr(runner, "_LOGINS_EXTENSION_SOURCE", str(shipped))
    assert "--config" not in runner._agnes_mcp_servers()["browser"]["args"]

    monkeypatch.setenv("AGNES_COMPUTER_LOGINS", "1")
    monkeypatch.setenv("AGNES_COMPUTER_ID", "c1")
    monkeypatch.setenv("AGNES_COMPUTER_LOGIN_TOKEN", "tok")
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:9/agnes-api")
    monkeypatch.setenv("AGNES_REAL_SERVER", "http://agnes.test")
    monkeypatch.setenv("AGNES_COMPUTER_ALLOWED_SITES", "https://example.com")
    args = runner._agnes_mcp_servers()["browser"]["args"]
    config = json.loads((home / ".agnes-browser-config.json").read_text())
    assert args[args.index("--allowed-origins") + 1] == "https://example.com;http://agnes.test"
    launch = config["browser"]["launchOptions"]
    extension = str(home / ".agnes-vault-extension")
    assert args[args.index("--config") + 1] == str(home / ".agnes-browser-config.json")
    assert f"--load-extension={extension}" in launch["args"]
    assert launch["ignoreDefaultArgs"] == ["--disable-extensions"]
    assert json.loads((home / ".agnes-vault-extension" / "config.json").read_text()) == {
        "agnesUrl": "http://agnes.test",
        "computerId": "c1",
        "token": "tok",
        "logins": True,
        "teach": False,
    }


def test_a_site_outside_the_allowed_sites_gives_the_person_a_link_to_add_it(monkeypatch):
    from app.chat import manager, runner

    monkeypatch.setattr(
        "src.computers.config.switch_value",
        lambda name: name in ("computers", "computer_browser"),
    )
    monkeypatch.setattr("app.auth.public_url.shareable_origin", lambda: "https://agnes.example.com")
    computer = {"id": "c1", "allowed_origins": ["https://docs.example.com"]}
    link = manager.computer_browser_env(computer)["AGNES_COMPUTER_SITES_LINK"]
    assert link == "https://agnes.example.com/computers?computer=c1"
    assert "AGNES_COMPUTER_SITES_LINK" not in manager.computer_browser_env({"id": "c1", "allowed_origins": []})

    refused = [
        {"type": "text", "text": "Error: page.goto: net::ERR_BLOCKED_BY_CLIENT at https://crm.example.com/deals\n"}
    ]
    navigate = ("mcp__browser__browser_navigate", {"url": "https://crm.example.com/deals"})
    assert runner.blocked_site_note(*navigate, refused) == ""
    monkeypatch.setenv("AGNES_COMPUTER_SITES_LINK", link)
    note = runner.blocked_site_note(*navigate, refused)
    assert note.endswith(f"Link: {link}&add_site=https%3A%2F%2Fcrm.example.com")
    assert runner.blocked_site_note(*navigate, "Navigated to https://crm.example.com/deals") == ""
    assert runner.blocked_site_note("Bash", {}, refused) == ""
    refused_v6 = "Error: page.goto: net::ERR_BLOCKED_BY_CLIENT at http://[2001:db8::1]:8443/x"
    assert runner.blocked_site_note("mcp__browser__browser_navigate", {}, refused_v6).endswith(
        f"Link: {link}&add_site=http%3A%2F%2F%5B2001%3Adb8%3A%3A1%5D%3A8443"
    )


def test_the_browser_waits_while_the_owner_holds_the_screen(monkeypatch):
    from app.chat import runner

    held = {"value": True}

    async def browser_held():
        return held["value"]

    monkeypatch.setenv("AGNES_COMPUTER_BROWSER", "1")
    monkeypatch.setattr(runner, "_browser_held", browser_held)
    gate = runner.ApprovalGate.__new__(runner.ApprovalGate)

    refused = asyncio.run(gate._check_mcp_tool("mcp__browser__browser_snapshot", {}))
    assert refused["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "taken control" in refused["hookSpecificOutput"]["permissionDecisionReason"]
    held["value"] = False
    assert asyncio.run(gate._check_mcp_tool("mcp__browser__browser_snapshot", {})) == {}


def test_mcp_env_has_no_token(monkeypatch):
    """AC-F2b: whatever AGNES_TOKEN happens to be set to (or not), the MCP
    server config's env never carries it — the relay is the credential
    carrier now, not a token in a subprocess env."""
    from app.chat import runner

    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:9999/agnes-api")
    monkeypatch.setenv("AGNES_TOKEN", "should-never-appear")

    servers = runner._agnes_mcp_servers()
    assert servers  # sanity: config was built
    for cfg in servers.values():
        assert "AGNES_TOKEN" not in (cfg.get("env") or {})


class _FakeRelayForStart:
    def __init__(self, server_url=""):
        self.server_url = server_url

    async def start(self):
        return 45678


def _run_start_relay(monkeypatch, extra_env: dict) -> dict:
    """Run runner._start_relay() against a fake Relay on an isolated environ
    copy; returns the resulting env dict."""
    import os as _os

    from app.chat import relay as relay_mod
    from app.chat import runner

    env_copy = dict(_os.environ)
    env_copy.pop("CLAUDE_CODE_USE_VERTEX", None)
    env_copy.pop("AGNES_LLM_PROVIDER", None)
    env_copy.update(extra_env)
    monkeypatch.setattr(_os, "environ", env_copy)
    monkeypatch.setattr(relay_mod, "Relay", _FakeRelayForStart)
    monkeypatch.setattr(runner, "_relay", None)
    port = asyncio.run(runner._start_relay())
    assert port == 45678
    return env_copy


def test_start_relay_vertex_mode_sets_cli_gateway_env(monkeypatch):
    """AGNES_LLM_PROVIDER=vertex flips the CLI into Claude Code's Vertex
    gateway mode: native Vertex request shapes, no local auth, all egress
    still through the loopback relay."""
    env = _run_start_relay(
        monkeypatch,
        {
            "AGNES_LLM_PROVIDER": "vertex",
            "AGNES_VERTEX_PROJECT_ID": "proj-1",
            "AGNES_VERTEX_REGION": "europe-west1",
        },
    )
    assert env["CLAUDE_CODE_USE_VERTEX"] == "1"
    assert env["ANTHROPIC_VERTEX_BASE_URL"] == "http://127.0.0.1:45678/anthropic"
    assert env["CLAUDE_CODE_SKIP_VERTEX_AUTH"] == "1"
    assert env["ANTHROPIC_VERTEX_PROJECT_ID"] == "proj-1"
    assert env["CLOUD_ML_REGION"] == "europe-west1"
    # Defense in depth: the dummy-key relay rewrite stays in place too.
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:45678/anthropic"
    assert env["ANTHROPIC_API_KEY"] == "sk-dummy-broker"


def test_start_relay_default_mode_sets_no_vertex_env(monkeypatch):
    env = _run_start_relay(monkeypatch, {"AGNES_LLM_PROVIDER": "anthropic"})
    assert "CLAUDE_CODE_USE_VERTEX" not in env
    assert "ANTHROPIC_VERTEX_BASE_URL" not in env
    assert "CLAUDE_CODE_SKIP_VERTEX_AUTH" not in env
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:45678/anthropic"
    assert env["ANTHROPIC_API_KEY"] == "sk-dummy-broker"


def test_ticket_push_frame_not_enqueued(monkeypatch):
    """A ticket_push frame calls relay.set_tickets(...) and is never put on
    the agent message queue; a following user_msg IS enqueued unchanged."""
    from app.chat import runner

    class _FakeRelay:
        def __init__(self):
            self.tickets = None

        def set_tickets(self, main, mcp, data_apps=""):
            self.tickets = (main, mcp, data_apps)

    fake_relay = _FakeRelay()
    monkeypatch.setattr(runner, "_relay", fake_relay)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        await runner._dispatch_frame({"type": "ticket_push", "main": "M", "mcp": "C", "data_apps": "D"}, queue)
        await runner._dispatch_frame({"type": "user_msg", "text": "hi"}, queue)

        assert fake_relay.tickets == ("M", "C", "D")
        assert queue.qsize() == 1
        enqueued = queue.get_nowait()
        assert enqueued["type"] == "user_msg"
        assert enqueued["text"] == "hi"

    asyncio.run(_run())


def test_mcp_server_rides_mcp_scope_url(monkeypatch):
    """The agnes-mcp stdio subprocess must target the relay's /agnes-mcp path
    (mcp-scoped ticket), not the agent process's /agnes-api (main scope) — so
    the minted mcp ticket is actually used, not dead (§11)."""
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:5000/agnes-api")
    from app.chat.runner import _agnes_mcp_servers

    servers = _agnes_mcp_servers()
    assert servers["agnes"]["env"]["AGNES_SERVER"] == "http://127.0.0.1:5000/agnes-mcp"


def test_runner_has_no_module_level_app_import():
    """The runner runs as a standalone script inside the sandbox, where the
    `app` package does not exist until _install_agnes_cli() pip-installs the
    uploaded wheel. A module-level `import app.*` (e.g. the broker relay import)
    crashes the interpreter at startup with ModuleNotFoundError — before the
    install runs — taking chat down end-to-end (found by live E2E on agnes-dev).
    Guard: NO top-level `import app.*` / `from app.* import ...` in runner.py.
    All such imports must be lazy (inside functions, after the install), or
    TYPE_CHECKING-only for annotations."""
    import ast
    from pathlib import Path

    src = Path("app/chat/runner.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    offenders = []
    for node in tree.body:  # module-level statements only
        if isinstance(node, ast.Import):
            offenders += [a.name for a in node.names if a.name.split(".")[0] == "app"]
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] == "app":
                offenders.append(node.module)
    assert not offenders, f"runner.py has module-level app.* imports (must be lazy): {offenders}"


# ---------------------------------------------------------------------------
# Spawn-latency rework: workspace-ready barrier, eager connect + query(),
# awaited interrupt, token-level streaming deltas.
# ---------------------------------------------------------------------------


def test_stream_event_delta_text_extracts_text_deltas():
    from app.chat import runner

    ev = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}}
    assert runner._stream_event_delta_text(ev) == "Hi"
    # Everything that isn't assistant prose maps to "".
    assert runner._stream_event_delta_text({"type": "content_block_start"}) == ""
    assert (
        runner._stream_event_delta_text(
            {"type": "content_block_delta", "delta": {"type": "input_json_delta", "partial_json": "{"}}
        )
        == ""
    )
    assert (
        runner._stream_event_delta_text(
            {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hmm"}}
        )
        == ""
    )
    assert runner._stream_event_delta_text({}) == ""
    assert runner._stream_event_delta_text(None) == ""


def test_a_tool_call_the_model_starts_writing_is_announced_as_tool_input():
    from app.chat import runner

    start = {
        "type": "content_block_start",
        "index": 1,
        "content_block": {"type": "tool_use", "id": "toolu_1", "name": "mcp__agnes-foundation__workflow_edit_preview"},
    }
    assert runner._stream_event_tool_start(start) == {
        "type": "activity",
        "kind": "tool_input",
        "tool": "mcp__agnes-foundation__workflow_edit_preview",
        "tool_use_id": "toolu_1",
    }
    assert runner._stream_event_tool_start({"type": "content_block_start", "content_block": {"type": "text"}}) is None
    assert runner._stream_event_tool_start({"type": "content_block_delta"}) is None
    assert runner._stream_event_tool_start(None) is None


def test_one_hour_cache_writes_are_read_from_the_usage_breakdown():
    from app.chat import runner

    usage = {"cache_creation_input_tokens": 900, "cache_creation": {"ephemeral_1h_input_tokens": 700}}
    assert runner._hour_cache_writes(usage) == 700
    assert runner._hour_cache_writes({"cache_creation_input_tokens": 900}) is None
    assert runner._hour_cache_writes(None) is None


def test_wait_workspace_ready_times_out_best_effort(tmp_path: Path, monkeypatch, capsys):
    from app.chat import runner

    monkeypatch.setenv("AGNES_WORKSPACE_SYNC_SENTINEL", str(tmp_path / "never-written"))
    monkeypatch.setattr(runner, "_WORKSPACE_WAIT_SECONDS", 0)
    assert asyncio.run(runner._wait_workspace_ready()) is False
    assert "possibly-incomplete workspace" in capsys.readouterr().err


def _write_skill(plugins_root: Path, plugin: str, skill: str, *, requirements: "str | None") -> None:
    """Lay out one marketplace skill under ``plugins_root/<plugin>/skills/<skill>/``,
    matching what ``export_marketplace_tree`` actually writes into the workspace."""
    skill_dir = plugins_root / plugin / "skills" / skill
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(f"---\nname: {skill}\n---\nbody\n", encoding="utf-8")
    if requirements is not None:
        (skill_dir / "requirements.txt").write_text(requirements, encoding="utf-8")


def test_warmup_invoked_detached_when_files_exist_and_egress_allows(tmp_path: Path, monkeypatch):
    """`_spawn` (the fire-and-forget mechanism the stdin reader also uses) is
    handed the warm-up coroutine — never awaited inline — so a slow pip
    resolve cannot delay `runner_ready`."""
    from app.chat import runner
    from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR

    plugins_root = tmp_path / MARKETPLACE_TREE_SUBDIR / "plugins"
    _write_skill(plugins_root, "curated__deck", "deck-builder", requirements="python-pptx>=1.0\n")
    monkeypatch.setenv("AGNES_DOCKER_EGRESS_MODE", "open")

    seen_files = []

    async def _fake_run_dependency_warmup(req_files):
        seen_files.append(req_files)

    monkeypatch.setattr(runner, "_run_dependency_warmup", _fake_run_dependency_warmup)
    spawned = []
    monkeypatch.setattr(runner, "_spawn", lambda coro: spawned.append(coro))

    runner._warmup_skill_dependencies(tmp_path, ["deck-builder"])

    assert len(spawned) == 1
    asyncio.run(spawned[0])  # actually run what was scheduled, like the real event loop would
    assert seen_files == [[plugins_root / "curated__deck" / "skills" / "deck-builder" / "requirements.txt"]]


def test_run_dependency_warmup_builds_one_pip_call_for_every_file(tmp_path: Path, monkeypatch):
    """ONE subprocess covers every discovered requirements file — never one
    pip invocation per file."""
    from app.chat import runner

    req_a = tmp_path / "a" / "requirements.txt"
    req_b = tmp_path / "b" / "requirements.txt"
    req_a.parent.mkdir(parents=True)
    req_b.parent.mkdir(parents=True)
    req_a.write_text("python-pptx>=1.0\n", encoding="utf-8")
    req_b.write_text("openpyxl>=3.1\n", encoding="utf-8")

    captured = {}

    class _FakeProc:
        returncode = 0

        async def wait(self):
            return 0

    async def _fake_exec(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return _FakeProc()

    monkeypatch.setattr(runner.asyncio, "create_subprocess_exec", _fake_exec)

    asyncio.run(runner._run_dependency_warmup([req_a, req_b]))

    args = captured["args"]
    assert args.count("-r") == 2
    assert str(req_a) in args
    assert str(req_b) in args
    assert "--break-system-packages" in args
    assert captured["kwargs"]["stdin"] == runner.subprocess.DEVNULL


def _make_fake_sdk(monkeypatch, *, with_stream_event: bool):
    """Inject a fake ``claude_agent_sdk`` module into sys.modules and return
    it. ``_real_agent_loop`` imports the SDK lazily inside the function, so
    the injection takes effect without reloading the runner module."""
    import dataclasses
    import types

    mod = types.ModuleType("claude_agent_sdk")

    @dataclasses.dataclass
    class TextBlock:
        text: str

    @dataclasses.dataclass
    class ToolUseBlock:
        id: str
        name: str
        input: dict

    @dataclasses.dataclass
    class ToolResultBlock:
        tool_use_id: str
        content: object
        # The real SDK block carries this; defaulted so every existing script
        # in this file keeps meaning "the tool succeeded".
        is_error: bool = False

    @dataclasses.dataclass
    class AssistantMessage:
        content: list
        model: str = "fake-model"
        usage: dict | None = None
        parent_tool_use_id: str | None = None

    @dataclasses.dataclass
    class UserMessage:
        content: object

    @dataclasses.dataclass
    class ResultMessage:
        usage: dict | None = None

    @dataclasses.dataclass
    class SystemMessage:
        # The real SDK's shape: `init` (MCP server status), `compact_boundary`
        # and friends all arrive as (subtype, data).
        subtype: str
        data: dict

    option_fields = [
        ("permission_mode", str, dataclasses.field(default="")),
        ("cwd", str, dataclasses.field(default="")),
        ("setting_sources", object, dataclasses.field(default=None)),
        ("mcp_servers", object, dataclasses.field(default=None)),
        ("env", object, dataclasses.field(default=None)),
        ("settings", object, dataclasses.field(default=None)),
        ("hooks", object, dataclasses.field(default=None)),
        ("model", object, dataclasses.field(default=None)),
    ]
    if with_stream_event:
        option_fields.append(("include_partial_messages", bool, dataclasses.field(default=False)))
    ClaudeAgentOptions = dataclasses.make_dataclass("ClaudeAgentOptions", option_fields)

    class ClaudeSDKClient:
        instances: list = []

        def __init__(self, options):
            self.options = options
            self.calls: list = []
            self.scripts: list = []  # one list of messages per turn
            ClaudeSDKClient.instances.append(self)

        async def __aenter__(self):
            # Mirrors the real SDK: entering the context connects eagerly.
            self.calls.append(("connect", None))
            return self

        async def __aexit__(self, *a):
            return False

        async def connect(self, prompt=None):
            self.calls.append(("connect", prompt))

        async def query(self, text):
            self.calls.append(("query", text))

        async def set_model(self, model):
            self.calls.append(("set_model", model))

        async def stop_task(self, task_id):
            self.calls.append(("stop_task", task_id))

        async def interrupt(self):
            self.calls.append(("interrupt", None))

        def receive_response(self):
            script = self.scripts.pop(0) if self.scripts else []

            async def _gen():
                for m in script:
                    if isinstance(m, BaseException):
                        raise m
                    yield m

            return _gen()

    mod.TextBlock = TextBlock
    mod.ToolUseBlock = ToolUseBlock
    mod.ToolResultBlock = ToolResultBlock
    mod.AssistantMessage = AssistantMessage
    mod.UserMessage = UserMessage
    mod.ResultMessage = ResultMessage
    mod.SystemMessage = SystemMessage
    mod.HookMatcher = dataclasses.make_dataclass(
        "HookMatcher", [(name, object, dataclasses.field(default=None)) for name in ("matcher", "hooks", "timeout")]
    )
    mod.ClaudeAgentOptions = ClaudeAgentOptions
    mod.ClaudeSDKClient = ClaudeSDKClient

    if with_stream_event:

        @dataclasses.dataclass
        class StreamEvent:
            uuid: str
            session_id: str
            event: dict
            parent_tool_use_id: str | None = None

        mod.StreamEvent = StreamEvent

    monkeypatch.setitem(sys.modules, "claude_agent_sdk", mod)
    return mod


def _run_real_agent_turn(monkeypatch, mod, script, frames_in, *, tool_calls_per_turn=50):
    """Drive one _real_agent_loop pass against the fake SDK; returns
    (emitted frames, client)."""
    from app.chat import runner

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        for f in frames_in:
            queue.put_nowait(f)
        queue.put_nowait({"type": "_eof"})
        await runner._real_agent_loop(queue, Path("/tmp"), tool_calls_per_turn=tool_calls_per_turn)

    mod.ClaudeSDKClient.instances.clear()

    # Pre-seed the turn script on construction via a subclass hook: the loop
    # constructs the client itself, so stash the script on the class.
    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)
        self.scripts = [list(script)]

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)
    asyncio.run(_run())
    for frame in emitted:
        if frame["type"] not in _MANAGER_ONLY_FRAMES:
            server_frames.validate_python(frame)
    return emitted, mod.ClaudeSDKClient.instances[0]


def test_real_agent_loop_streams_deltas_without_duplicating_block_text(monkeypatch):
    """Token frames come from StreamEvent text deltas as they arrive; the
    completed TextBlock is NOT re-emitted as a token (the UI already has the
    text), but still feeds the turn-end assistant_message. Subagent deltas
    (parent_tool_use_id set) stay internal."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)

    def _delta(text):
        return mod.StreamEvent(
            uuid="u1",
            session_id="s1",
            event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
        )

    script = [
        _delta("Hel"),
        _delta("lo"),
        mod.StreamEvent(
            uuid="u2",
            session_id="s1",
            event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": "SUBAGENT"}},
            parent_tool_use_id="tu_1",
        ),
        mod.AssistantMessage(content=[mod.TextBlock(text="Hello")]),
        mod.ResultMessage(usage={"input_tokens": 3, "output_tokens": 5}),
    ]
    emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])

    tokens = [f["text"] for f in emitted if f["type"] == "token"]
    assert tokens == ["Hel", "lo"]  # deltas only — no duplicate "Hello" block token
    final = next(f for f in emitted if f["type"] == "assistant_message")
    assert final["content"] == "Hello"
    assert emitted[-1] == {"type": "done"}
    # Streaming was requested from the SDK.
    assert client.options.include_partial_messages is True


def test_real_agent_loop_uses_query_not_connect_for_messages(monkeypatch):
    """__aenter__ already connected (eager CLI boot); every user_msg must go
    through query() — a connect(text) here would spawn a second CLI."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [
        mod.AssistantMessage(content=[mod.TextBlock(text="ack")]),
        mod.ResultMessage(),
    ]
    emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])

    assert ("query", "hi") in client.calls
    assert ("connect", "hi") not in client.calls
    # Exactly one connect — the eager one from __aenter__, with no prompt.
    assert client.calls.count(("connect", None)) == 1


@pytest.mark.parametrize("tail", ["result", "raises", "raises_without_text", "dead_client"])
def test_real_agent_loop_budget_stop_interrupts_and_drains_the_turn(monkeypatch, tail):
    """At the tool-call budget the turn is interrupted and read to its end,
    whether the interrupted stream closes with a result or raises; the partial
    answer is kept, the budget notice follows it, and a subagent's calls do
    not spend the budget. A stream that fails because the CLI died is still a
    crash, so the runner restarts instead of reusing a dead client."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    mod.ProcessError = type("ProcessError", (Exception,), {})
    ending = {
        "result": mod.ResultMessage(),
        "raises": RuntimeError("interrupted by user"),
        "raises_without_text": RuntimeError("interrupted by user"),
        "dead_client": mod.ProcessError("CLI exited"),
    }[tail]

    def _call(n, parent=None):
        return mod.AssistantMessage(
            content=[mod.ToolUseBlock(id=f"t{n}", name="Read", input={})], parent_tool_use_id=parent
        )

    script = [
        _call(1),
        _call(2, parent="t1"),
        _call(3, parent="t1"),
        _call(4),
        _call(5),
        mod.UserMessage(content=[mod.ToolResultBlock(tool_use_id="t4", content="ok")]),
        *([] if tail == "raises_without_text" else [mod.AssistantMessage(content=[mod.TextBlock(text="partial")])]),
        ending,
    ]
    if tail == "dead_client":
        with pytest.raises(mod.ProcessError):
            _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "go"}], tool_calls_per_turn=2)
        return
    emitted, client = _run_real_agent_turn(
        monkeypatch, mod, script, [{"type": "user_msg", "text": "go"}], tool_calls_per_turn=2
    )

    assert ("interrupt", None) in client.calls
    assert [f["tool_use_id"] for f in emitted if f["type"] == "tool_call"] == ["t1", "t2", "t3", "t4"]
    assert any(f["type"] == "tool_result" and f.get("tool_use_id") == "t4" for f in emitted)
    types = [f["type"] for f in emitted]
    if tail == "raises_without_text":
        assert "assistant_message" not in types
    else:
        assert types.index("assistant_message") < types.index("confirmation_required")
        assert next(f for f in emitted if f["type"] == "assistant_message")["content"] == "partial"
    assert types.index("confirmation_required") < types.index("done")
    assert next(f for f in emitted if f["type"] == "confirmation_required")["budget"] == 2


def test_real_agent_loop_awaits_interrupt_on_cancel(monkeypatch):
    """cancel frames must actually reach the SDK — interrupt() is a
    coroutine, and the historical un-awaited call never ran its body."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted, client = _run_real_agent_turn(monkeypatch, mod, [], [{"type": "cancel"}])
    assert ("interrupt", None) in client.calls


def test_real_agent_loop_applies_server_model_before_each_turn(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    frames = [
        {"type": "user_msg", "text": "one", "model": "pinned-one"},
        {"type": "user_msg", "text": "two", "model": "pinned-two"},
        {"type": "user_msg", "text": "three"},
    ]
    _, client = _run_real_agent_turn(monkeypatch, mod, [], frames)
    assert [call for call in client.calls if call[0] in {"set_model", "query"}] == [
        ("set_model", "pinned-one"),
        ("query", "one"),
        ("set_model", "pinned-two"),
        ("query", "two"),
        ("set_model", None),
        ("query", "three"),
    ]


def test_real_agent_loop_starts_on_the_spawn_model_and_survives_an_unconfirmed_switch(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    unconfirmed = ["other-model", "other-model", "retried-model"]

    async def set_model(self, model):
        self.calls.append(("set_model", model))
        if unconfirmed and unconfirmed[0] == model:
            unconfirmed.pop(0)
            raise Exception(f'Couldn\'t confirm model "{model}" with the API.')

    monkeypatch.setattr(mod.ClaudeSDKClient, "set_model", set_model)
    monkeypatch.setenv("AGNES_RUNNER_MODEL", "spawn-model")
    frames = [
        {"type": "user_msg", "text": "one", "model": "spawn-model", "turn_id": "t1"},
        {"type": "user_msg", "text": "two", "model": "other-model", "turn_id": "t2"},
        {"type": "user_msg", "text": "three", "model": "spawn-model", "turn_id": "t3"},
        {"type": "user_msg", "text": "four", "model": "retried-model", "turn_id": "t4"},
    ]
    emitted, client = _run_real_agent_turn(monkeypatch, mod, [], frames)
    assert client.options.model == "spawn-model"
    assert [call for call in client.calls if call[0] in {"set_model", "query"}] == [
        ("query", "one"),
        ("set_model", "other-model"),
        ("set_model", "other-model"),
        ("set_model", "spawn-model"),
        ("query", "three"),
        ("set_model", "retried-model"),
        ("set_model", "retried-model"),
        ("query", "four"),
    ]
    errors = [f for f in emitted if f["type"] == "error"]
    assert [f["kind"] for f in errors] == ["model_unavailable"]
    assert [f.get("completion") for f in emitted if f["type"] == "done"].count("not_submitted") == 1
    assert [f["type"] for f in emitted].count("done") == 4


def test_real_agent_loop_falls_back_to_block_tokens_without_stream_event(monkeypatch):
    """On an SDK predating StreamEvent the loop must not request partial
    messages (the options dataclass lacks the field) and must keep emitting
    whole-block token frames so the user still sees text."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=False)
    script = [
        mod.AssistantMessage(content=[mod.TextBlock(text="Hello")]),
        mod.ResultMessage(),
    ]
    emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])

    tokens = [f["text"] for f in emitted if f["type"] == "token"]
    assert tokens == ["Hello"]
    assert not hasattr(client.options, "include_partial_messages")


def test_real_agent_loop_interrupts_a_live_turn(monkeypatch):
    """Devin Review on #975: a cancel arriving WHILE a turn is streaming must
    interrupt it. The old single-consumer loop only read the queue between
    turns, so the cancel sat unprocessed until the turn ended on its own.
    Here the fake turn blocks until interrupt() is called — the test only
    completes (within the timeout) if the cancel is handled mid-turn."""
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)

    interrupted = asyncio.Event()

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)

        async def _interrupt():
            self.calls.append(("interrupt", None))
            interrupted.set()

        self.interrupt = _interrupt

        def _receive():
            async def _gen():
                yield mod.StreamEvent(
                    uuid="u1",
                    session_id="s1",
                    event={
                        "type": "content_block_delta",
                        "delta": {"type": "text_delta", "text": "thinking…"},
                    },
                )
                # Simulates a long-running turn: only ends once interrupted.
                await interrupted.wait()

            return _gen()

        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "hi"})
        queue.put_nowait({"type": "cancel"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(runner._real_agent_loop(queue, Path("/tmp")), timeout=5)

    asyncio.run(_run())

    client = mod.ClaudeSDKClient.instances[-1]
    assert ("interrupt", None) in client.calls
    # The turn still closed out cleanly for the UI.
    assert {"type": "done"} in emitted


def test_real_agent_loop_buffers_user_msg_arriving_mid_turn(monkeypatch):
    """A follow-up user_msg landing while a turn is in flight must not be
    dropped (nor treated as a cancel) — it runs as the next turn, in order."""
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    def _script(reply):
        return [
            mod.AssistantMessage(content=[mod.TextBlock(text=reply)]),
            mod.ResultMessage(),
        ]

    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)
        self.scripts = [_script("first"), _script("second")]

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        # Both messages are already queued when the first turn starts — the
        # second is consumed mid-turn by the queue watcher and must be
        # buffered for after the turn.
        queue.put_nowait({"type": "user_msg", "text": "one"})
        queue.put_nowait({"type": "user_msg", "text": "two"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(runner._real_agent_loop(queue, Path("/tmp")), timeout=5)

    asyncio.run(_run())

    client = mod.ClaudeSDKClient.instances[-1]
    queries = [c for c in client.calls if c[0] == "query"]
    assert queries == [("query", "one"), ("query", "two")]
    finals = [f["content"] for f in emitted if f["type"] == "assistant_message"]
    assert finals == ["first", "second"]
    assert [f for f in emitted if f == {"type": "done"}] == [{"type": "done"}] * 2


def _install_merge_client(monkeypatch, mod, first_turn):
    interrupted = asyncio.Event()
    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)
        self.turn = 0

        async def _interrupt():
            self.calls.append(("interrupt", None))
            interrupted.set()

        self.interrupt = _interrupt

        def _receive():
            self.turn += 1
            if self.turn == 1:
                return first_turn(self, interrupted)

            async def _gen_answer():
                yield mod.AssistantMessage(content=[mod.TextBlock(text="both answered")])
                yield mod.ResultMessage(usage={"input_tokens": 5, "output_tokens": 7})

            return _gen_answer()

        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)


def _run_frames(runner, frames, *, later=None):
    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        for frame in frames:
            queue.put_nowait(frame)
        if later is not None:
            later["queue"] = queue
        else:
            queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(runner._real_agent_loop(queue, Path("/tmp")), timeout=5)

    asyncio.run(_run())


def test_real_agent_loop_merges_a_follow_up_into_one_answer(monkeypatch):
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    def _first(client, interrupted):
        async def _gen():
            yield mod.StreamEvent(
                uuid="u1",
                session_id="s1",
                event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": "half an answer"}},
            )
            await interrupted.wait()
            yield mod.ResultMessage(usage={"input_tokens": 3, "output_tokens": 2})

        return _gen()

    _install_merge_client(monkeypatch, mod, _first)
    _run_frames(
        runner,
        [
            {"type": "user_msg", "text": "can you watch my chat?", "turn_id": "a", "mergeable": True},
            {"type": "user_msg", "text": "with a hook?", "turn_id": "b", "mergeable": True},
        ],
    )

    client = mod.ClaudeSDKClient.instances[-1]
    queries = [c[1] for c in client.calls if c[0] == "query"]
    assert queries == [
        "can you watch my chat?",
        f"{runner.FOLLOW_UP_CUT_SHORT_NOTE}\n\nwith a hook?",
    ]
    answers = [f for f in emitted if f["type"] == "assistant_message"]
    assert [a["content"] for a in answers] == ["both answered"]
    assert answers[0]["tokens_in"] == 8 and answers[0]["tokens_out"] == 9
    ends = [f["type"] for f in emitted if f["type"] in ("turn_merged", "done")]
    assert ends == ["turn_merged", "done", "done"]
    run_ends = [f for f in emitted if f["type"] == "run_end"]
    assert run_ends[0]["facts"]["local_cause"] == "follow_up_merged"


def test_real_agent_loop_lets_a_running_tool_finish_before_merging(monkeypatch):
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    later: dict = {}

    def _first(client, interrupted):
        async def _gen():
            yield mod.AssistantMessage(content=[mod.ToolUseBlock(id="t1", name="Bash", input={})])
            later["queue"].put_nowait({"type": "user_msg", "text": "two", "turn_id": "b", "mergeable": True})
            later["queue"].put_nowait({"type": "_eof"})
            for _ in range(1000):
                if later["queue"].empty():
                    break
                await asyncio.sleep(0)
            for _ in range(50):
                await asyncio.sleep(0)
            client.calls.append(("tool_result_sent", None))
            yield mod.UserMessage(content=[mod.ToolResultBlock(tool_use_id="t1", content="ok")])
            await interrupted.wait()
            yield mod.ResultMessage()

        return _gen()

    _install_merge_client(monkeypatch, mod, _first)
    _run_frames(runner, [{"type": "user_msg", "text": "one", "turn_id": "a", "mergeable": True}], later=later)

    calls = [c[0] for c in mod.ClaudeSDKClient.instances[-1].calls]
    assert calls.index("tool_result_sent") < calls.index("interrupt")
    assert [f["content"] for f in emitted if f["type"] == "assistant_message"] == ["both answered"]


def test_real_agent_loop_keeps_the_answer_when_the_queued_follow_up_is_cancelled(monkeypatch):
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    later: dict = {}

    def _first(client, interrupted):
        async def _gen():
            yield mod.AssistantMessage(content=[mod.ToolUseBlock(id="t1", name="Bash", input={})])
            later["queue"].put_nowait({"type": "user_msg", "text": "two", "turn_id": "b", "mergeable": True})
            later["queue"].put_nowait({"type": "cancel", "turn_id": "b"})
            later["queue"].put_nowait({"type": "_eof"})
            for _ in range(1000):
                if later["queue"].empty():
                    break
                await asyncio.sleep(0)
            for _ in range(50):
                await asyncio.sleep(0)
            yield mod.UserMessage(content=[mod.ToolResultBlock(tool_use_id="t1", content="ok")])
            yield mod.AssistantMessage(content=[mod.TextBlock(text="answer to one")])
            yield mod.ResultMessage(usage={"input_tokens": 1, "output_tokens": 1})

        return _gen()

    _install_merge_client(monkeypatch, mod, _first)
    _run_frames(runner, [{"type": "user_msg", "text": "one", "turn_id": "a", "mergeable": True}], later=later)

    calls = [c[0] for c in mod.ClaudeSDKClient.instances[-1].calls]
    assert "interrupt" not in calls
    assert [f["content"] for f in emitted if f["type"] == "assistant_message"] == ["answer to one"]
    assert not [f for f in emitted if f["type"] == "turn_merged"]
    assert [f["type"] for f in emitted if f["type"] == "done"] == ["done", "done"]


def test_real_agent_loop_delivers_the_interrupted_answer_when_the_follow_up_is_cancelled_late(monkeypatch):
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    later: dict = {}

    def _first(client, interrupted):
        async def _gen():
            yield mod.AssistantMessage(content=[mod.ToolUseBlock(id="t1", name="Bash", input={})])
            later["queue"].put_nowait({"type": "user_msg", "text": "two", "turn_id": "b", "mergeable": True})
            for _ in range(50):
                await asyncio.sleep(0)
            yield mod.UserMessage(content=[mod.ToolResultBlock(tool_use_id="t1", content="ok")])
            await interrupted.wait()
            later["queue"].put_nowait({"type": "cancel", "turn_id": "b"})
            later["queue"].put_nowait({"type": "_eof"})
            for _ in range(50):
                await asyncio.sleep(0)
            yield mod.AssistantMessage(content=[mod.TextBlock(text="answer so far")])
            yield mod.ResultMessage(usage={"input_tokens": 1, "output_tokens": 1})

        return _gen()

    _install_merge_client(monkeypatch, mod, _first)
    _run_frames(runner, [{"type": "user_msg", "text": "one", "turn_id": "a", "mergeable": True}], later=later)

    assert [f["content"] for f in emitted if f["type"] == "assistant_message"] == ["answer so far"]
    assert not [f for f in emitted if f["type"] == "turn_merged"]
    assert [f["type"] for f in emitted if f["type"] == "done"] == ["done", "done"]
    queries = [c for c in mod.ClaudeSDKClient.instances[-1].calls if c[0] == "query"]
    assert len(queries) == 1


def test_real_agent_loop_answers_queued_follow_ups_together(monkeypatch):
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    def _first(client, interrupted):
        async def _gen():
            await interrupted.wait()
            yield mod.ResultMessage()

        return _gen()

    _install_merge_client(monkeypatch, mod, _first)
    _run_frames(
        runner,
        [
            {"type": "user_msg", "text": "one", "turn_id": "a", "mergeable": True},
            {"type": "user_msg", "text": "two", "turn_id": "b", "mergeable": True},
            {"type": "user_msg", "text": "three", "turn_id": "c", "mergeable": True},
        ],
    )

    queries = [c[1] for c in mod.ClaudeSDKClient.instances[-1].calls if c[0] == "query"]
    assert queries == ["one", f"{runner.FOLLOW_UP_CUT_SHORT_NOTE}\n\ntwo\n\nthree"]
    assert [f["content"] for f in emitted if f["type"] == "assistant_message"] == ["both answered"]
    ends = [f["type"] for f in emitted if f["type"] in ("turn_merged", "done")]
    assert ends == ["turn_merged", "done", "done", "turn_merged", "done"]


def test_real_agent_loop_merges_follow_ups_only_within_one_persons_messages(monkeypatch):
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    monkeypatch.setattr(runner, "_emit", lambda frame: None)

    def _first(client, interrupted):
        async def _gen():
            for _ in range(50):
                await asyncio.sleep(0)
            yield mod.AssistantMessage(content=[mod.TextBlock(text="alice answered")])
            yield mod.ResultMessage()

        return _gen()

    def _msg(text: str, turn_id: str, group: str) -> dict:
        return {"type": "user_msg", "text": text, "turn_id": turn_id, "mergeable": True, runner.MERGE_GROUP: group}

    _install_merge_client(monkeypatch, mod, _first)
    _run_frames(
        runner,
        [
            _msg("one", "a", "alice@x"),
            _msg("bob two", "b", "bob@x"),
            _msg("bob three", "c", "bob@x"),
            _msg("alice four", "d", "alice@x"),
        ],
    )

    calls = mod.ClaudeSDKClient.instances[-1].calls
    assert [c[1] for c in calls if c[0] == "query"] == [
        "one",
        f"{runner.FOLLOW_UPS_QUEUED_NOTE}\n\nbob two\n\nbob three",
        "alice four",
    ]
    assert ("interrupt", None) not in calls


def test_real_agent_loop_survives_interrupt_induced_turn_exception(monkeypatch):
    """Some SDK/CLI builds surface a user interrupt as an exception out of
    receive_response(). That is the outcome the user asked for — it must not
    tear down the runner (which would kill the whole session); the loop keeps
    serving subsequent messages."""
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)

    interrupted = asyncio.Event()

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)
        self.turn = 0

        async def _interrupt():
            self.calls.append(("interrupt", None))
            interrupted.set()

        self.interrupt = _interrupt

        def _receive():
            self.turn += 1
            if self.turn == 1:

                async def _gen_interrupted():
                    yield mod.StreamEvent(
                        uuid="u1",
                        session_id="s1",
                        event={
                            "type": "content_block_delta",
                            "delta": {"type": "text_delta", "text": "long answer…"},
                        },
                    )
                    await interrupted.wait()
                    raise RuntimeError("interrupted by user")  # SDK surfaces Stop as an exception

                return _gen_interrupted()

            async def _gen_ok():
                yield mod.AssistantMessage(content=[mod.TextBlock(text="still alive")])
                yield mod.ResultMessage()

            return _gen_ok()

        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "one"})
        queue.put_nowait({"type": "cancel"})
        queue.put_nowait({"type": "user_msg", "text": "two"})
        queue.put_nowait({"type": "_eof"})
        # Must complete without raising — the interrupt-induced exception is
        # eaten, the runner keeps going and serves turn two.
        await asyncio.wait_for(runner._real_agent_loop(queue, Path("/tmp")), timeout=5)

    asyncio.run(_run())

    finals = [f["content"] for f in emitted if f["type"] == "assistant_message"]
    assert finals == ["still alive"]
    # Both turns closed out for the UI (done emitted from finally even on the
    # interrupted turn).
    assert len([f for f in emitted if f == {"type": "done"}]) == 2


def test_real_agent_loop_does_not_emit_done_on_genuine_crash(monkeypatch):
    """A turn that crashes WITHOUT a user interrupt must propagate the
    exception (amain's outer handler turns it into an `error` frame and the
    runner exits so the manager respawns) and must NOT emit `done` first —
    `done` clears the manager-side turn buffer needed to save the partial
    answer already streamed to the user (Devin Review on #975)."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)

    from app.chat import runner

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)

        def _receive():
            async def _gen_crash():
                yield mod.AssistantMessage(content=[mod.TextBlock(text="partial answer")])
                raise RuntimeError("SDK connection dropped")

            return _gen_crash()

        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "hi"})
        queue.put_nowait({"type": "_eof"})
        await runner._real_agent_loop(queue, Path("/tmp"))

    raised = None
    try:
        asyncio.run(_run())
    except RuntimeError as exc:
        raised = exc

    assert raised is not None and "SDK connection dropped" in str(raised)
    # The partial token was streamed to the UI before the crash...
    assert any(f.get("type") == "token" and f.get("text") == "partial answer" for f in emitted)
    # ...but `done` must never fire, or the manager clears the buffer that
    # would otherwise save this partial answer.
    assert {"type": "done"} not in emitted


def test_assistant_message_falls_back_to_streamed_deltas(monkeypatch):
    """If an SDK build streams the text via deltas but never delivers the
    final consolidated TextBlock, the persisted assistant_message must carry
    the delta text — not be empty while the live UI showed an answer."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)

    def _delta(text):
        return mod.StreamEvent(
            uuid="u1",
            session_id="s1",
            event={"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
        )

    script = [
        _delta("Hel"),
        _delta("lo"),
        # No AssistantMessage with a TextBlock — straight to turn end.
        mod.ResultMessage(usage={"input_tokens": 1, "output_tokens": 2}),
    ]
    emitted, _client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])

    final = next(f for f in emitted if f["type"] == "assistant_message")
    assert final["content"] == "Hello"


def test_tool_frames_carry_tool_use_id_and_text_blocks_join_with_blank_line(monkeypatch):
    """The manager's frame envelope overwrites ``id`` with ``chat_id:seq``,
    so tool pairing must ride the dedicated ``tool_use_id`` key on BOTH
    tool_call and tool_result frames. And prose segments bracketing tool
    calls must not be squashed together in the persisted assistant_message
    ("…tables.35" / "…znovu:Z MCP…")."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=False)

    script = [
        mod.AssistantMessage(
            content=[
                mod.TextBlock(text="Let me check."),
                mod.ToolUseBlock(id="toolu_123", name="Bash", input={"command": "agnes catalog"}),
            ]
        ),
        mod.UserMessage(content=[mod.ToolResultBlock(tool_use_id="toolu_123", content="35")]),
        mod.AssistantMessage(content=[mod.TextBlock(text="There are 35 tables.")]),
        mod.ResultMessage(),
    ]
    emitted, _client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "count tables"}])

    call = next(f for f in emitted if f["type"] == "tool_call")
    assert call["tool_use_id"] == "toolu_123"
    assert call["tool"] == "Bash"
    result = next(f for f in emitted if f["type"] == "tool_result")
    assert result["tool_use_id"] == "toolu_123"
    # `tool` is the NAME (the paired tool_call's value), never the pairing id.
    assert result["tool"] == "Bash"

    final = next(f for f in emitted if f["type"] == "assistant_message")
    assert final["content"] == "Let me check.\n\nThere are 35 tables."
    assert result["is_error"] is False, "a successful tool must say so explicitly"


def test_a_tool_result_for_an_unseen_call_omits_tool_rather_than_carry_the_id(monkeypatch):
    """A result whose call this process never saw (a resumed session) cannot
    name its tool. The field is left out — a client must never read an id
    out of the name slot again."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=False)
    script = [
        mod.UserMessage(content=[mod.ToolResultBlock(tool_use_id="toolu_orphan", content="x")]),
        mod.ResultMessage(),
    ]
    emitted, _client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "q"}])

    result = next(f for f in emitted if f["type"] == "tool_result")
    assert result["tool_use_id"] == "toolu_orphan"
    assert "tool" not in result


def test_a_failed_tool_result_carries_the_sdk_verdict(monkeypatch):
    """The SDK block already knows the tool failed; forwarding it spares the
    client a guess. Without this the UI sniffed the payload for a leading
    "error"/"traceback", so a real failure reading "Catalog Error: Table …
    does not exist" rendered with a success tick and folded itself shut.

    This is the NATIVE (docker) path — the engine provider sets the same
    field from its own `tool-output-error` event, so both producers agree."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=False)
    script = [
        mod.AssistantMessage(
            content=[
                mod.TextBlock(text="Trying."),
                mod.ToolUseBlock(id="toolu_9", name="Bash", input={"command": "agnes query 'SELECT * FROM nope'"}),
            ]
        ),
        mod.UserMessage(
            content=[
                mod.ToolResultBlock(
                    tool_use_id="toolu_9",
                    content="Catalog Error: Table with name nope does not exist!",
                    is_error=True,
                )
            ]
        ),
        mod.AssistantMessage(content=[mod.TextBlock(text="No such table.")]),
        mod.ResultMessage(),
    ]
    emitted, _client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "q"}])

    result = next(f for f in emitted if f["type"] == "tool_result")
    assert result["is_error"] is True
    # The failure is the TOOL's, not the turn's: the answer still completes.
    assert not result["result"].strip().lower().startswith("error"), (
        "this fixture exists because the text defeats the old leading-'error' heuristic"
    )
    assert next(f for f in emitted if f["type"] == "assistant_message")["content"].endswith("No such table.")


def test_idle_watchdog_interrupts_a_wedged_turn(monkeypatch):
    """A tool call that never returns must not wedge the turn forever: after
    AGNES_TURN_IDLE_SECONDS with no agent activity the watchdog emits an
    error frame, interrupts the turn, and the runner lives on to serve the
    next message."""
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    monkeypatch.setenv("AGNES_TURN_IDLE_SECONDS", "0.2")
    monkeypatch.setattr(runner, "_WEDGE_DRAIN_SECONDS", 0.2)

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)

    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)
        self.turn = 0

        def _receive():
            self.turn += 1
            if self.turn == 1:

                async def _gen_wedged():
                    yield mod.StreamEvent(
                        uuid="u1",
                        session_id="s1",
                        event={
                            "type": "content_block_delta",
                            "delta": {"type": "text_delta", "text": "querying…"},
                        },
                    )
                    await asyncio.Event().wait()

                return _gen_wedged()

            async def _gen_ok():
                yield mod.AssistantMessage(content=[mod.TextBlock(text="recovered")])
                yield mod.ResultMessage()

            return _gen_ok()

        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "one"})
        queue.put_nowait({"type": "user_msg", "text": "two"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(runner._real_agent_loop(queue, Path("/tmp")), timeout=10)

    asyncio.run(_run())

    errs = [f for f in emitted if f["type"] == "error"]
    assert errs and errs[0]["kind"] == "turn_idle_timeout"
    # The partial answer is emitted BEFORE the error (Devin review round 8):
    # `error` becomes a TERMINAL `RUN_ERROR` on the agent-session stream, and
    # both that stream and the `--jsonl` client stop consuming at it — after
    # it, the text the user had already watched stream never reaches the
    # response that produced it.
    types = [f["type"] for f in emitted]
    assert types.index("assistant_message") < types.index("error"), types
    client = mod.ClaudeSDKClient.instances[-1]
    assert ("interrupt", None) in client.calls
    # The wedged turn's partial text is persisted (the outer loop's `done`
    # clears the manager's turn buffer, so the watchdog must save it), and
    # turn 2 ran to completion.
    finals = [f["content"] for f in emitted if f["type"] == "assistant_message"]
    assert finals == ["querying…", "recovered"]
    assert len([f for f in emitted if f == {"type": "done"}]) == 2


def test_restore_context_appended_to_system_prompt(monkeypatch, tmp_path):
    """Everything the runner adds to the CLI's stock system prompt goes
    through ONE append slot (claude_code preset + append): the always-on
    ``next_actions`` trailer contract, plus the restored-conversation
    transcript when the manager staged one. They compose — an earlier shape
    had the restore branch own the slot outright, which is the seam where a
    second addition silently replaces the first."""
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    # Give the fake options dataclass a system_prompt field so the kwarg is
    # accepted and observable.
    import dataclasses

    fields = [
        (f, object, dataclasses.field(default=None))
        for f in (
            "permission_mode",
            "cwd",
            "setting_sources",
            "mcp_servers",
            "env",
            "settings",
            "hooks",
            "system_prompt",
        )
    ]
    fields.append(("include_partial_messages", bool, dataclasses.field(default=False)))
    mod.ClaudeAgentOptions = dataclasses.make_dataclass("ClaudeAgentOptions", fields)

    ctx_file = tmp_path / "agnes-context.md"
    ctx_file.write_text("## Restored conversation context\n\n**User:**\nolder question\n")
    monkeypatch.setattr(runner, "_CONTEXT_RESTORE_PATH", str(ctx_file))

    script = [mod.AssistantMessage(content=[mod.TextBlock(text="ok")]), mod.ResultMessage()]
    _emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])

    sp = client.options.system_prompt
    assert isinstance(sp, dict) and sp.get("type") == "preset" and sp.get("preset") == "claude_code"
    assert "older question" in sp.get("append", "")
    assert "```next_actions" in sp.get("append", ""), "the trailer contract must survive a restore"

    # Without the file → the contract alone, and no phantom transcript.
    monkeypatch.setattr(runner, "_CONTEXT_RESTORE_PATH", str(tmp_path / "absent.md"))
    _emitted2, client2 = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])
    sp2 = client2.options.system_prompt
    assert isinstance(sp2, dict) and sp2.get("preset") == "claude_code"
    assert "```next_actions" in sp2.get("append", "")
    assert "older question" not in sp2.get("append", "")


@pytest.mark.parametrize(
    ("public_url", "expected"),
    [("https://agnes.example.com", "https://agnes.example.com/settings"), ("", "`/settings`")],
)
def test_claude_code_tells_the_agent_to_build_person_links_on_the_public_url_not_the_relay(
    monkeypatch, public_url, expected
):
    import dataclasses

    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    fields = [
        (f, object, dataclasses.field(default=None))
        for f in (
            "permission_mode",
            "cwd",
            "setting_sources",
            "mcp_servers",
            "env",
            "settings",
            "hooks",
            "system_prompt",
        )
    ]
    fields.append(("include_partial_messages", bool, dataclasses.field(default=False)))
    mod.ClaudeAgentOptions = dataclasses.make_dataclass("ClaudeAgentOptions", fields)
    monkeypatch.setattr(runner, "_CONTEXT_RESTORE_PATH", "/nonexistent/agnes-context.md")
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:8765/agnes-api")
    monkeypatch.setenv("AGNES_SERVER_BASE", "http://127.0.0.1:8765")
    monkeypatch.setenv("AGNES_PUBLIC_URL", public_url)

    script = [mod.AssistantMessage(content=[mod.TextBlock(text="ok")]), mod.ResultMessage()]
    _emitted, client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])

    append = client.options.system_prompt["append"]
    assert expected in append
    assert "$AGNES_SERVER_BASE" in append
    assert "127.0.0.1:8765" not in append


def test_mcp_server_startup_warnings_name_every_server_that_did_not_connect():
    """Claude Code reports each configured MCP server's status in the `init`
    system message and otherwise drops a failed server silently — the agent
    simply runs without its tools. The runner has to say so on stderr (the
    sandbox log), or a broken `agnes mcp` (the live case: a sandbox image
    whose unpinned `mcp` resolved 2.x) stays invisible until someone notices
    the tools are gone."""
    from app.chat import runner

    data = {
        "type": "system",
        "subtype": "init",
        "mcp_servers": [
            {"name": "agnes", "status": "failed"},
            {"name": "agnes-wallet", "status": "connected"},
            {"name": "crm", "status": "needs-auth"},
        ],
    }
    warnings = runner._mcp_server_startup_warnings(data)
    assert len(warnings) == 2
    agnes = next(w for w in warnings if "'agnes'" in w)
    assert "failed" in agnes
    # The agnes server is the one whose loss costs every foundation and
    # passthrough tool; its line names the next diagnostic step.
    assert "agnes mcp" in agnes
    crm = next(w for w in warnings if "'crm'" in w)
    assert "needs-auth" in crm
    assert not any("agnes-wallet" in w for w in warnings)


def test_mcp_server_startup_warnings_quiet_when_all_connected_or_unreported():
    from app.chat import runner

    assert runner._mcp_server_startup_warnings({"mcp_servers": [{"name": "agnes", "status": "connected"}]}) == []
    assert runner._mcp_server_startup_warnings({}) == []
    # A malformed payload must never crash the turn loop it is read from.
    assert runner._mcp_server_startup_warnings({"mcp_servers": "garbage"}) == []
    assert runner._mcp_server_startup_warnings({"mcp_servers": [None, {"status": "failed"}]}) == []


def test_real_agent_loop_logs_an_mcp_server_that_failed_to_start(monkeypatch, capsys):
    """Wiring for the helper above: the `init` system message rides the first
    turn's `receive_response()` stream, and a non-connected server in it has
    to reach the sandbox log (stderr) without disturbing the turn itself."""
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [
        mod.SystemMessage(
            subtype="init",
            data={
                "type": "system",
                "subtype": "init",
                "mcp_servers": [
                    {"name": "agnes", "status": "failed"},
                    {"name": "agnes-wallet", "status": "connected"},
                ],
            },
        ),
        mod.AssistantMessage(content=[mod.TextBlock(text="ack")]),
        mod.ResultMessage(),
    ]
    emitted, _client = _run_real_agent_turn(monkeypatch, mod, script, [{"type": "user_msg", "text": "hi"}])

    err = capsys.readouterr().err
    assert "mcp server 'agnes' did not connect (status='failed')" in err
    assert "agnes-wallet" not in err
    # The turn still completes normally — the warning is a log line, not a frame.
    assert next(f for f in emitted if f["type"] == "assistant_message")["content"] == "ack"
    assert emitted[-1] == {"type": "done"}
    assert not any(f.get("type") == "error" for f in emitted)


def _result_with(mod, **fields):
    class _Result(mod.ResultMessage):
        def __init__(self):
            super().__init__(usage=fields.pop("usage", None))
            self.__dict__.update(fields)

    return _Result()


def _run_scripted_turns(monkeypatch, mod, scripts, frames_in):
    from app.chat import runner

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)
    orig_init = mod.ClaudeSDKClient.__init__
    mod.ClaudeSDKClient.instances.clear()

    def _init(self, options):
        orig_init(self, options)
        self.scripts = [list(s) for s in scripts]

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        for f in frames_in:
            queue.put_nowait(f)
        queue.put_nowait({"type": "_eof"})
        await runner._real_agent_loop(queue, Path("/tmp"))

    asyncio.run(_run())
    return emitted


def _frames_of(emitted, kind):
    return [f for f in emitted if f.get("type") == kind]


_CLEAN_RESULT = {
    "subtype": "success",
    "stop_reason": "end_turn",
    "terminal_reason": "completed",
    "num_turns": 2,
    "is_error": False,
}


def test_run_end_carries_an_explicit_zero_compaction_count(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [mod.AssistantMessage(content=[mod.TextBlock(text="hi")]), _result_with(mod, **_CLEAN_RESULT)]
    emitted = _run_scripted_turns(monkeypatch, mod, [script], [{"type": "user_msg", "text": "hi", "turn_id": "t1"}])

    assert _frames_of(emitted, "run_progress") == []
    (end,) = _frames_of(emitted, "run_end")
    assert end["turn_id"] == "t1"
    assert end["engine"] == "claude-code"
    assert end["final"] is True
    assert end["compactions"] == 0
    assert end["facts"]["compactions_complete"] is True
    assert end["facts"]["terminal_observed"] is True
    assert end["facts"]["stop_reason"] == "end_turn"
    assert emitted.index(end) == len(emitted) - 2
    assert emitted[-1] == {"type": "done"}


def test_each_compaction_emits_progress_and_the_final_frame_repeats_the_total(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [
        mod.SystemMessage(subtype="compact_boundary", data={}),
        mod.SystemMessage(subtype="compact_boundary", data={}),
        mod.AssistantMessage(content=[mod.TextBlock(text="hi")]),
        _result_with(mod, **_CLEAN_RESULT),
    ]
    emitted = _run_scripted_turns(monkeypatch, mod, [script], [{"type": "user_msg", "text": "hi", "turn_id": "t1"}])

    progress = _frames_of(emitted, "run_progress")
    assert [(f["seq"], f["compactions"], f["turn_id"]) for f in progress] == [(1, 1, "t1"), (2, 2, "t1")]
    (end,) = _frames_of(emitted, "run_end")
    assert end["seq"] == 3
    assert end["compactions"] == 2


def test_a_crash_after_a_compaction_keeps_the_count_and_marks_the_end_incomplete(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    from app.chat import runner

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)
    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)

        def _receive():
            async def _gen():
                yield mod.SystemMessage(subtype="compact_boundary", data={})
                raise RuntimeError("SDK connection dropped")

            return _gen()

        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "hi", "turn_id": "t1"})
        queue.put_nowait({"type": "_eof"})
        await runner._real_agent_loop(queue, Path("/tmp"))

    with pytest.raises(RuntimeError, match="SDK connection dropped"):
        asyncio.run(_run())

    assert [f["compactions"] for f in _frames_of(emitted, "run_progress")] == [1]
    (end,) = _frames_of(emitted, "run_end")
    assert end["compactions"] == 1
    assert end["facts"]["local_cause"] == "turn_crashed"
    assert end["facts"]["compactions_complete"] is False
    assert end["facts"]["terminal_observed"] is False
    assert {"type": "done"} not in emitted


def test_a_background_task_started_in_one_turn_is_still_pending_in_the_next(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    first = [
        mod.SystemMessage(subtype="task_started", data={"task_id": "bg1"}),
        _result_with(mod, **_CLEAN_RESULT),
    ]
    second = [
        mod.SystemMessage(subtype="task_updated", data={"task_id": "bg1", "patch": {"status": "killed"}}),
        _result_with(mod, **_CLEAN_RESULT),
    ]
    emitted = _run_scripted_turns(
        monkeypatch,
        mod,
        [first, second],
        [
            {"type": "user_msg", "text": "one", "turn_id": "t1"},
            {"type": "user_msg", "text": "two", "turn_id": "t2"},
        ],
    )

    ends = _frames_of(emitted, "run_end")
    assert [(e["turn_id"], e["facts"]["background_tasks_pending"]) for e in ends] == [("t1", 1), ("t2", 0)]


def test_a_task_notification_with_a_terminal_status_clears_the_pending_task(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [
        mod.SystemMessage(subtype="task_started", data={"task_id": "bg1"}),
        mod.SystemMessage(subtype="task_notification", data={"task_id": "bg1", "status": "completed"}),
        _result_with(mod, **_CLEAN_RESULT),
    ]
    emitted = _run_scripted_turns(monkeypatch, mod, [script], [{"type": "user_msg", "text": "hi", "turn_id": "t1"}])

    (end,) = _frames_of(emitted, "run_end")
    assert end["facts"]["background_tasks_pending"] == 0


def test_a_cancel_is_recorded_as_the_cause_although_the_sdk_reports_an_abort(monkeypatch):
    from app.chat import runner

    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    interrupted = asyncio.Event()
    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)
    orig_init = mod.ClaudeSDKClient.__init__

    def _init(self, options):
        orig_init(self, options)

        async def _interrupt():
            interrupted.set()

        self.interrupt = _interrupt

        def _receive():
            async def _gen():
                await interrupted.wait()
                yield _result_with(mod, subtype="success", terminal_reason="aborted_streaming", is_error=False)

            return _gen()

        self.receive_response = _receive

    monkeypatch.setattr(mod.ClaudeSDKClient, "__init__", _init)

    async def _run():
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "hi", "turn_id": "t1"})
        queue.put_nowait({"type": "cancel"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(runner._real_agent_loop(queue, Path("/tmp")), timeout=5)

    asyncio.run(_run())

    (end,) = _frames_of(emitted, "run_end")
    assert end["facts"]["local_cause"] == "cancel_requested"
    assert end["facts"]["terminal_reason"] == "aborted_streaming"


def test_the_first_local_cause_of_a_turn_wins(monkeypatch):
    from app.chat import runner

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)
    facts = runner.RunFacts()
    facts.begin_turn("t1")
    facts.note_cause("human_input_timeout")
    facts.note_cause("cancel_requested")
    facts.emit_end()
    assert emitted[0]["facts"]["local_cause"] == "human_input_timeout"


def test_the_result_of_an_injected_background_turn_is_not_attributed_to_the_run(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [_result_with(mod, origin={"kind": "task-notification"}, **_CLEAN_RESULT)]
    emitted = _run_scripted_turns(monkeypatch, mod, [script], [{"type": "user_msg", "text": "hi", "turn_id": "t1"}])

    (end,) = _frames_of(emitted, "run_end")
    assert end["facts"]["result_attributed"] is False
    assert end["facts"]["terminal_observed"] is False
    assert "stop_reason" not in end["facts"]
    assert "result_subtype" not in end["facts"]


def test_an_older_sdk_result_without_the_end_fields_reports_nulls_not_a_crash(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [mod.AssistantMessage(content=[mod.TextBlock(text="hi")]), mod.ResultMessage()]
    emitted = _run_scripted_turns(monkeypatch, mod, [script], [{"type": "user_msg", "text": "hi", "turn_id": "t1"}])

    (end,) = _frames_of(emitted, "run_end")
    assert end["facts"]["stop_reason"] is None
    assert end["facts"]["terminal_reason"] is None
    assert end["facts"]["result_subtype"] is None


def test_context_exhaustion_is_classified_without_forwarding_the_error_text(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [
        _result_with(
            mod,
            subtype="error_during_execution",
            is_error=True,
            errors=["Prompt is too long: the secret customer text was here"],
        )
    ]
    emitted = _run_scripted_turns(monkeypatch, mod, [script], [{"type": "user_msg", "text": "hi", "turn_id": "t1"}])

    (end,) = _frames_of(emitted, "run_end")
    assert end["facts"]["context_exhausted"] is True
    assert "secret customer text" not in json.dumps(end)


def test_a_turn_without_a_manager_turn_id_emits_no_run_frames(monkeypatch):
    mod = _make_fake_sdk(monkeypatch, with_stream_event=True)
    script = [mod.SystemMessage(subtype="compact_boundary", data={}), _result_with(mod, **_CLEAN_RESULT)]
    emitted = _run_scripted_turns(monkeypatch, mod, [script], [{"type": "user_msg", "text": "hi"}])

    assert _frames_of(emitted, "run_progress") == []
    assert _frames_of(emitted, "run_end") == []


def test_an_abandoned_stream_leaves_the_compaction_count_incomplete(monkeypatch):
    from app.chat import runner

    emitted: list = []
    monkeypatch.setattr(runner, "_emit", emitted.append)
    facts = runner.RunFacts()
    facts.begin_turn("t1")
    facts.stream_abandoned = True
    facts.emit_end()
    assert emitted[0]["facts"]["compactions_complete"] is False
    facts.begin_turn("t2")
    facts.emit_end()
    assert emitted[1]["facts"]["compactions_complete"] is True


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.timeout(150)
@pytest.mark.parametrize(("background", "stop_fails"), [(False, False), (True, False), (False, True)])
def test_real_sdk_bash_timeout_stops_only_expired_foreground_children(tmp_path, background, stop_fails):
    import shlex
    import signal
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    work = tmp_path / "work"
    work.mkdir()
    settings = work / ".claude"
    settings.mkdir()
    (settings / "settings.json").write_text(
        json.dumps({"env": {"BASH_DEFAULT_TIMEOUT_MS": "60000", "BASH_MAX_TIMEOUT_MS": "60000"}})
    )
    hook = settings / "pre_tool_use.py"
    hook.write_text('import json; print(json.dumps({"permissionDecision":"ask"}))')
    child_script = work / "child.py"
    child_script.write_text(
        "import os, pathlib, time\n"
        "try:\n"
        " os.setsid()\n"
        "except PermissionError:\n"
        " pass\n"
        "pathlib.Path('child.pid.tmp').write_text(str(os.getpid()))\n"
        "os.replace('child.pid.tmp', 'child.pid')\n"
        "while not pathlib.Path('release').exists():\n"
        " time.sleep(0.01)\n"
        "pathlib.Path('effect').write_text('finished')\n"
    )
    command = shlex.join([sys.executable, str(child_script)])

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            usage = {"input_tokens": 20, "output_tokens": 1}
            message = {
                "id": "msg_probe",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "finished"}],
                "model": payload.get("model"),
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": usage,
            }
            if "count_tokens" in self.path:
                body = json.dumps({"input_tokens": 20}).encode()
                content_type = "application/json"
            elif not payload.get("stream"):
                body = json.dumps(message).encode()
                content_type = "application/json"
            else:
                has_result = any(
                    isinstance(item.get("content"), list)
                    and any(block.get("type") == "tool_result" for block in item["content"])
                    for item in payload.get("messages", [])
                )
                args = {"command": command, "timeout": 60000, "run_in_background": background}
                block = (
                    {"type": "text", "text": ""}
                    if has_result
                    else {"type": "tool_use", "id": "deadline_tool", "name": "Bash", "input": {}}
                )
                delta = (
                    {"type": "text_delta", "text": "finished"}
                    if has_result
                    else {"type": "input_json_delta", "partial_json": json.dumps(args)}
                )
                events = [
                    ("message_start", {"message": {**message, "content": [], "stop_reason": None}}),
                    ("content_block_start", {"index": 0, "content_block": block}),
                    ("content_block_delta", {"index": 0, "delta": delta}),
                    ("content_block_stop", {"index": 0}),
                    (
                        "message_delta",
                        {"delta": {"stop_reason": "end_turn" if has_result else "tool_use"}, "usage": usage},
                    ),
                    ("message_stop", {}),
                ]
                body = "".join(
                    f"event: {kind}\ndata: {json.dumps({'type': kind, **value})}\n\n" for kind, value in events
                ).encode()
                content_type = "text/event-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def run():
        env = {
            "PATH": os.environ["PATH"],
            "PYTHONPATH": _PROJECT_ROOT,
            "ANTHROPIC_API_KEY": "sk-local-scripted-provider",
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "CLAUDE_CONFIG_DIR": str(tmp_path / "claude-config"),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "AGNES_PER_TOOL_CALL_SECONDS": "1",
            "AGNES_TURN_IDLE_SECONDS": "30",
        }
        code = (
            "import asyncio\nfrom pathlib import Path\nfrom app.chat import runner\n"
            "async def main():\n"
            " queue = await runner._stdin_lines()\n"
            " gate = runner.ApprovalGate(runner._emit, Path('.claude/pre_tool_use.py'), timeout_seconds=20)\n"
            " await runner._real_agent_loop(queue, Path.cwd(), gate=gate)\n"
            "asyncio.run(main())\n"
        )
        if stop_fails:
            code = (
                "import claude_agent_sdk\n"
                "async def fail_stop(self, task_id):\n"
                " raise ConnectionError('scripted control failure')\n"
                "claude_agent_sdk.ClaudeSDKClient.stop_task = fail_stop\n"
            ) + code
        stderr_path = work / "runner.stderr"
        stderr_file = stderr_path.open("wb")
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            code,
            cwd=work,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=stderr_file,
        )
        stderr_file.close()
        frames = []
        child_pid = None

        async def read_turn():
            async with asyncio.timeout(40):
                while True:
                    line = await proc.stdout.readline()
                    if not line and stop_fails:
                        return
                    assert line, stderr_path.read_text()
                    frame = json.loads(line)
                    frames.append(frame)
                    if frame["type"] == "approval_request":
                        assert not (work / "child.pid").exists()
                        proc.stdin.write(
                            (
                                json.dumps(
                                    {
                                        "type": "approval_decision",
                                        "request_id": frame["request_id"],
                                        "decision": "allow",
                                    }
                                )
                                + "\n"
                            ).encode()
                        )
                        await proc.stdin.drain()
                    if frame["type"] == "done":
                        return

        try:
            proc.stdin.write(
                (
                    json.dumps({"type": "user_msg", "text": "Run the probe", "model": "claude-sonnet-4-6"}) + "\n"
                ).encode()
            )
            await proc.stdin.drain()
            await read_turn()
            if stop_fails:
                exited = await _wait_until(lambda: proc.returncode is not None, timeout=20)
                assert exited, f"runner still alive after the failed stop: {frames}\n{stderr_path.read_text()}"
                assert await proc.wait() != 0
                assert not any(frame["type"] in ("done", "tool_result") for frame in frames), frames
                return
            assert await _wait_until(lambda: (work / "child.pid").exists(), timeout=3), (
                f"{frames}\n{stderr_path.read_text()}"
            )
            child_pid = int((work / "child.pid").read_text())
            result = next(frame for frame in frames if frame["type"] == "tool_result")
            assert bool(result.get("is_error")) is not background
            assert any(frame["type"] == "approval_resolved" for frame in frames)
            if background:
                os.kill(child_pid, 0)
                (work / "release").touch()
                assert await _wait_until(lambda: (work / "effect").exists(), timeout=3)
            else:
                assert await _wait_until(lambda: not _pid_alive(child_pid), timeout=3)
                (work / "release").touch()
                assert not (work / "effect").exists()
            frames.clear()
            proc.stdin.write((json.dumps({"type": "user_msg", "text": "Continue"}) + "\n").encode())
            await proc.stdin.drain()
            await read_turn()
            assert any(frame["type"] == "assistant_message" for frame in frames)
        finally:
            if child_pid is None and (work / "child.pid").exists():
                child_pid = int((work / "child.pid").read_text())
            if child_pid is not None:
                try:
                    os.kill(child_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.kill()
                await proc.wait()

    try:
        asyncio.run(run())
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def _pdf_with_payload(path, payload_bytes: int) -> None:
    import base64

    stream = f"% {base64.b64encode(os.urandom(payload_bytes)).decode()}\nBT /F1 12 Tf 72 720 Td (deck) Tj ET\n"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}endstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    body = "%PDF-1.4\n"
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(body.encode()))
        body += f"{number} 0 obj\n{obj}\nendobj\n"
    xref = len(body.encode())
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    body += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    body += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    path.write_text(body)


@pytest.mark.timeout(120)
def test_real_sdk_turn_survives_reading_a_pdf_over_one_mebibyte(tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    work = tmp_path / "work"
    (work / ".claude").mkdir(parents=True)
    (work / ".claude" / "pre_tool_use.py").write_text('import json; print(json.dumps({"permissionDecision":"allow"}))')
    deck = work / "deck.pdf"
    _pdf_with_payload(deck, 1_500_000)
    assert deck.stat().st_size > 1024 * 1024
    document_sizes: list[int] = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            usage = {"input_tokens": 20, "output_tokens": 1}
            message = {
                "id": "msg_probe",
                "type": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "read"}],
                "model": payload.get("model"),
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": usage,
            }
            if "count_tokens" in self.path:
                body = json.dumps({"input_tokens": 20}).encode()
                content_type = "application/json"
            elif not payload.get("stream"):
                body = json.dumps(message).encode()
                content_type = "application/json"
            else:
                has_result = any(
                    isinstance(item.get("content"), list)
                    and any(block.get("type") == "tool_result" for block in item["content"])
                    for item in payload.get("messages", [])
                )
                document_sizes.extend(
                    len(str((part.get("source") or {}).get("data", "")))
                    for item in payload.get("messages", [])
                    if isinstance(item.get("content"), list)
                    for block in item["content"]
                    if block.get("type") == "tool_result" and block.get("tool_use_id") == "read_deck"
                    for part in (block.get("content") if isinstance(block.get("content"), list) else [])
                    if part.get("type") == "document"
                )
                block = (
                    {"type": "text", "text": ""}
                    if has_result
                    else {"type": "tool_use", "id": "read_deck", "name": "Read", "input": {}}
                )
                delta = (
                    {"type": "text_delta", "text": "read"}
                    if has_result
                    else {"type": "input_json_delta", "partial_json": json.dumps({"file_path": str(deck)})}
                )
                events = [
                    ("message_start", {"message": {**message, "content": [], "stop_reason": None}}),
                    ("content_block_start", {"index": 0, "content_block": block}),
                    ("content_block_delta", {"index": 0, "delta": delta}),
                    ("content_block_stop", {"index": 0}),
                    (
                        "message_delta",
                        {"delta": {"stop_reason": "end_turn" if has_result else "tool_use"}, "usage": usage},
                    ),
                    ("message_stop", {}),
                ]
                body = "".join(
                    f"event: {kind}\ndata: {json.dumps({'type': kind, **value})}\n\n" for kind, value in events
                ).encode()
                content_type = "text/event-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    async def run():
        env = {
            "PATH": os.environ["PATH"],
            "PYTHONPATH": _PROJECT_ROOT,
            "ANTHROPIC_API_KEY": "sk-local-scripted-provider",
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}",
            "CLAUDE_CONFIG_DIR": str(tmp_path / "claude-config"),
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "AGNES_TURN_IDLE_SECONDS": "30",
        }
        code = (
            "import asyncio\nfrom pathlib import Path\nfrom app.chat import runner\n"
            "async def main():\n"
            " queue = await runner._stdin_lines()\n"
            " await runner._real_agent_loop(queue, Path.cwd())\n"
            "asyncio.run(main())\n"
        )
        stderr_path = tmp_path / "runner.stderr"
        with stderr_path.open("wb") as stderr_file:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                code,
                cwd=work,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=stderr_file,
                limit=1 << 26,
            )
        frames = []
        try:
            proc.stdin.write(
                (
                    json.dumps({"type": "user_msg", "text": "Look at the deck", "model": "claude-sonnet-4-6"}) + "\n"
                ).encode()
            )
            await proc.stdin.drain()
            async with asyncio.timeout(60):
                while not frames or frames[-1]["type"] != "done":
                    line = await proc.stdout.readline()
                    assert line, f"{frames}\n{stderr_path.read_text()}"
                    frames.append(json.loads(line))
            assert not [frame for frame in frames if frame["type"] == "error"], frames
            result = next(frame for frame in frames if frame["type"] == "tool_result")
            assert not result.get("is_error"), result
            assert max(document_sizes, default=0) > 1024 * 1024, document_sizes
        finally:
            proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except TimeoutError:
                proc.kill()
                await proc.wait()

    try:
        asyncio.run(run())
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
