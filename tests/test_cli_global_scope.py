"""`agnes global` command group (spec §6). All state isolated: AGNES_CONFIG_DIR
+ patched user paths + recorded subprocess.run — no real `claude`, no network."""

import json
import os
import subprocess
import time

import pytest
import yaml

import cli.commands.global_scope as gs_module
from cli.lib.user_scope import GLOBAL_CONTEXT_HOOK_CMD, GLOBAL_UPDATE_HOOK_CMD
from tests._cli import CliRunner
from tests._marketplace_clone import use_clone


class _Recorder:
    def __init__(self):
        self.calls: list[list[str]] = []
        self.scripts: list[tuple[tuple[str, ...], subprocess.CompletedProcess]] = []

    def run(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        for prefix, scripted in sorted(self.scripts, key=lambda s: -len(s[0])):
            if tuple(cmd[: len(prefix)]) == prefix:
                return scripted
        return subprocess.CompletedProcess(args=list(cmd), returncode=0, stdout="", stderr="")


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "agnes-cfg"
    cfg_dir.mkdir()
    (cfg_dir / "token.json").write_text(json.dumps({"access_token": "pat", "email": "t@example.com"}), encoding="utf-8")
    (cfg_dir / "config.yaml").write_text(
        "server: http://localhost:9\nworkspace_root: " + str(tmp_path / "ws") + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg_dir))
    (tmp_path / "ws" / ".claude").mkdir(parents=True)
    (tmp_path / "ws" / ".claude" / "init-complete").write_text("x\n", encoding="utf-8")

    claude_md = tmp_path / "user-claude" / "CLAUDE.md"
    settings = tmp_path / "user-claude" / "settings.json"
    monkeypatch.setattr("cli.lib.user_scope.user_claude_md_path", lambda: claude_md)
    monkeypatch.setattr("cli.lib.user_scope.user_settings_path", lambda: settings)
    monkeypatch.setattr(gs_module, "user_claude_md_path", lambda: claude_md)

    clone = tmp_path / "marketplace"
    (clone / ".git").mkdir(parents=True)
    (clone / ".claude-plugin").mkdir(parents=True)
    (clone / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "agnes", "plugins": [{"name": "alpha", "source": "./plugins/alpha", "version": "1.0.0"}]}),
        encoding="utf-8",
    )
    import cli.commands.refresh_marketplace as rm_module

    use_clone(monkeypatch, clone)

    agnes_bin = tmp_path / "bin" / "agnes"
    agnes_bin.parent.mkdir(parents=True, exist_ok=True)
    agnes_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    rec = _Recorder()
    monkeypatch.setattr(rm_module.subprocess, "run", rec.run)
    monkeypatch.setattr(gs_module.subprocess, "run", rec.run)
    monkeypatch.setattr(rm_module.shutil, "which", lambda n: "claude" if n == "claude" else None)
    monkeypatch.setattr(gs_module.shutil, "which", lambda n: {"claude": "claude", "agnes": str(agnes_bin)}.get(n))
    rec.scripts.append(
        (
            ("claude", "plugin", "list", "--json"),
            subprocess.CompletedProcess(args=[], returncode=0, stdout="[]", stderr=""),
        )
    )
    rec.scripts.append(
        (
            ("claude", "mcp", "get"),
            # The real not-found response, not just "rc=1". `claude mcp get`
            # exits non-zero both when the name is unknown and when the entry
            # exists but its server will not start, and `_mcp_entry_info` tells
            # those apart by this message — so a bare rc=1 with empty output
            # means "the probe did not answer", and every convergence test
            # using it was silently exercising the ambiguous branch.
            subprocess.CompletedProcess(
                args=[],
                returncode=1,
                stdout='No MCP server named "agnes". Configured servers: other\n',
                stderr="",
            ),
        )
    )
    monkeypatch.setattr(gs_module, "_verify_credentials", lambda: True)
    monkeypatch.setattr("cli.lib.server_features.fetch_server_features", lambda: None)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return {
        "rec": rec,
        "claude_md": claude_md,
        "settings": settings,
        "cfg_dir": cfg_dir,
        "agnes_bin": agnes_bin,
        "clone": clone,
    }


def test_enable_converges_all_artifacts(env):
    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 0, result.output
    rec = env["rec"]
    assert ["claude", "plugin", "install", "alpha@agnes", "--scope", "user"] in rec.calls
    mcp_adds = [c for c in rec.calls if c[:3] == ["claude", "mcp", "add"]]
    assert mcp_adds and "--scope" in mcp_adds[0] and "user" in mcp_adds[0] and mcp_adds[0][-1] == "mcp"
    assert env["claude_md"].exists()
    cfg = json.loads(env["settings"].read_text(encoding="utf-8"))
    cmds = [h["command"] for entry in cfg["hooks"]["SessionStart"] for h in entry["hooks"]]
    assert cmds == [
        GLOBAL_UPDATE_HOOK_CMD,
        GLOBAL_CONTEXT_HOOK_CMD,
    ], "update + context hooks installed by default (spec §13.2)"
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf["global_scope"] is True and conf["global_hook"] is True


def test_enable_no_hook(env):
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--no-hook"])
    assert result.exit_code == 0, result.output
    assert not env["settings"].exists() or "hooks" not in json.loads(env["settings"].read_text(encoding="utf-8"))
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf["global_hook"] is False

    status = CliRunner().invoke(gs_module.global_app, ["status", "--json"])
    rows = {row["artifact"]: row["state"] for row in json.loads(status.output)["artifacts"]}
    assert rows["hook"] == "disabled" and rows["context"] == "disabled"


def test_enable_twice_idempotent(env):
    CliRunner().invoke(gs_module.global_app, ["enable"])
    md_before = env["claude_md"].read_text(encoding="utf-8")
    settings_before = env["settings"].read_text(encoding="utf-8")
    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 0
    assert env["claude_md"].read_text(encoding="utf-8") == md_before
    assert env["settings"].read_text(encoding="utf-8") == settings_before


def test_enable_json_report(env):
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--json"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    stages = {row["stage"] for row in doc["report"]}
    assert {"plugins", "mcp", "rails", "hook", "flag"} <= stages


def test_disable_reverts_exactly(env):
    CliRunner().invoke(gs_module.global_app, ["enable"])
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=f"agnes:\n  Scope: User config (available in all your projects)\n  Command: {env['agnes_bin']}\n  Args: mcp\n",
                stderr="",
            ),
        ),
    )
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "plugin", "list", "--json"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout='[{"id": "alpha@agnes", "version": "1.0.0", "projectPath": null, "scope": "user"}]',
                stderr="",
            ),
        ),
    )
    result = CliRunner().invoke(gs_module.global_app, ["disable"])
    assert result.exit_code == 0, result.output
    rec = env["rec"]
    assert ["claude", "plugin", "uninstall", "alpha@agnes", "--scope", "user"] in rec.calls
    assert any(c[:3] == ["claude", "mcp", "remove"] and "user" in c for c in rec.calls)
    assert not env["claude_md"].exists() or "agnes-global" not in env["claude_md"].read_text(encoding="utf-8")
    cfg = json.loads(env["settings"].read_text(encoding="utf-8"))
    assert not any(cfg.get("hooks", {}).get("SessionStart", []))
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf["global_scope"] is False


def test_disable_leaves_foreign_mcp_entry(env):
    CliRunner().invoke(gs_module.global_app, ["enable"])
    env["rec"].calls.clear()
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="agnes:\n  Scope: User config (available in all your projects)\n  Command: /usr/bin/somethingelse\n  Args: serve\n",
                stderr="",
            ),
        ),
    )
    result = CliRunner().invoke(gs_module.global_app, ["disable"])
    assert result.exit_code == 0
    assert not any(c[:3] == ["claude", "mcp", "remove"] for c in env["rec"].calls)


