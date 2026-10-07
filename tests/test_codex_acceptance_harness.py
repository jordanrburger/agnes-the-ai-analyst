from __future__ import annotations

import http.server
import json
import subprocess
import threading
import time

import httpx
import pytest

from tests.remote.codex._cli_install import CliInstall, CliUnavailable, install_cli
from tests.remote.codex._driver import CodexDriver, parse_exec
from tests.remote.codex._env import isolated_env, read_invocations, write_logging_launcher
from tests.remote.codex._fake_model import FakeModel, mcp_call, shell_call
from tests.remote.codex.conftest import find_codex
from tests.remote.codex.record_manual import main as record_manual


def test_env_scrubs_claude_and_anthropic_and_isolates_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "leak")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://leak")
    monkeypatch.setenv("OPENAI_API_KEY", "leak")
    env = isolated_env(tmp_path, extra_path=[tmp_path / "bin"])
    assert not [k for k in env if k.startswith(("CLAUDE", "ANTHROPIC", "OPENAI"))]
    assert env["HOME"] == str(tmp_path / "home")
    assert env["CODEX_HOME"] == str(tmp_path / "home" / ".codex")
    assert env["AGNES_CONFIG_DIR"] == str(tmp_path / "home" / ".config" / "agnes")
    assert env["PATH"].split(":")[0] == str(tmp_path / "bin")


def test_logging_launcher_records_each_call_and_passes_through(tmp_path):
    real = tmp_path / "real.sh"
    real.write_text('#!/bin/sh\necho ran "$@"\n')
    real.chmod(0o755)
    log = tmp_path / "it's calls.jsonl"
    launcher = tmp_path / "bin" / "agnes"
    write_logging_launcher(launcher, real, log)
    out = subprocess.run([str(launcher), "push", "--quiet", "a b"], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "ran push --quiet a b"
    rows = read_invocations(log)
    assert rows[0]["args"] == ["push", "--quiet", "a b"]
    assert rows[0]["ts"] > 0 and "parent" in rows[0]


def test_fake_model_serves_steps_in_order_then_finishes(tmp_path):
    model = FakeModel(tmp_path, [shell_call("echo 1"), mcp_call("agnes", "disk_info", {})])
    try:
        url = f"http://127.0.0.1:{model.port}/v1/responses"
        first = httpx.post(url, json={"input": []}).text
        assert "exec_command" in first
        second = httpx.post(url, json={"input": [{"type": "custom_tool_call_output", "output": "x"}]}).text
        assert "mcp__agnes__disk_info" in second
        done = httpx.post(url, json={"input": [{"type": "a_output"}, {"type": "b_output", "output": "y"}]}).text
        assert "E2E-DONE" in done
        assert model.tool_outputs() == [json.dumps(None), json.dumps("y")]
    finally:
        model.stop()


def test_driver_kills_the_process_group_on_timeout(tmp_path):
    sleeper = tmp_path / "sleeper.sh"
    sleeper.write_text("#!/bin/sh\nsleep 30 &\nsleep 30\n")
    sleeper.chmod(0o755)
    drv = CodexDriver(tmp_path / "root", sleeper, CliInstall(bin=sleeper, version="0"), "http://127.0.0.1:9")
    started = time.time()
    result = drv._run([str(sleeper)], cwd=None, timeout=2)
    assert result.returncode == -9 and "[timeout]" in result.stderr
    assert time.time() - started < 10
    drv.close()
    assert not (tmp_path / "root").exists()


def test_parse_exec_reads_thread_answer_usage_and_command_output():
    stdout = "\n".join(
        json.dumps(e)
        for e in (
            {"type": "thread.started", "thread_id": "t1"},
            {"type": "item.completed", "item": {"type": "command_execution", "aggregated_output": "42\n"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "The answer is 42"}},
            {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}},
        )
    )
    run = parse_exec(subprocess.CompletedProcess([], 0, stdout + "\nnot json\n", ""), ["earlier"])
    assert run.thread_id == "t1"
    assert run.answer == "The answer is 42"
    assert run.usage["input_tokens"] == 10
    assert run.tool_outputs == ["earlier", "42\n"]


def _serve(body: dict):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            raw = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_cli_install_reports_an_instance_without_a_wheel(tmp_path):
    server = _serve({"version": None, "wheel_filename": None})
    try:
        with pytest.raises(CliUnavailable, match="names no wheel"):
            install_cli(f"http://127.0.0.1:{server.server_address[1]}", tmp_path)
    finally:
        server.shutdown()


def test_cli_install_reports_an_unreachable_instance(tmp_path):
    with pytest.raises(CliUnavailable, match="unreadable"):
        install_cli("http://127.0.0.1:9", tmp_path)


def test_find_codex_explains_a_missing_or_old_binary(tmp_path):
    path, reason = find_codex(str(tmp_path / "nope"))
    assert path is None and "not found" in reason
    old = tmp_path / "codex"
    old.write_text("#!/bin/sh\necho codex-cli 0.120.0\n")
    old.chmod(0o755)
    path, reason = find_codex(str(old))
    assert path is None and "need >= 0.159" in reason
    new = tmp_path / "codex-new"
    new.write_text("#!/bin/sh\necho codex-cli 0.159.2\n")
    new.chmod(0o755)
    path, version = find_codex(str(new))
    assert path == new and version == "0.159.2"


