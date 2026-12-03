from __future__ import annotations
import json
import os
import pathlib
import select
import subprocess
import sys
import time

REPO = pathlib.Path(__file__).resolve().parent.parent


def test_heavy_modules_are_not_loaded_by_importing_the_server():
    code = (
        "import sys, cli.mcp.server;"
        "print(sorted(m for m in ('duckdb','pyarrow','pandas','numpy','sqlalchemy') if m in sys.modules))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, timeout=60, check=True
    ).stdout.strip()
    assert out == "[]", f"importing cli.mcp.server loaded heavy modules: {out}"


def test_initialize_answers_quickly(tmp_path):
    env = {**os.environ, "AGNES_CONFIG_DIR": str(tmp_path), "PYTHONPATH": str(REPO)}
    p = subprocess.Popen(
        [sys.executable, "-m", "cli.main", "mcp", "serve"],
        cwd=REPO,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=env,
    )
    try:
        t0 = time.time()
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "0"},
            },
        }
        p.stdin.write(json.dumps(request) + "\n")
        p.stdin.flush()
        ready, _, _ = select.select([p.stdout], [], [], 15)
        took = time.time() - t0
        assert ready, "no initialize response within 15 s"
        assert json.loads(p.stdout.readline())["id"] == 1
    finally:
        p.kill()
        p.wait()
    assert took < BOUND_SECONDS, took


BOUND_SECONDS = 4.0


def test_copilot_can_initialize_after_its_discovery_probe(tmp_path, monkeypatch):
    from app.chat.runner import _agnes_mcp_servers

    monkeypatch.setenv("AGNES_HARNESS", "copilot")
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:9/agnes-api")
    server = _agnes_mcp_servers()["agnes"]
    env = {**os.environ, "AGNES_CONFIG_DIR": str(tmp_path), "PYTHONPATH": str(REPO)}
    env.pop("AGNES_HARNESS")
    client = {"name": "copilot", "version": "1"}
    requests = [
        {
            "id": 1,
            "method": "server/discover",
            "params": {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientInfo": client,
                    "io.modelcontextprotocol/clientCapabilities": {},
                }
            },
        },
        {
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": client},
        },
    ]
    result = subprocess.run(
        [sys.executable, "-m", "cli.main", *server["args"]],
        cwd=REPO,
        env={**env, **server["env"]},
        input="".join(json.dumps({"jsonrpc": "2.0", **request}) + "\n" for request in requests),
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    responses = {message["id"]: message for message in map(json.loads, result.stdout.splitlines())}
    assert responses[1]["error"]["code"] == -32601
    assert responses[2]["result"]["protocolVersion"] == "2025-11-25"


def _config_with(tmp_path, monkeypatch, body):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    if body is not None:
        (tmp_path / "config.yaml").write_text(body, encoding="utf-8")


def test_windows_fast_path_needs_the_server_token(tmp_path, monkeypatch):
    from cli import main as cli_main

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    _config_with(tmp_path, monkeypatch, None)
    assert cli_main._fast_path_allowed() is False
    _config_with(
        tmp_path,
        monkeypatch,
        "server: http://localhost:9\nserver_features:\n  server: http://localhost:9\n  accepts:\n    - session-gzip\n",
    )
    assert cli_main._fast_path_allowed() is False
    _config_with(
        tmp_path,
        monkeypatch,
        "server: http://localhost:9\nserver_features:\n  server: http://localhost:9\n  accepts:\n    - mcp-fast-start-windows\n",
    )
    assert cli_main._fast_path_allowed() is True


def test_windows_fast_path_treats_a_broken_config_as_not_enabled(tmp_path, monkeypatch):
    from cli import main as cli_main

    monkeypatch.setattr(sys, "platform", "win32")
    _config_with(tmp_path, monkeypatch, "- not\n- a mapping\n")
    assert cli_main._fast_path_allowed() is False
    _config_with(tmp_path, monkeypatch, "server_features: [unterminated\n")
    assert cli_main._fast_path_allowed() is False


def test_fast_path_declines_without_serving_on_windows_without_the_token(tmp_path, monkeypatch):
    import cli.mcp.server  # noqa: F401
    from cli import main as cli_main

    monkeypatch.setattr(sys, "platform", "win32")
    _config_with(tmp_path, monkeypatch, None)
    monkeypatch.setattr(sys, "argv", ["agnes", "mcp"])
    served: list[int] = []
    monkeypatch.setattr("cli.mcp.server.run", lambda: served.append(1))
    assert cli_main._stdio_server_fast_path() is False
    assert served == []
    _config_with(
        tmp_path,
        monkeypatch,
        "server: http://localhost:9\nserver_features:\n  server: http://localhost:9\n  accepts:\n    - mcp-fast-start-windows\n",
    )
    assert cli_main._stdio_server_fast_path() is True
    assert served == [1]


def test_fast_path_repairs_the_proxy_environment_before_serving(tmp_path, monkeypatch):
    import importlib.util
    import os

    import cli.mcp.server  # noqa: F401
    from cli import main as cli_main

    real = importlib.util.find_spec
    monkeypatch.setattr(
        importlib.util, "find_spec", lambda name, *a, **k: None if name == "socksio" else real(name, *a, **k)
    )
    for name in ("ALL_PROXY", "all_proxy", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALL_PROXY", "socks5h://127.0.0.1:1080")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "argv", ["agnes", "mcp"])
    seen: list[str | None] = []
    monkeypatch.setattr("cli.mcp.server.run", lambda: seen.append(os.environ.get("ALL_PROXY")))
    assert cli_main._stdio_server_fast_path() is True
    assert seen == [None]


def test_windows_fast_path_ignores_a_flag_read_from_another_server(tmp_path, monkeypatch):
    from cli import main as cli_main

    monkeypatch.setattr(sys, "platform", "win32")
    _config_with(
        tmp_path,
        monkeypatch,
        "server: http://localhost:9\nserver_features:\n  server: http://localhost:9\n  accepts:\n    - mcp-fast-start-windows\n",
    )
    monkeypatch.setenv("AGNES_SERVER", "https://other.example.com")
    assert cli_main._fast_path_allowed() is False
    monkeypatch.delenv("AGNES_SERVER")
    assert cli_main._fast_path_allowed() is True