def test_status_reports_each_artifact(env):
    CliRunner().invoke(gs_module.global_app, ["enable"])
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=f"agnes:\n  Scope: User config (available in all your projects)\n  Command: {env['agnes_bin']}\n  Args: mcp\n",
                stderr="",
            ),
        ),
    )
    result = CliRunner().invoke(gs_module.global_app, ["status", "--json"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.output)
    rows = {row["artifact"]: row["state"] for row in doc["artifacts"]}
    assert rows["rails"] == "ok"
    assert rows["hook"] == "ok"
    assert rows["context"] == "ok"
    assert rows["flag"] == "ok"
    assert rows["mcp"] == "ok"
    assert "plugins" in rows


def test_enable_and_status_name_the_anchored_workspace_and_flag_it_once_gone(env, tmp_path):
    workspace = str((tmp_path / "ws").resolve())
    assert workspace in CliRunner().invoke(gs_module.global_app, ["enable"]).output

    def workspace_row() -> dict:
        result = CliRunner().invoke(gs_module.global_app, ["status", "--json"])
        return next(r for r in json.loads(result.output)["artifacts"] if r["artifact"] == "workspace")

    row = workspace_row()
    assert row["state"] == "ok"
    assert row["detail"] == workspace
    (tmp_path / "ws" / ".claude" / "init-complete").unlink()
    assert workspace_row()["state"] == "drifted"
    assert workspace in CliRunner().invoke(gs_module.global_app, ["enable"]).output


def test_same_name_foreign_mcp_with_mcp_args_is_not_ours(env):
    """Review finding: the ours-detection must key on the command BASENAME,
    not on the literal 'agnes' (always present — it is the lookup name)."""
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="agnes:\n  Scope: User config (available in all your projects)\n  Command: /usr/bin/other-tool\n  Args: mcp\n",
                stderr="",
            ),
        ),
    )
    state, cmd, _failure = gs_module._mcp_entry_info()
    assert state == "foreign"
    result = CliRunner().invoke(gs_module.global_app, ["disable"])
    assert result.exit_code == 0
    assert not any(c[:3] == ["claude", "mcp", "remove"] for c in env["rec"].calls)


def test_status_drifted_when_registered_binary_missing(env):
    CliRunner().invoke(gs_module.global_app, ["enable"])
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="agnes:\n  Scope: User config (available in all your projects)\n  Command: /gone/away/agnes\n  Args: mcp\n",
                stderr="",
            ),
        ),
    )
    result = CliRunner().invoke(gs_module.global_app, ["status", "--json"])
    doc = json.loads(result.output)
    rows = {row["artifact"]: row for row in doc["artifacts"]}
    assert rows["mcp"]["state"] == "drifted"
    assert "/gone/away/agnes" in rows["mcp"]["detail"]


def test_convergence_repairs_dead_binary_path(env):
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout="agnes:\n  Scope: User config (available in all your projects)\n  Command: /gone/away/agnes\n  Args: mcp\n",
                stderr="",
            ),
        ),
    )
    report: list[dict] = []
    gs_module.run_convergence(want_hook=False, force=False, report=report)
    mcp_rows = [r for r in report if r["stage"] == "mcp"]
    assert mcp_rows and mcp_rows[0]["status"] == "repaired"
    adds = [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add"]]
    assert adds and adds[0][-2] == str(env["agnes_bin"])


def _module_run_without_agnes_on_path(monkeypatch, tmp_path, *, shim: bool):
    venv = tmp_path / "tool-venv"
    venv_bin = venv / "bin"
    venv_bin.mkdir(parents=True)
    script = tmp_path / "tool-venv" / "lib" / "site-packages" / "cli" / "main.py"
    script.parent.mkdir(parents=True)
    script.write_text("", encoding="utf-8")
    shim_dir = tmp_path / "uv-bin"
    shim_dir.mkdir()
    launcher = shim_dir / "agnes"
    if shim:
        launcher.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(gs_module.sys, "argv", [str(script), "update", "--quiet"])
    monkeypatch.setattr(gs_module.sys, "executable", str(venv_bin / "python"))
    monkeypatch.setattr(gs_module.sys, "platform", "linux")
    monkeypatch.setattr(gs_module.shutil, "which", lambda n: "claude" if n == "claude" else None)
    (venv / "uv-receipt.toml").write_text(
        f'[tool]\nentrypoints = [{{ name = "agnes", install-path = {json.dumps(str(launcher))} }}]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(gs_module.sys, "prefix", str(venv))
    return script, launcher


def test_module_run_without_agnes_on_path_registers_the_install_launcher(monkeypatch, env, tmp_path):
    script, launcher = _module_run_without_agnes_on_path(monkeypatch, tmp_path, shim=True)
    report: list[dict] = []
    gs_module.run_convergence(want_hook=False, force=False, report=report)
    adds = [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add"]]
    assert adds and adds[0][-2] == str(launcher)
    assert not any(str(script) in part for call in env["rec"].calls for part in call)


def test_module_run_with_no_launcher_registers_nothing(monkeypatch, env, tmp_path):
    _module_run_without_agnes_on_path(monkeypatch, tmp_path, shim=False)
    report: list[dict] = []
    gs_module.run_convergence(want_hook=False, force=False, report=report)
    row = next(r for r in report if r["stage"] == "mcp")
    assert row["status"] == "error" and "launcher" in row["detail"]
    assert not any(c[:3] == ["claude", "mcp", "add"] for c in env["rec"].calls)


@pytest.mark.parametrize(
    ("profile", "args"),
    [("default", "mcp"), ("work", "--profile work mcp")],
)
def test_convergence_repairs_an_entry_registered_as_the_cli_module_script(monkeypatch, env, profile, args):
    command = r"C:\Users\u\AppData\Roaming\uv\tools\agnes-the-ai-analyst\Lib\site-packages\cli\main.py"
    monkeypatch.setattr(gs_module, "_profile", lambda: profile)
    _script_mcp_get(env, _mcp_get_stdout("User config (available in all your projects)", command=command, args=args))
    report: list[dict] = []
    gs_module.run_convergence(want_hook=False, force=False, report=report)
    row = next(r for r in report if r["stage"] == "mcp")
    assert row["status"] == "repaired", row
    removes = [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "remove"]]
    adds = [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add"]]
    assert removes and adds and adds[0][adds[0].index("--") + 1] == str(env["agnes_bin"])


@pytest.mark.parametrize("command", ["/opt/tools/server.py", "/home/u/myproj/cli/main.py"])
def test_a_foreign_script_entry_is_left_alone_without_force(env, command):
    _script_mcp_get(env, _mcp_get_stdout("User config (available in all your projects)", command=command))
    report: list[dict] = []
    gs_module.run_convergence(want_hook=False, force=False, report=report)
    row = next(r for r in report if r["stage"] == "mcp")
    assert row["status"] == "skipped"
    assert not any(c[:3] in (["claude", "mcp", "remove"], ["claude", "mcp", "add"]) for c in env["rec"].calls)


def test_enable_json_stays_pure_on_bootstrap_path(env, tmp_path):
    """Review finding: the first-ever enable (no clone) must not leak the
    bootstrap's progress echoes into the --json stdout contract."""
    import shutil as _shutil

    _shutil.rmtree(env["clone"] / ".git")
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--json"])
    assert result.exit_code == 0, result.output
    doc = json.loads(result.stdout)  # raises if any stray echo corrupted stdout
    assert "report" in doc


# ---------------------------------------------------------------------------
# `mcp get` resolves across scopes — only a USER-scope hit is ours
# ---------------------------------------------------------------------------


def _script_mcp_get(env, stdout: str) -> None:
    env["rec"].scripts.insert(
        0, (("claude", "mcp", "get"), subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=""))
    )


def _mcp_get_stdout(scope: str, command: str = "/usr/local/bin/agnes", args: str = "mcp") -> str:
    """A faithful `claude mcp get agnes` transcript.

    Field order and wording taken from `claude` 2.1.220:

        agnes:
          Scope: User config (available in all your projects)
          Status: ✔ Connected
          Type: stdio
          Command: /usr/local/bin/agnes
          Args: mcp
    """
    return f"agnes:\n  Scope: {scope}\n  Status: ✔ Connected\n  Type: stdio\n  Command: {command}\n  Args: {args}\n"


def test_project_scoped_entry_is_not_mistaken_for_the_global_one(monkeypatch, env):
    """`claude mcp get` takes no scope flag and answers from ANY scope.

    An engineer with a per-project `agnes` entry in some repo's `.mcp.json`
    would otherwise make `enable` believe the all-repositories entry was
    already registered and skip creating it — the global layer would end up
    with no MCP server at all, silently (Devin on #1184). Scopes coexist, so
    a project hit reads as absent for the user-scope layer.
    """
    monkeypatch.setattr(
        gs_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout=_mcp_get_stdout("Project config (shared via .mcp.json)"), stderr=""
        ),
    )
    assert gs_module._mcp_entry_info() == ("absent", None, "")


def test_local_scoped_entry_is_also_absent(monkeypatch, env):
    monkeypatch.setattr(
        gs_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout=_mcp_get_stdout("Local config (private to you in this project)"), stderr=""
        ),
    )
    assert gs_module._mcp_entry_info() == ("absent", None, "")


