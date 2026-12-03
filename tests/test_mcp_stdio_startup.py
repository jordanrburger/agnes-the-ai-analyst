from __future__ import annotations
import json
import os
import pathlib
import select
import subprocess
import sys
import time

import pytest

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


@pytest.mark.parametrize(
    ("harness", "protocol", "errors", "startup_limit"),
    [
        pytest.param(None, "2025-03-26", {}, 4.0, id="default"),
        pytest.param("copilot", "2025-11-25", {1: -32601}, 15.0, id="copilot"),
    ],
)
def test_stdio_initializes_with_the_clients_protocol(tmp_path, monkeypatch, harness, protocol, errors, startup_limit):
    from app.chat.runner import _agnes_mcp_servers

    env = {**os.environ, "AGNES_CONFIG_DIR": str(tmp_path), "PYTHONPATH": str(REPO)}
    env.pop("AGNES_HARNESS", None)
    args = ["mcp", "serve"]
    client = {"name": harness or "t", "version": "1"}
    requests = []
    if harness:
        monkeypatch.setenv("AGNES_HARNESS", harness)
        monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:9/agnes-api")
        server = _agnes_mcp_servers()["agnes"]
        env.update(server["env"])
        args = server["args"]
        requests.append(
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
            }
        )
    requests.append(
        {
            "id": 2,
            "method": "initialize",
            "params": {"protocolVersion": protocol, "capabilities": {}, "clientInfo": client},
        }
    )
    started = time.monotonic()
    with subprocess.Popen(
        [sys.executable, "-m", "cli.main", *args],
        cwd=REPO,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as proc:
        try:
            responses = {}
            for request in requests:
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", **request}) + "\n")
                proc.stdin.flush()
                ready, _, _ = select.select([proc.stdout], [], [], 15)
                assert ready, f"no response to {request['method']}"
                response = json.loads(proc.stdout.readline())
                responses[response["id"]] = response
            elapsed = time.monotonic() - started
        finally:
            proc.kill()
    assert responses[2]["result"]["protocolVersion"] == protocol
    assert {key: value["error"]["code"] for key, value in responses.items() if "error" in value} == errors
    assert elapsed < startup_limit, elapsed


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