def test_record_manual_appends_a_manual_row_and_keeps_existing_rows(tmp_path, monkeypatch, capsys):
    results = tmp_path / "out" / "results.json"
    existing = {"id": "tests/remote/codex/test_00_smoke.py::test_x", "state": "passed", "client": "codex-cli"}
    results.parent.mkdir()
    results.write_text(json.dumps({"meta": {"target": "https://example.com"}, "results": [existing]}))
    monkeypatch.setenv("AGNES_RC_CODEX_RESULTS", str(results))
    argv = ["--scenario", "D.2", "--state", "passed", "--area", "7", "--note", "hooks ran", "--evidence", "a.png"]
    assert record_manual(argv) == 0
    assert record_manual([*argv[:3], "failed", "--note", "re-run"]) == 0
    assert record_manual(["--scenario", "D.V1", "--state", "skipped", "--client", "codex-cli", "--area", "9"]) == 0
    data = json.loads(results.read_text())
    assert data["meta"] == {"target": "https://example.com"}
    assert data["results"][0] == existing
    rows = {r["id"]: r for r in data["results"][1:]}
    assert set(rows) == {"manual::codex-desktop::D.2", "manual::codex-cli::D.V1"}
    desktop = rows["manual::codex-desktop::D.2"]
    assert desktop["state"] == "failed" and desktop["reason"] == "re-run" and desktop["client"] == "codex-desktop"
    assert rows["manual::codex-cli::D.V1"]["area"] == 9
    assert "manual::codex-cli::D.V1" in capsys.readouterr().out


def test_record_manual_creates_the_results_file(tmp_path, monkeypatch):
    results = tmp_path / "fresh" / "results.json"
    monkeypatch.setenv("AGNES_RC_CODEX_RESULTS", str(results))
    record_manual(["--scenario", "D.1", "--state", "known_issue", "--evidence", "s1.png", "s2.png"])
    row = json.loads(results.read_text())["results"][0]
    assert row["id"] == "manual::codex-desktop::D.1"
    assert row["evidence"]["files"] == ["s1.png", "s2.png"] and row["duration_s"] is None


def test_launcher_records_its_pid(tmp_path):
    real = tmp_path / "real.sh"
    real.write_text("#!/bin/sh\necho $$\n")
    real.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    launcher = tmp_path / "bin" / "agnes"
    write_logging_launcher(launcher, real, log)
    out = subprocess.run([str(launcher), "x"], capture_output=True, text=True, check=True)
    assert read_invocations(log)[0]["pid"] == int(out.stdout.strip())


def test_close_waits_for_detached_children_then_kills_them(tmp_path):
    drv = CodexDriver(tmp_path / "root", tmp_path, CliInstall(bin=tmp_path, version="0"), "http://127.0.0.1:9")
    child = subprocess.Popen(["sleep", "30"], start_new_session=True)
    drv.log.write_text(json.dumps({"ts": 0, "pid": child.pid, "parent": "", "args": ["push"]}) + "\n")
    started = time.time()
    drv.close(grace_s=1)
    assert child.wait(timeout=5) != 0
    assert time.time() - started < 10


def test_agnes_input_reaches_stdin_not_argv(tmp_path):
    echo = tmp_path / "cat.sh"
    echo.write_text('#!/bin/sh\necho args="$*"\ncat\n')
    echo.chmod(0o755)
    drv = CodexDriver(tmp_path / "root", echo, CliInstall(bin=echo, version="0"), "http://127.0.0.1:9")
    out = drv.agnes("auth", "import-token", input="secret-value\n")
    assert "secret-value" in out.stdout and "args=auth import-token" in out.stdout
    assert all("secret-value" not in " ".join(r["args"]) for r in drv.invocations())
    drv.close(grace_s=0)


def test_git_credential_is_split_out_of_the_url():
    from tests.remote.codex.test_06_features import _split_credential

    clean, env = _split_credential("https://x-token:s3cret@agnes.example.com:8443/git/app.git")
    assert clean == "https://agnes.example.com:8443/git/app.git"
    assert env == {"CODEX_GIT_USER": "x-token", "CODEX_GIT_PASS": "s3cret"}


def test_results_plugin_marks_a_teardown_failure_and_writes_an_empty_selected_run(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from tests.remote.codex._results import ResultsPlugin

    monkeypatch.setenv("AGNES_RC_CODEX_RESULTS", str(tmp_path / "results.json"))
    plugin = ResultsPlugin({"target": "t"})
    plugin.rows["n"] = {"id": "n", "state": "passed", "reason": None}
    item = SimpleNamespace(nodeid="n", get_closest_marker=lambda name: name == "codex" or None)
    report = SimpleNamespace(when="teardown", failed=True, skipped=False, longrepr="boom", outcome="failed")
    hook = plugin.pytest_runtest_makereport(item, None)
    next(hook)
    try:
        hook.send(SimpleNamespace(get_result=lambda: report))
    except StopIteration:
        pass
    assert plugin.rows["n"]["state"] == "failed" and "teardown failed" in plugin.rows["n"]["reason"]

    (tmp_path / "results.json").write_text(json.dumps({"results": [{"id": "old"}, {"id": "manual::x"}]}))
    empty = ResultsPlugin({"target": "t"})
    empty.pytest_collection_finish(SimpleNamespace(items=[item]))
    empty.pytest_sessionfinish(None)
    assert [r["id"] for r in json.loads((tmp_path / "results.json").read_text())["results"]] == ["manual::x"]