def test_missing_scope_line_reads_as_unclassified_not_as_ours(monkeypatch, env):
    """A `claude` too old to print `Scope:` must not be assumed to mean user
    scope — assuming would resurrect the skip-the-registration bug.

    It must not read as *absent* either, which is what it used to do: the probe
    exited 0, so something IS registered under this name, and treating it as
    absent sent the caller into the remove-and-replace arm — destroying a
    user's own `agnes` entry without the `--force` that gates exactly that.
    `unclassified` is handled like `foreign`: left alone unless forced."""
    monkeypatch.setattr(
        gs_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=0, stdout="agnes:\n  Command: /usr/local/bin/agnes\n  Args: mcp\n", stderr=""
        ),
    )
    assert gs_module._mcp_entry_info()[0] == "unclassified"


def test_user_scoped_agnes_entry_is_still_ours(monkeypatch, env):
    """The other half — the scope gate must not reject the real thing."""
    monkeypatch.setattr(
        gs_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=_mcp_get_stdout("User config (available in all your projects)", command=env["agnes_bin"]),
            stderr="",
        ),
    )
    state, cmd, _failure = gs_module._mcp_entry_info()
    assert state == "ours"
    assert cmd == str(env["agnes_bin"])


def test_user_scoped_foreign_entry_is_foreign(monkeypatch, env):
    monkeypatch.setattr(
        gs_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=_mcp_get_stdout("User config (available in all your projects)", command="/usr/bin/other-tool"),
            stderr="",
        ),
    )
    assert gs_module._mcp_entry_info()[0] == "foreign"


# ---------------------------------------------------------------------------
# Clone freshness gates the drift-check — not "does the user have a workspace"
# ---------------------------------------------------------------------------


def _clone_with(tmp_path, *, fetch_head_age=None, head_age=None, name="mkt-freshness"):
    import os

    clone = tmp_path / name
    (clone / ".git").mkdir(parents=True)
    now = time.time()
    for name, age in (("FETCH_HEAD", fetch_head_age), ("HEAD", head_age)):
        if age is None:
            continue
        f = clone / ".git" / name
        f.write_text("x", encoding="utf-8")
        os.utime(f, (now - age, now - age))
    return clone


def test_recently_fetched_clone_is_fresh(tmp_path):
    assert gs_module._clone_is_stale(_clone_with(tmp_path, fetch_head_age=60)) is False


def test_long_unfetched_clone_is_stale(tmp_path):
    assert gs_module._clone_is_stale(_clone_with(tmp_path, fetch_head_age=48 * 3600)) is True


def test_never_fetched_clone_falls_back_to_head_mtime(tmp_path):
    """A clone that was cloned but never fetched has no FETCH_HEAD."""
    assert gs_module._clone_is_stale(_clone_with(tmp_path, head_age=60, name="fresh")) is False
    assert gs_module._clone_is_stale(_clone_with(tmp_path, head_age=48 * 3600, name="old")) is True


def test_unreadable_clone_reads_as_stale(tmp_path):
    """Neither marker present — refresh and let it decide, rather than
    assuming fresh and freezing the stack."""
    assert gs_module._clone_is_stale(_clone_with(tmp_path)) is True


def test_an_anchored_workspace_no_longer_suppresses_the_refresh(tmp_path):
    """The persona the old gate stranded.

    The previous condition ran the drift-check only when `workspace_root` was
    unset, on the assumption that anyone with a workspace gets their clone
    refreshed by the workspace marketplace step. An engineer who anchored a
    workspace once and then works all day in other repositories never runs
    that step, so their user-scope stack froze (Devin on #1184). The gate is
    now freshness, which does not care whether a workspace is anchored.
    """
    stale = _clone_with(tmp_path, fetch_head_age=48 * 3600)
    fresh = _clone_with(tmp_path, fetch_head_age=60, name="mkt-fresh")
    # Both cases here have an anchored workspace; only staleness decides.
    assert gs_module._clone_is_stale(stale) is True
    assert gs_module._clone_is_stale(fresh) is False


# ---------------------------------------------------------------------------
# A partial disable stays ENABLED — the off flag is written last, or not at all
# ---------------------------------------------------------------------------


def _seed_one_installed_plugin(env, *, uninstall_rc=0):
    """`plugin list` reports one user-scope plugin; `plugin uninstall` returns
    `uninstall_rc`. Also pins the `mcp get` answer so the entry is ours."""
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=(
                    "agnes:\n  Scope: User config (available in all your projects)\n"
                    f"  Command: {env['agnes_bin']}\n  Args: mcp\n"
                ),
                stderr="",
            ),
        ),
    )
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "plugin", "list", "--json"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout='[{"id": "alpha@agnes", "version": "1.0.0", "projectPath": null, "scope": "user"}]',
                stderr="",
            ),
        ),
    )
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "plugin", "uninstall"),
            subprocess.CompletedProcess(args=[], returncode=uninstall_rc, stdout="", stderr="boom"),
        ),
    )


def test_a_failed_uninstall_keeps_the_layer_marked_enabled(env):
    """Flipping the flag regardless was the hazard: the skills and the tool
    entry keep loading in EVERY repository the user opens, while the config
    says the layer is off — so `agnes update` stops converging it and nothing
    is left that would ever clean them up. A partial disable is still enabled
    (Devin on #1184).
    """
    CliRunner().invoke(gs_module.global_app, ["enable"])
    _seed_one_installed_plugin(env, uninstall_rc=1)

    result = CliRunner().invoke(gs_module.global_app, ["disable"])

    assert result.exit_code == 1, result.output
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf.get("global_scope") is not False, "the layer was marked off while its plugins are still installed"
    assert "alpha" in result.output


def test_a_clean_disable_still_writes_the_flag(env):
    """The other half — the gate must not block the ordinary path."""
    CliRunner().invoke(gs_module.global_app, ["enable"])
    _seed_one_installed_plugin(env, uninstall_rc=0)

    result = CliRunner().invoke(gs_module.global_app, ["disable"])

    assert result.exit_code == 0, result.output
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf["global_scope"] is False


def test_disable_without_the_claude_cli_does_not_claim_success(env, monkeypatch):
    """`claude` gone means nothing could be listed, let alone removed."""
    CliRunner().invoke(gs_module.global_app, ["enable"])
    monkeypatch.setattr(gs_module, "_claude_cmd", lambda: None)

    result = CliRunner().invoke(gs_module.global_app, ["disable"])

    assert result.exit_code == 1, result.output
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf.get("global_scope") is not False


# ---------------------------------------------------------------------------
# Ownership survives a change in how `claude mcp get` renders the args
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "args_line",
    [
        "mcp",  # today's rendering
        '["mcp"]',  # JSON array
        '"mcp"',  # quoted scalar
        " mcp ",  # padded
        None,  # line absent — folded into Command:
    ],
)
def test_args_rendering_variants_all_read_as_ours(args_line):
    """`mcp get` has no `--json`, so this is screen-scraping. An exact
    `== "mcp"` test would flip EVERY enrolled machine to `foreign` the day
    `claude` changes the rendering — convergence reports `skipped`, `status`
    reports `drifted`, and `disable` declines to remove its own entry
    (Devin on #1184)."""
    assert gs_module._args_are_mcp(args_line) is True


@pytest.mark.parametrize("args_line", ["serve", "mcp --port 9", '["mcp","--port"]', "mcp serve"])
def test_a_genuinely_different_invocation_is_still_foreign(args_line):
    """Tolerant about rendering, not about what is being run."""
    assert gs_module._args_are_mcp(args_line) is False


