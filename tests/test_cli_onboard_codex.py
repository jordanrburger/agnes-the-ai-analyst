"""`agnes onboard --client <id>` — Codex (and Claude Code) selection.

The Claude-only default must keep behaving as before (covered by
``tests/test_cli_onboard.py``); these tests pin the multi-client additions:
per-client preflight, ``--client`` reaching ``agnes init``, the user-level
``agnes global enable --client`` step, and the client-aware handoff.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import cli.commands.global_scope as gs_module
import cli.commands.onboard as onb
from cli.commands.onboard import onboard_app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def _contain_update_check_switch(monkeypatch):
    monkeypatch.delenv("AGNES_NO_UPDATE_CHECK", raising=False)


@pytest.fixture
def harness(monkeypatch, tmp_path):
    """Everything around the init/global steps stubbed; binaries on PATH are configurable."""
    state = {"on_path": {"git", "codex"}, "cli_calls": [], "init_kwargs": []}

    monkeypatch.setattr(onb.shutil, "which", lambda name: f"/usr/bin/{name}" if name in state["on_path"] else None)
    monkeypatch.setattr(onb, "_bootstrap_token_path", lambda: tmp_path / "no-bootstrap-token")
    monkeypatch.setattr("cli.commands.init.init", lambda **kw: state["init_kwargs"].append(kw))

    def _run_cli(args, **kw):
        state["cli_calls"].append(list(args))
        return 0, ""

    monkeypatch.setattr(onb, "_run_cli", _run_cli)
    monkeypatch.setattr(onb, "_step_catalog", lambda **kw: {"step": "catalog", "status": "ok", "detail": "stub"})
    monkeypatch.setattr(
        onb, "_step_marketplace", lambda **kw: {"step": "marketplace", "status": "ok", "detail": "stub"}
    )
    monkeypatch.setattr(onb, "_step_diagnose", lambda **kw: {"step": "diagnose", "status": "ok", "detail": "stub"})
    monkeypatch.setattr(onb, "_fetch_connectors", list)
    monkeypatch.setattr(onb, "_resolve_server_url", lambda explicit: explicit or "https://agnes.example.com")
    monkeypatch.setattr(onb, "_resolve_onboard_credential", lambda **kw: onb.AUTH_SAVED)
    monkeypatch.setattr(onb, "_mark_onboarded", lambda **kw: None)
    state["workspace"] = tmp_path
    return state


def test_codex_only_needs_no_claude_and_runs_init_and_global_enable(harness):
    result = runner.invoke(onboard_app, ["--workspace", str(harness["workspace"]), "--client", "codex", "--json"])
    assert result.exit_code == 0, result.output
    assert len(harness["init_kwargs"]) == 1
    assert harness["init_kwargs"][0]["client"] == ["codex"]
    assert ["global", "enable", "--client", "codex"] in harness["cli_calls"]
    report = json.loads(result.output)
    steps = {r["step"]: r for r in report["steps"]}
    assert steps["preflight"]["status"] == "ok"
    assert "codex" in steps["preflight"]["detail"] and "claude" not in steps["preflight"]["detail"]
    assert steps["global"]["status"] == "ok"
    assert report["overall"] == "ok"
    assert "/hooks" in report["next"]
    assert "claude" not in report["next"]


def test_default_still_requires_claude_and_skips_global(harness):
    result = runner.invoke(onboard_app, ["--workspace", str(harness["workspace"]), "--json"])
    assert result.exit_code == 0, result.output
    assert harness["init_kwargs"][0]["client"] is None
    assert not any(c[:2] == ["global", "enable"] for c in harness["cli_calls"])
    report = json.loads(result.output)
    steps = {r["step"]: r for r in report["steps"]}
    assert steps["preflight"]["status"] == "failed"
    assert "claude" in steps["preflight"]["detail"]
    assert "global" not in steps


def test_both_clients_are_passed_through_in_order(harness):
    harness["on_path"].add("claude")
    result = runner.invoke(
        onboard_app,
        ["--workspace", str(harness["workspace"]), "--client", "claude-code", "--client", "codex", "--json"],
    )
    assert result.exit_code == 0, result.output
    assert harness["init_kwargs"][0]["client"] == ["claude-code", "codex"]
    assert ["global", "enable", "--client", "claude-code", "--client", "codex"] in harness["cli_calls"]
    report = json.loads(result.output)
    assert "claude" in report["next"] and "/hooks" in report["next"]


def test_unknown_client_is_refused(harness):
    result = runner.invoke(onboard_app, ["--workspace", str(harness["workspace"]), "--client", "emacs"])
    assert result.exit_code == 2
    assert harness["init_kwargs"] == []


def test_a_failed_global_enable_is_reported_not_fatal(harness, monkeypatch):
    monkeypatch.setattr(onb, "_run_cli", lambda args, **kw: (3, ""))
    result = runner.invoke(onboard_app, ["--workspace", str(harness["workspace"]), "--client", "codex", "--json"])
    assert result.exit_code == 0
    report = json.loads(result.output)
    steps = {r["step"]: r for r in report["steps"]}
    assert steps["global"]["status"] == "failed"
    assert "agnes global enable --client codex" in steps["global"]["detail"]
    assert report["overall"] == "degraded"


def test_codex_install_hint_names_the_package():
    assert "@openai/codex" in onb._install_hint("codex")


def test_preflight_lists_only_what_the_selected_clients_need(monkeypatch):
    monkeypatch.setattr(onb.shutil, "which", lambda name: None)
    detail = onb._step_preflight(["codex"])["detail"]
    assert "codex" in detail and "claude" not in detail
    detail = onb._step_preflight(["claude-code", "codex"])["detail"]
    assert "claude" in detail and "codex" in detail


def test_initialized_workspace_gets_the_new_client_added(monkeypatch, tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "init-complete").write_text("", encoding="utf-8")
    monkeypatch.setattr(onb, "_run_update", lambda: {"steps": []})
    seen: list[tuple] = []
    monkeypatch.setattr(
        "cli.commands.init._finalize_clients",
        lambda workspace, server_url, selected, version: seen.append((workspace, selected)),
    )
    rows = onb._step_init(tmp_path, server_url="https://agnes.example.com", quiet=True, clients=["codex"])
    assert seen == [(tmp_path, ["claude-code", "codex"])]
    assert "added codex" in rows[0]["detail"]
    monkeypatch.setattr("cli.clients.workspace_clients", lambda ws: ["claude-code", "codex"])
    seen.clear()
    onb._step_init(tmp_path, server_url="https://agnes.example.com", quiet=True, clients=["codex"])
    assert seen == []


def test_global_enable_on_a_machine_without_claude_targets_only_codex(monkeypatch, tmp_path):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / "config.yaml").write_text("server: http://localhost:9\n", encoding="utf-8")
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setattr(gs_module, "_claude_cmd", lambda: None)
    monkeypatch.setattr(gs_module, "get_token", lambda: "pat")
    monkeypatch.setattr(gs_module, "_verify_credentials", lambda: True)
    seen: dict = {}

    def _converge(**kw):
        seen.update(kw)

    monkeypatch.setattr(gs_module, "run_convergence", _converge)
    result = runner.invoke(gs_module.global_app, ["enable", "--client", "codex"])
    assert result.exit_code == 0, result.output
    assert seen["clients"] == ["codex"]
    assert Path(cfg_dir / "config.yaml").read_text(encoding="utf-8").count("codex") >= 1