def test_no_hook_removes_a_previously_installed_hook(env):
    """`run_convergence` converges — `--no-hook` is a declared state, not an
    abstention. Treating it as "do not install" left the updater firing in
    every repository while the config said `global_hook: false` and `status`
    reported it `ok`, with `agnes global disable` (which tears down the whole
    layer) as the only way to stop it (Devin on #1184)."""
    CliRunner().invoke(gs_module.global_app, ["enable"])
    cfg = json.loads(env["settings"].read_text(encoding="utf-8"))
    assert cfg.get("hooks", {}).get("SessionStart"), "precondition: the first enable installed the hook"

    result = CliRunner().invoke(gs_module.global_app, ["enable", "--no-hook"])

    assert result.exit_code == 0, result.output
    cfg = json.loads(env["settings"].read_text(encoding="utf-8"))
    assert not cfg.get("hooks", {}).get("SessionStart"), "the opted-out hook is still installed"


def test_no_hook_is_quiet_when_there_was_no_hook(env):
    """The other half — nothing installed, nothing to report as removed."""
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--no-hook"])
    assert result.exit_code == 0, result.output
    assert "removed the previously installed hook" not in result.output


# ---------------------------------------------------------------------------
# enable/disable hold the same lock `agnes update` holds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("cmd", [["enable"], ["disable"]])
def test_a_held_convergence_lock_refuses_instead_of_no_opping(env, cmd):
    """`agnes update` treats a held lock as skip-quietly, which is right for a
    background convergence fired from every repository. For a hand-typed
    command it is not: a silent no-op looks like it worked. Both mutate the
    same user-level files, so both take the lock (Devin on #1184)."""
    from filelock import FileLock

    from cli.config import _config_dir

    lock_file = _config_dir() / "update.lock"
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    holder = FileLock(str(lock_file))
    holder.acquire(timeout=0)
    try:
        result = CliRunner().invoke(gs_module.global_app, cmd)
    finally:
        holder.release()

    assert result.exit_code == 1, result.output
    assert "convergence lock" in result.output


def test_the_lock_is_released_so_a_second_run_succeeds(env):
    """A CLI that leaked the lock would make the NEXT run refuse — the shape
    a bare `__enter__()` without its `__exit__` produces."""
    assert CliRunner().invoke(gs_module.global_app, ["enable"]).exit_code == 0
    second = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert second.exit_code == 0, second.output
    assert "convergence lock" not in second.output


def test_enable_does_not_claim_success_when_a_stage_failed(env):
    """`run_convergence` records failures instead of raising, so the per-stage
    `error` rows have to reach the exit code — otherwise a half-installed
    layer exits 0 under "Global layer enabled" and the engineer finds out
    later, when the data tools are not there (Devin on #1184)."""
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "add"),
            subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="nope"),
        ),
    )

    result = CliRunner().invoke(gs_module.global_app, ["enable"])

    assert result.exit_code == 1, result.output
    assert "PARTIALLY enabled" in result.output
    # The flag IS written — that is what keeps `agnes update` retrying the
    # pieces that failed. Only the claim of success is withheld.
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf["global_scope"] is True


def test_enable_reports_success_when_every_stage_worked(env):
    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 0, result.output
    assert "Global layer enabled" in result.output
    assert "PARTIALLY" not in result.output


def test_global_is_a_maintenance_command(env, monkeypatch):
    """`agnes global` holds the same lock `agnes update` does, so the root
    callback must not spawn the detached updater ahead of it — that child
    would take the lock and the typed command would abort with "retry in a
    moment" on the first run after every release (Devin on #1184)."""
    import sys

    from cli.main import _MAINTENANCE_COMMANDS, _is_maintenance_command

    assert "global" in _MAINTENANCE_COMMANDS

    # It reads `sys.argv` directly — the root callback fires before parsing.
    for argv, expected in (
        (["agnes", "global", "enable"], True),
        (["agnes", "--json", "global", "status"], True),
        (["agnes", "query", "SELECT 1"], False),
    ):
        monkeypatch.setattr(sys, "argv", argv)
        assert _is_maintenance_command() is expected, argv


# ---------------------------------------------------------------------------
# "the probe did not answer" is not "there is no entry"
# ---------------------------------------------------------------------------


def test_missing_server_exits_nonzero_and_reads_as_absent(monkeypatch, env):
    """The one non-zero exit that IS an answer.

    `claude mcp get <name>` exits 1 for a name it does not know, printing
    `No MCP server named "<name>".` — verified against `claude` 2.1.220. That
    is a real answer and must stay `absent`, or convergence would treat every
    first-ever enable as a failed probe.
    """
    monkeypatch.setattr(
        gs_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout='No MCP server named "agnes". Configured servers: foo, bar\n',
            stderr="",
        ),
    )
    assert gs_module._mcp_entry_info() == ("absent", None, "")


def test_other_nonzero_exit_reads_as_unknown_not_absent(monkeypatch, env):
    """Any other non-zero exit is a failed probe, not an answer.

    `mcp get` connects to the server rather than only reading config, so a
    registered entry whose server fails to start exits non-zero too. Calling
    that `absent` is what let `disable` report "no entry" for an entry it had
    simply failed to see.
    """
    monkeypatch.setattr(
        gs_module.subprocess,
        "run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="Error: connection refused\n"
        ),
    )
    assert gs_module._mcp_entry_info() == ("unknown", None, "exited 1: Error: connection refused")


def test_probe_timeout_reads_as_unknown(monkeypatch, env):
    def _boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude mcp get agnes", timeout=1)

    monkeypatch.setattr(gs_module.subprocess, "run", _boom)
    assert gs_module._mcp_entry_info() == ("unknown", None, "`claude mcp get` timed out after 120s (2 attempts)")


def test_probe_is_bounded_by_a_timeout(monkeypatch, env):
    """Unbounded, this blocks the convergence lock from every session start."""
    seen = {}

    def _capture(*a, **k):
        seen.update(k)
        return subprocess.CompletedProcess(args=[], returncode=1, stdout='No MCP server named "agnes".', stderr="")

    monkeypatch.setattr(gs_module.subprocess, "run", _capture)
    gs_module._mcp_entry_info()
    assert seen.get("timeout"), "`claude mcp get` must carry a timeout on the SessionStart-hook path"


def test_claude_missing_reads_as_unknown(monkeypatch, env):
    """No CLI means no answer — the same distinction, from the other end."""
    monkeypatch.setattr(gs_module, "_claude_cmd", lambda: None)
    assert gs_module._mcp_entry_info() == ("unknown", None, "`claude` CLI not on PATH")


def test_disable_does_not_flip_the_flag_when_the_probe_did_not_answer(env, monkeypatch):
    """The hazard the flag-last ordering exists to prevent.

    An unanswered probe reported as "no entry" adds nothing to `left_behind`,
    so the off-flag gets written while a registered user-scope entry keeps
    loading in every repository the user opens — and with the layer marked
    off, `agnes update` stops converging it, so nothing would ever remove it.
    """
    CliRunner().invoke(gs_module.global_app, ["enable"])
    monkeypatch.setattr(gs_module, "_mcp_entry_info", lambda: ("unknown", None, "probe broke"))

    result = CliRunner().invoke(gs_module.global_app, ["disable"])

    assert result.exit_code == 1, result.output
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf.get("global_scope") is not False


def test_status_does_not_traceback_on_an_unknown_probe(env, monkeypatch):
    """`agnes global status` reports what it saw; it must not raise."""
    monkeypatch.setattr(gs_module, "_mcp_entry_info", lambda: ("unknown", None, "probe broke"))
    result = CliRunner().invoke(gs_module.global_app, ["status", "--json"])
    assert result.exit_code in (0, 1), result.output
    doc = json.loads(result.stdout)
    mcp = next(a for a in doc["artifacts"] if a["artifact"] == "mcp")
    assert mcp["state"] == "unknown"


def test_an_unclassifiable_entry_is_not_replaced_without_force(monkeypatch, env):
    """The `--force` guard must hold wherever ownership is in doubt.

    `run_convergence` dispatches `ours` → ok, `foreign` without force →
    skipped, everything else → remove + add against user scope. So any state
    meaning "we could not establish ownership" that is not routed away from
    that arm destroys a user's own `agnes` entry — precisely what `--force`
    exists to gate. Both such states are checked here.
    """
    for state in ("unknown", "unclassified"):
        rec = env["rec"]
        before = len(rec.calls)
        monkeypatch.setattr(gs_module, "_mcp_entry_info", lambda s=state: (s, None, ""))
        CliRunner().invoke(gs_module.global_app, ["enable"])
        touched = [c for c in rec.calls[before:] if c[1:3] in (["mcp", "remove"], ["mcp", "add"])]
        assert not touched, f"state {state!r} reached the replace arm: {touched}"


def test_force_still_replaces_an_unclassifiable_entry(monkeypatch, env):
    """The other half — `--force` is how an operator says "do it anyway"."""
    monkeypatch.setattr(gs_module, "_mcp_entry_info", lambda: ("unclassified", "/usr/bin/other", ""))
    rec = env["rec"]
    before = len(rec.calls)
    CliRunner().invoke(gs_module.global_app, ["enable", "--force"])
    adds = [c for c in rec.calls[before:] if c[1:3] == ["mcp", "add"]]
    assert adds, "--force must still replace an entry whose ownership could not be established"


def test_a_drift_check_marks_the_clone_fresh(env):
    """Without this the six-hour interval is not an interval at all.

    `FETCH_HEAD` only moves on a real `git fetch`, and the drift-check path
    uses `git ls-remote`, which writes nothing. So on a clone that is simply
    up to date the mtime never advances, `_clone_is_stale` stays True forever,
    and the remote gets probed on every convergence — every session start in
    every repository, on top of the probe `_step_marketplace` already does in
    the same `agnes update` run.
    """
    import cli.commands.refresh_marketplace as rm_module

    clone = rm_module.clone_dir()
    marker = clone / ".git" / gs_module._FRESHNESS_MARKER
    # Age the clone past the interval so the check is reached.
    old = time.time() - (gs_module._CLONE_FRESH_SECONDS + 60)
    for name in ("FETCH_HEAD", "HEAD"):
        p = clone / ".git" / name
        p.write_text("x", encoding="utf-8")
        os.utime(p, (old, old))

    assert gs_module._clone_is_stale(clone) is True, "precondition: the clone reads as stale"

    CliRunner().invoke(gs_module.global_app, ["enable"])

    assert marker.exists(), "the drift check must stamp a freshness marker"
    assert gs_module._clone_is_stale(clone) is False, (
        "a clone checked seconds ago must not read as stale — otherwise every convergence re-probes the remote"
    )


@pytest.mark.parametrize("state", ["unknown", "unclassified"])
def test_disable_keeps_the_flag_on_for_every_indeterminate_state(env, monkeypatch, state):
    """Both "we could not tell" states, not just the one that prompted the fix.

    `disable` writes the off-flag only when nothing was left behind. A state
    meaning "ownership could not be established" that falls through to the
    "no entry" branch adds nothing to `left_behind`, so the flag is written
    while a registered user-scope entry keeps loading in every repository —
    and with the layer marked off, `agnes update` never converges or removes
    it. Parametrized because the first fix added the arm for one state and
    left the other to find it.
    """
    CliRunner().invoke(gs_module.global_app, ["enable"])
    monkeypatch.setattr(gs_module, "_mcp_entry_info", lambda: (state, None, ""))

    result = CliRunner().invoke(gs_module.global_app, ["disable"])

    assert result.exit_code == 1, result.output
    conf = yaml.safe_load((env["cfg_dir"] / "config.yaml").read_text(encoding="utf-8"))
    assert conf.get("global_scope") is not False, f"state {state!r} let the off-flag through"


def test_force_repairs_an_entry_whose_probe_never_answered(monkeypatch, env):
    """`--force` has to reach the case it exists for.

    `mcp get` connects to the server, so a registered-but-unstartable `agnes`
    entry yields `unknown` deterministically — the exact state an operator
    would reach for `--force` to fix. An `unknown` arm evaluated ahead of the
    replace arm and not gated on `force` leaves `claude mcp remove` by hand as
    the only repair.
    """
    monkeypatch.setattr(gs_module, "_mcp_entry_info", lambda: ("unknown", None, "probe broke"))
    rec = env["rec"]
    before = len(rec.calls)
    CliRunner().invoke(gs_module.global_app, ["enable", "--force"])
    adds = [c for c in rec.calls[before:] if c[1:3] == ["mcp", "add"]]
    assert adds, "--force must be able to repair an entry the probe could not read"


def _http_get_stdout(scope: str, url: str) -> str:
    return f"agnes_server:\n  Scope: {scope}\n  Status: connected\n  Type: http\n  URL: {url}\n"


def _http_feature(env, on: bool = True) -> None:
    from cli.lib.server_features import store_server_features

    store_server_features({"claude-http-mcp"} if on else set())


def _script_http_get(env, stdout: str, returncode: int = 0) -> None:
    _http_feature(env)
    scripts = env["rec"].scripts
    scripts[:] = [entry for entry in scripts if entry[0] != ("claude", "mcp", "get", "agnes_server")]
    scripts.append(
        (
            ("claude", "mcp", "get", "agnes_server"),
            subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=""),
        )
    )


def _record_our_http_entry(tmp_path, env, url: str, launcher: str | None = None) -> None:
    (tmp_path / "home").mkdir(exist_ok=True)
    helper = f"{launcher or env['agnes_bin']} mcp headers"
    (tmp_path / "home" / ".claude.json").write_text(
        json.dumps({"mcpServers": {"agnes_server": {"type": "http", "url": url, "headersHelper": helper}}}),
        encoding="utf-8",
    )


def test_enable_registers_the_hosted_http_mcp_without_a_secret_on_argv(env):
    _script_http_get(env, 'No MCP server named "agnes_server". Configured servers: other\n', returncode=1)
    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 0, result.output
    adds = [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add-json"]]
    assert len(adds) == 1
    argv = adds[0]
    assert argv[3:5] == ["--scope", "user"] and argv[5] == "agnes_server"
    payload = json.loads(argv[6])
    assert payload == {
        "type": "http",
        "url": "http://localhost:9/api/mcp/http",
        "headersHelper": f"{env['agnes_bin']} mcp headers",
    }
    assert not any("pat" == part or "Bearer" in part for call in env["rec"].calls for part in call)
    assert any(c[:3] == ["claude", "mcp", "add"] and c[-1] == "mcp" for c in env["rec"].calls)


def test_enable_leaves_a_current_http_entry_alone(env):
    _script_http_get(
        env, _http_get_stdout("User config (available in all your projects)", "http://localhost:9/api/mcp/http")
    )
    CliRunner().invoke(gs_module.global_app, ["enable"])
    assert not [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add-json"]]
    assert not [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "remove"] and "agnes_server" in c]


@pytest.mark.parametrize(
    ("url", "launcher"),
    [
        ("https://old.example/api/mcp/http", None),
        ("http://localhost:9/api/mcp/http", r'"C:\Users\my user\uv\tools\agnes\Lib\site-packages\cli\main.py"'),
    ],
    ids=["other-server", "cli-script-helper"],
)
def test_enable_replaces_a_stale_http_entry_of_ours(env, tmp_path, url, launcher):
    _record_our_http_entry(tmp_path, env, url, launcher)
    _script_http_get(env, _http_get_stdout("User config (available in all your projects)", url))
    CliRunner().invoke(gs_module.global_app, ["enable"])
    calls = env["rec"].calls
    assert ["claude", "mcp", "remove", "agnes_server", "-s", "user"] in calls
    assert [c for c in calls if c[:3] == ["claude", "mcp", "add-json"]]


def test_a_project_scope_http_hit_is_not_ours(env):
    _script_http_get(env, _http_get_stdout("Project config (shared via .mcp.json)", "http://localhost:9/api/mcp/http"))
    assert gs_module._http_mcp_info() == ("absent", None, "")


def test_a_foreign_user_scope_http_entry_is_skipped_unless_forced(env):
    _script_http_get(env, _http_get_stdout("User config (available in all your projects)", "https://other.example/mcp"))
    CliRunner().invoke(gs_module.global_app, ["enable"])
    assert not [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add-json"]]
    CliRunner().invoke(gs_module.global_app, ["enable", "--force"])
    assert [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add-json"]]


def test_someone_elses_http_entry_on_the_same_path_is_not_ours(env):
    _script_http_get(
        env, _http_get_stdout("User config (available in all your projects)", "https://other.example/api/mcp/http")
    )
    CliRunner().invoke(gs_module.global_app, ["enable"])
    calls = env["rec"].calls
    assert not [c for c in calls if c[:3] == ["claude", "mcp", "add-json"]]
    assert not [c for c in calls if c[:3] == ["claude", "mcp", "remove"] and "agnes_server" in c]
    CliRunner().invoke(gs_module.global_app, ["disable"])
    assert not [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "remove"] and "agnes_server" in c]


def test_a_hung_claude_mcp_command_is_an_error_row_not_a_hang(env, monkeypatch):
    _script_http_get(env, 'No MCP server named "agnes_server". Configured servers: other\n', returncode=1)
    real = env["rec"].run

    def run(cmd, *args, **kwargs):
        if list(cmd[:3]) == ["claude", "mcp", "add-json"]:
            assert kwargs.get("timeout"), "the registration call must carry a timeout"
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(gs_module.subprocess, "run", run)
    report: list[dict] = []
    gs_module._converge_http_mcp(force=False, report=report)
    assert report[-1]["stage"] == "mcp_server" and report[-1]["status"] == "error"
    assert "timed out" in report[-1]["detail"]


def test_disable_removes_our_http_entry_and_status_reports_it(env, tmp_path):
    _record_our_http_entry(tmp_path, env, "http://localhost:9/api/mcp/http")
    _script_http_get(
        env, _http_get_stdout("User config (available in all your projects)", "http://localhost:9/api/mcp/http")
    )
    status = CliRunner().invoke(gs_module.global_app, ["status", "--json"])
    rows = {row["artifact"]: row["state"] for row in json.loads(status.output)["artifacts"]}
    assert rows["mcp_server"] == "ok"
    CliRunner().invoke(gs_module.global_app, ["disable"])
    assert ["claude", "mcp", "remove", "agnes_server", "-s", "user"] in env["rec"].calls


def test_no_server_configured_registers_no_http_entry(env, monkeypatch):
    _http_feature(env)
    monkeypatch.setattr("cli.config.resolve_server_url", lambda explicit=None: None)
    report: list[dict] = []
    gs_module._converge_http_mcp(force=False, report=report)
    assert report[0]["status"] == "missing" and "agnes auth login" in report[0]["detail"]
    assert not [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add-json"]]


def test_switch_off_registers_no_http_entry_and_makes_no_http_call(env):
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--json"])
    assert result.exit_code == 0, result.output
    calls = env["rec"].calls
    assert not [c for c in calls if "agnes_server" in c]
    rows = {row["stage"]: row for row in json.loads(result.output)["report"]}
    assert rows["mcp_server"]["status"] == "disabled"
    assert rows["mcp_server"]["detail"] == "features.claude_http_mcp is off on this instance"


def test_switch_off_removes_an_entry_of_ours(env, tmp_path):
    (tmp_path / "home").mkdir(exist_ok=True)
    _record_our_http_entry(tmp_path, env, "http://localhost:9/api/mcp/http")
    CliRunner().invoke(gs_module.global_app, ["enable"])
    calls = env["rec"].calls
    assert ["claude", "mcp", "remove", "agnes_server", "-s", "user"] in calls
    assert not [c for c in calls if c[:3] == ["claude", "mcp", "add-json"]]


def test_switch_off_leaves_a_foreign_entry_alone(env, tmp_path):
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "home" / ".claude.json").write_text(
        json.dumps({"mcpServers": {"agnes_server": {"type": "http", "url": "https://other.example/mcp"}}}),
        encoding="utf-8",
    )
    CliRunner().invoke(gs_module.global_app, ["enable"])
    assert not [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "remove"] and "agnes_server" in c]


def test_enable_refreshes_the_server_features_once(env, monkeypatch):
    calls: list[int] = []

    def fetched():
        calls.append(1)
        return {"session-gzip", "claude-http-mcp"}

    monkeypatch.setattr("cli.lib.server_features.fetch_server_features", fetched)
    _script_http_get(env, 'No MCP server named "agnes_server". Configured servers: other\n', returncode=1)
    CliRunner().invoke(gs_module.global_app, ["enable"])
    assert len(calls) == 1
    assert [c for c in env["rec"].calls if c[:3] == ["claude", "mcp", "add-json"]]
    from cli.lib.server_features import cached_server_features

    assert cached_server_features() == {"session-gzip", "claude-http-mcp"}


class _FakeAdapter:
    def __init__(self):
        self.converged = 0

    def converge_global(self, **_kw):
        from cli.clients.base import ArtifactState, Report

        self.converged += 1
        return Report(rows=[ArtifactState("codex", "plugins", "ok", "1 served")])

    def remove_global(self):
        from cli.clients.base import Report

        return Report(rows=[])


def _codex_only(env, monkeypatch):
    fake = _FakeAdapter()
    monkeypatch.setattr("cli.clients.get", lambda cid: fake)
    monkeypatch.setattr(gs_module, "_claude_cmd", lambda: None)
    return fake


def test_a_codex_only_machine_gets_the_marketplace_clone(env, monkeypatch):
    import shutil

    import cli.commands.refresh_marketplace as rm_module

    fake = _codex_only(env, monkeypatch)
    shutil.rmtree(env["clone"])
    cloned: list[str] = []

    def bootstrap(token):
        cloned.append(token)
        (env["clone"] / ".git").mkdir(parents=True)
        return True

    monkeypatch.setattr(rm_module, "_bootstrap_clone", bootstrap)
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--client", "codex", "--json"])
    assert result.exit_code == 0, result.output
    assert cloned == ["pat"] and fake.converged == 1
    rows = {row["stage"]: row["status"] for row in json.loads(result.output)["report"]}
    assert rows["marketplace"] == "bootstrapped"
    assert not [c for c in env["rec"].calls if c and c[0] == "claude"]


def test_a_failed_clone_on_a_codex_only_machine_fails_enable(env, monkeypatch):
    import shutil

    import cli.commands.refresh_marketplace as rm_module

    _codex_only(env, monkeypatch)
    shutil.rmtree(env["clone"])
    monkeypatch.setattr(rm_module, "_bootstrap_clone", lambda token: False)
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--client", "codex", "--json"])
    assert result.exit_code != 0
    rows = {row["stage"]: row for row in json.loads(result.output)["report"]}
    assert rows["marketplace"]["status"] == "error" and "could not clone" in rows["marketplace"]["detail"]


def _recorded_workspace(env, monkeypatch, tmp_path):
    from cli.lib import content_export
    from cli.lib.session_paths import session_dir
    from tests._upload_recorder import install_recorder

    workspace = tmp_path / "ws"
    (workspace / ".claude").mkdir(parents=True, exist_ok=True)
    (workspace / ".claude" / "init-complete").write_text("x\n", encoding="utf-8")
    (workspace / ".claude" / "CLAUDE.local.md").write_text("notes\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-cfg"))
    folder = session_dir(workspace)
    folder.mkdir(parents=True)
    (folder / "waiting.jsonl").write_text('{"event":"x"}\n', encoding="utf-8")
    content_export.write_policy(workspace, enabled=True, recorded_by="test")

    def verify() -> bool:
        return gs_module.api_get("/api/catalog/tables").status_code == 200

    monkeypatch.setattr(gs_module, "_verify_credentials", verify)
    recorder = install_recorder(monkeypatch)
    ledger = workspace / ".claude" / "agnes-sessions-uploaded.txt"
    return recorder, ledger


def test_enable_uploads_no_session_content_for_claude(env, monkeypatch, tmp_path):
    recorder, ledger = _recorded_workspace(env, monkeypatch, tmp_path)

    result = CliRunner().invoke(gs_module.global_app, ["enable"])

    assert result.exit_code == 0, result.output
    assert "/api/catalog/tables" in recorder.paths()
    assert recorder.content_uploads() == []
    assert not ledger.exists()


def test_enable_uploads_no_session_content_for_codex(env, monkeypatch, tmp_path):
    recorder, ledger = _recorded_workspace(env, monkeypatch, tmp_path)
    _codex_only(env, monkeypatch)

    result = CliRunner().invoke(gs_module.global_app, ["enable", "--client", "codex", "--json"])

    assert result.exit_code == 0, result.output
    assert "/api/catalog/tables" in recorder.paths()
    assert recorder.content_uploads() == []
    assert not ledger.exists()


def test_disabling_the_last_client_resets_the_list_to_the_default(env, monkeypatch):
    from cli import clients as client_registry
    from cli.config import load_config, save_config

    _codex_only(env, monkeypatch)
    save_config({"clients": ["codex"], "global_scope": True})
    result = CliRunner().invoke(gs_module.global_app, ["disable"])
    assert result.exit_code == 0, result.output
    assert load_config().get("global_scope") is False
    assert client_registry.enabled_clients() == ["claude-code"]


@pytest.mark.parametrize(
    ("args_line", "profile_name", "expected"),
    [
        ("--profile acme mcp", "acme", True),
        ('["--profile","acme","mcp"]', "acme", True),
        ("--profile=acme mcp", "acme", True),
        ("mcp", "acme", False),
        ("--profile other mcp", "acme", False),
        ("mcp", "default", True),
        ("--profile default mcp", "default", False),
        ("--profile acme mcp serve", "acme", False),
    ],
)
def test_args_are_mcp_per_profile(args_line, profile_name, expected):
    assert gs_module._args_are_mcp(args_line, profile_name) is expected


@pytest.fixture
def acme_env(env, monkeypatch):
    from cli import profile

    acme_dir = env["cfg_dir"] / "profiles" / "acme"
    acme_dir.mkdir(parents=True)
    (acme_dir / "token.json").write_text(
        json.dumps({"access_token": "pat2", "email": "t@example.com"}), encoding="utf-8"
    )
    (acme_dir / "config.yaml").write_text("server: https://agnes.acme.example.com\n", encoding="utf-8")
    clone = env["clone"].parent / "profiles" / "acme" / "marketplace"
    (clone / ".git").mkdir(parents=True)
    (clone / ".claude-plugin").mkdir(parents=True)
    (clone / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {"name": "agnes-acme", "plugins": [{"name": "alpha", "source": "./plugins/alpha", "version": "1.0.0"}]}
        ),
        encoding="utf-8",
    )
    env["rec"].scripts.append(
        (
            ("claude", "plugin", "marketplace", "list", "--json"),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout=json.dumps([{"name": "agnes-acme", "path": str(clone)}]), stderr=""
            ),
        )
    )
    for name in ("agnes-acme", "agnes_server-acme"):
        env["rec"].scripts.append(
            (
                ("claude", "mcp", "get", name),
                subprocess.CompletedProcess(
                    args=[],
                    returncode=1,
                    stdout=f'No MCP server named "{name}". Configured servers: agnes\n',
                    stderr="",
                ),
            )
        )
    profile.set_explicit_profile("acme")
    yield {**env, "acme_clone": clone}
    profile.set_explicit_profile(None)


def test_named_profile_registers_its_own_mcp_entries(acme_env, monkeypatch):
    from cli.lib.server_features import CLAUDE_HTTP_MCP

    monkeypatch.setattr("cli.lib.server_features.cached_server_features", lambda: {CLAUDE_HTTP_MCP})
    monkeypatch.setattr("cli.lib.server_features.refresh_server_features", lambda: None)
    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 0, result.output
    rec = acme_env["rec"]
    adds = [c for c in rec.calls if c[:3] == ["claude", "mcp", "add"]]
    assert adds == [
        [
            "claude",
            "mcp",
            "add",
            "--scope",
            "user",
            "agnes-acme",
            "--",
            str(acme_env["agnes_bin"]),
            "--profile",
            "acme",
            "mcp",
        ]
    ]
    add_json = [c for c in rec.calls if c[:3] == ["claude", "mcp", "add-json"]]
    assert add_json and add_json[0][5] == "agnes_server-acme"
    payload = json.loads(add_json[0][6])
    assert payload["url"] == "https://agnes.acme.example.com/api/mcp/http"
    assert payload["headersHelper"].endswith(" --profile acme mcp headers")
    assert ["claude", "plugin", "install", "alpha@agnes-acme", "--scope", "user"] in rec.calls
    cfg = json.loads(acme_env["settings"].read_text(encoding="utf-8"))
    cmds = [h["command"] for entry in cfg["hooks"]["SessionStart"] for h in entry["hooks"]]
    assert all("agnes --profile acme " in c for c in cmds)


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (
            "agnes-acme:\n  Scope: User config (available in all your projects)\n  Command: {bin}\n  Args: --profile acme mcp\n",
            "ours",
        ),
        (
            "agnes-acme:\n  Scope: User config (available in all your projects)\n  Command: {bin}\n  Args: mcp\n",
            "foreign",
        ),
        (
            "agnes-acme:\n  Scope: User config (available in all your projects)\n  Command: /usr/bin/x\n  Args: --profile acme mcp\n",
            "foreign",
        ),
    ],
)
def test_named_mcp_entry_classification(acme_env, stdout, expected):
    acme_env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get", "agnes-acme"),
            subprocess.CompletedProcess(
                args=[], returncode=0, stdout=stdout.format(bin=acme_env["agnes_bin"]), stderr=""
            ),
        ),
    )
    assert gs_module._mcp_entry_info()[0] == expected
    assert gs_module.mcp_server_name() == "agnes-acme"
    assert gs_module.http_mcp_server_name() == "agnes_server-acme"


def _user_plugins(rec, ids):
    rec.scripts.insert(
        0,
        (
            ("claude", "plugin", "list", "--json"),
            subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps([{"id": i, "version": "1.0.0", "scope": "user"} for i in ids]),
                stderr="",
            ),
        ),
    )


def test_second_profile_does_not_take_over_user_scope_plugins(acme_env):
    _user_plugins(acme_env["rec"], ["foo@agnes"])
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--json"])
    assert result.exit_code == 0, result.output
    rows = {r["stage"]: r for r in json.loads(result.stdout)["report"]}
    assert rows["plugins"]["status"] == "skipped"
    assert "already come from profile 'default'" in rows["plugins"]["detail"]
    rec = acme_env["rec"]
    assert not [c for c in rec.calls if c[:3] in (["claude", "plugin", "install"], ["claude", "plugin", "uninstall"])]
    assert [c for c in rec.calls if c[:3] == ["claude", "mcp", "add"]]
    assert acme_env["settings"].exists()


def test_first_profile_owns_user_scope_plugins(acme_env):
    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 0, result.output
    assert ["claude", "plugin", "install", "alpha@agnes-acme", "--scope", "user"] in acme_env["rec"].calls


def test_rails_content_is_the_template_without_named_profiles(env):
    from cli.lib.user_scope import load_global_rails

    assert gs_module.rails_content() == load_global_rails()


def test_rails_content_lists_enabled_instances(acme_env):
    from cli.lib.user_scope import load_global_rails

    (acme_env["cfg_dir"] / "config.yaml").write_text(
        "server: https://agnes.example.com\nglobal_scope: true\n", encoding="utf-8"
    )
    (acme_env["cfg_dir"] / "profiles" / "acme" / "config.yaml").write_text(
        "server: https://agnes.acme.example.com\nglobal_scope: true\n", encoding="utf-8"
    )
    content = gs_module.rails_content()
    assert content.startswith(load_global_rails().rstrip("\n"))
    assert "## Instances on this machine" in content
    assert "| default | agnes.example.com | `agnes` | `agnes …` |" in content
    assert "| acme | agnes.acme.example.com | `agnes-acme` | `agnes --profile acme …` |" in content
    without_acme = gs_module.rails_content(exclude="acme")
    assert without_acme == load_global_rails()


def test_disable_one_profile_regenerates_rails(acme_env):
    from cli.lib.user_scope import RAILS_BEGIN

    (acme_env["cfg_dir"] / "config.yaml").write_text(
        "server: https://agnes.example.com\nglobal_scope: true\n", encoding="utf-8"
    )
    assert CliRunner().invoke(gs_module.global_app, ["enable"]).exit_code == 0
    text = acme_env["claude_md"].read_text(encoding="utf-8")
    assert "| acme |" in text
    result = CliRunner().invoke(gs_module.global_app, ["disable"])
    assert result.exit_code == 0, result.output
    text = acme_env["claude_md"].read_text(encoding="utf-8")
    assert RAILS_BEGIN in text
    assert "| acme |" not in text


def test_remove_uninstalls_only_own_suffix(acme_env):
    _user_plugins(acme_env["rec"], ["foo@agnes", "bar@agnes-acme"])
    report: list[dict] = []
    gs_module._remove_claude_code(report)
    uninstalls = [c for c in acme_env["rec"].calls if c[:3] == ["claude", "plugin", "uninstall"]]
    assert uninstalls == [["claude", "plugin", "uninstall", "bar@agnes-acme", "--scope", "user"]]


def test_status_reports_plugin_owner(acme_env):
    _user_plugins(acme_env["rec"], ["foo@agnes"])
    result = CliRunner().invoke(gs_module.global_app, ["status", "--json"])
    rows = {r["artifact"]: r for r in json.loads(result.stdout)["artifacts"]}
    assert rows["plugins-owner"]["detail"] == "user-scope plugins come from profile 'default'"
    assert rows["plugins"]["state"] == "disabled"


def test_probe_and_command_timeouts_are_generous():
    assert gs_module._MCP_PROBE_TIMEOUT_S >= 120
    assert gs_module._MCP_CMD_TIMEOUT_S >= 120


def test_probe_retries_once_after_a_timeout(monkeypatch, env):
    calls = []

    def flaky(cmd, *a, **k):
        calls.append(list(cmd))
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=1)
        return subprocess.CompletedProcess(args=[], returncode=1, stdout='No MCP server named "agnes".', stderr="")

    monkeypatch.setattr(gs_module.subprocess, "run", flaky)
    assert gs_module._mcp_entry_info() == ("absent", None, "")
    assert len(calls) == 2


def test_probe_gives_up_after_the_second_timeout(monkeypatch, env):
    calls = []

    def hung(cmd, *a, **k):
        calls.append(list(cmd))
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=1)

    monkeypatch.setattr(gs_module.subprocess, "run", hung)
    assert gs_module._mcp_entry_info() == ("unknown", None, "`claude mcp get` timed out after 120s (2 attempts)")
    assert len(calls) == 2


def test_add_gets_a_single_attempt_and_a_timeout_fails_the_stage(monkeypatch, env):
    rec = env["rec"]
    adds = []
    real = rec.run

    def hung(cmd, *a, **k):
        if list(cmd[1:3]) == ["mcp", "add"]:
            adds.append(list(cmd))
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=1)
        return real(cmd, *a, **k)

    monkeypatch.setattr(gs_module.subprocess, "run", hung)
    result = CliRunner().invoke(gs_module.global_app, ["enable"])
    assert result.exit_code == 1, result.output
    assert len(adds) == 1


def test_unverifiable_entry_is_a_failed_stage_and_a_nonzero_exit(monkeypatch, env):
    monkeypatch.setattr(gs_module, "_mcp_entry_info", lambda: ("unknown", None, "probe broke"))
    result = CliRunner().invoke(gs_module.global_app, ["enable", "--json"])
    assert result.exit_code == 1, result.output
    stage = next(r for r in json.loads(result.output)["report"] if r["stage"] == "mcp")
    assert stage["status"] == "error"
    assert "left untouched" in stage["detail"]


def test_teag_472_update_global_step_keeps_the_failure_detail(monkeypatch, env):
    import cli.commands.doctor as doctor_module
    import cli.commands.update as update_module

    def reconcile_fails(**_kw):
        raise RuntimeError("plugin list failed")

    monkeypatch.setattr("cli.commands.refresh_marketplace._verify_profile_marketplace", lambda: None)
    monkeypatch.setattr("cli.commands.refresh_marketplace.run_user_scope_reconcile", reconcile_fails)
    env["rec"].scripts.insert(
        0,
        (
            ("claude", "mcp", "get"),
            subprocess.CompletedProcess(
                args=[], returncode=3, stdout="", stderr="starting\nError: probe broke token=sekret-value-1\n"
            ),
        ),
    )
    (env["cfg_dir"] / "config.yaml").write_text(
        f"server: http://localhost:9\nworkspace_root: {env['cfg_dir'].parent / 'ws'}\nglobal_scope: true\n",
        encoding="utf-8",
    )

    report: list[dict] = []
    update_module._step_global(report=report, quiet=True)

    assert report[0]["status"] == "error"
    assert "plugins=error (RuntimeError: plugin list failed)" in report[0]["detail"]
    assert "exited 3: starting Error: probe broke" in report[0]["detail"]
    assert "RuntimeError: plugin list failed" in (env["cfg_dir"] / "last-error.log").read_text(encoding="utf-8")
    assert "sekret-value-1" not in report[0]["detail"]
    mcp_row = next(
        r for r in doctor_module._collect_clients() if (r["client"], r["capability"]) == ("claude-code", "mcp")
    )
    assert "exited 3: starting Error: probe broke" in mcp_row["detail"]


def _payload_helper(monkeypatch, platform, binary, profile="default"):
    monkeypatch.setattr(gs_module.sys, "platform", platform)
    monkeypatch.setattr(gs_module, "_profile", lambda: profile)
    return json.loads(gs_module._http_mcp_payload("https://x.example/api/mcp/http", binary))["headersHelper"]


@pytest.mark.parametrize(
    ("platform", "binary", "expected"),
    [
        ("win32", r"C:\Users\u\.local\bin\agnes.EXE", r"C:\Users\u\.local\bin\agnes.EXE mcp headers"),
        ("win32", r"C:\Users\my user\bin\agnes.EXE", r'"C:\Users\my user\bin\agnes.EXE" mcp headers'),
        ("linux", "/opt/my bin/agnes", "'/opt/my bin/agnes' mcp headers"),
    ],
)
def test_http_helper_quotes_the_launcher_per_platform(monkeypatch, env, platform, binary, expected):
    assert _payload_helper(monkeypatch, platform, binary) == expected


@pytest.mark.parametrize(
    ("platform", "binary"),
    [
        ("win32", r"C:\Users\my user\bin\agnes.EXE"),
        ("linux", "/opt/my bin/agnes"),
        ("linux", "/opt/O'Brien/bin/agnes"),
    ],
)
def test_the_recorded_http_launcher_round_trips_its_quoting(monkeypatch, env, tmp_path, platform, binary):
    helper = _payload_helper(monkeypatch, platform, binary)
    claude_json = tmp_path / "claude.json"
    claude_json.write_text(json.dumps({"mcpServers": {"agnes_server": {"headersHelper": helper}}}))
    monkeypatch.setattr("cli.lib.session_paths.claude_json_path", lambda: claude_json)
    monkeypatch.setattr("cli.lib.launcher_quote.sys.platform", platform)
    assert gs_module._recorded_http_launcher() == binary


def test_windows_quoted_http_helper_is_still_recognised_as_ours(monkeypatch, env, tmp_path):
    helper = _payload_helper(monkeypatch, "win32", r"C:\Users\my user\bin\agnes.EXE")
    claude_json = tmp_path / "claude.json"
    claude_json.write_text(json.dumps({"mcpServers": {"agnes_server": {"headersHelper": helper}}}))
    monkeypatch.setattr("cli.lib.session_paths.claude_json_path", lambda: claude_json)
    assert gs_module._recorded_http_mcp_is_ours() is True


def test_disable_removal_is_bounded_and_a_stall_keeps_the_flag_on(monkeypatch, env):
    CliRunner().invoke(gs_module.global_app, ["enable"])
    ours = subprocess.CompletedProcess(
        args=[],
        returncode=0,
        stdout=_mcp_get_stdout("User config (available in all your projects)", command=env["agnes_bin"]),
        stderr="",
    )
    removes = []
    real = env["rec"].run

    def stalled(cmd, *a, **k):
        if list(cmd[1:4]) == ["mcp", "get", "agnes"]:
            return ours
        if list(cmd[1:3]) == ["mcp", "remove"]:
            removes.append(k.get("timeout"))
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=k.get("timeout"))
        return real(cmd, *a, **k)

    monkeypatch.setattr(gs_module.subprocess, "run", stalled)
    result = CliRunner().invoke(gs_module.global_app, ["disable"])
    assert result.exit_code == 1, result.output
    assert removes == [gs_module._MCP_CMD_TIMEOUT_S]
