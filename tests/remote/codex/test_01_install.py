import json
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(1)]

RAILS_BEGIN = "<!-- agnes:begin -->"
ROOT_MARKER = ".agnes/workspace.json"


def instance_host(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.hostname}:{parts.port}" if parts.port else str(parts.hostname)


def report_of(done) -> dict:
    try:
        return json.loads(done.stdout)
    except ValueError:
        pytest.fail(f"no JSON report (rc={done.returncode}): {(done.stdout + done.stderr)[-1500:]}")


def init_claude_workspace(driver, ws: Path):
    return driver.agnes(
        "init",
        "--server-url",
        driver.base_url,
        "--workspace",
        str(ws),
        "--no-shortcut",
        cwd=ws,
        timeout=900,
    )


def hook_calls(calls: list[dict]) -> list[list[str]]:
    return [c["args"] for c in calls if c.get("args", [])[:1] == ["hook"]]


@pytest.mark.scenario("1.1")
@pytest.mark.matrix_row("enable-update-no-upload")
def test_onboard_writes_workspace_global_layer_and_policy(driver, evidence):
    ws = driver.workspace()
    done = driver.onboard(ws)
    report = report_of(done)
    evidence(workspace=str(ws), overall=report.get("overall"), steps=report.get("steps"))
    assert done.returncode == 0, (done.stdout + done.stderr)[-2000:]
    assert report["overall"] == "ok", report.get("steps")

    manifest = json.loads((ws / ROOT_MARKER).read_text())
    assert "codex" in manifest["clients"]
    assert manifest["server"].rstrip("/") == driver.base_url.rstrip("/")

    assert (ws / "AGENTS.md").is_file()
    assert (ws / "CLAUDE.md").read_text().startswith("@AGENTS.md")

    host = instance_host(driver.base_url)
    project = tomllib.loads((ws / ".codex" / "config.toml").read_text())
    proxy = project["features"]["network_proxy"]
    assert proxy["enabled"] is True
    assert proxy["domains"] == {host: "allow"}
    assert project["sandbox_workspace_write"]["network_access"] is True

    user = tomllib.loads((driver.home / ".codex" / "config.toml").read_text())
    assert {"agnes", "agnes_server"} <= set(user["mcp_servers"])
    assert ROOT_MARKER in user["project_root_markers"]
    assert RAILS_BEGIN in (driver.home / ".codex" / "AGENTS.md").read_text()

    policy = json.loads((ws / ".claude" / "agnes" / "content-export.json").read_text())
    assert policy["session_content_export"] is True


@pytest.mark.scenario("1.2")
def test_onboard_refuses_missing_and_home_folders(driver, evidence):
    missing = (driver.root / "does-not-exist").resolve()
    refused = driver.agnes("onboard", "--client", "codex", "--workspace", str(missing), "--json")
    report = report_of(refused)
    evidence(missing=report)
    assert refused.returncode == 23
    assert report["overall"] == "refused" and report["dir_status"] == "missing"
    assert f"mkdir -p {missing}" in report["next"]
    assert not missing.exists()

    home = driver.agnes("onboard", "--client", "codex", "--workspace", str(driver.home), "--json")
    home_report = report_of(home)
    evidence(home=home_report)
    assert home.returncode == 21
    assert home_report["overall"] == "refused" and home_report["dir_status"] == "unsafe"
    assert "mkdir -p" in home_report["next"]
    assert not (driver.home / ROOT_MARKER).exists()
    assert not (driver.home / "AGENTS.md").exists()


@pytest.mark.scenario("1.3")
def test_add_codex_to_a_claude_workspace_keeps_user_content(driver, evidence):
    ws = driver.workspace()
    first = init_claude_workspace(driver, ws)
    assert first.returncode == 0, (first.stdout + first.stderr)[-2000:]
    assert not (ws / "AGENTS.md").exists()
    claude = ws / "CLAUDE.md"
    claude.write_text(claude.read_text() + "\n## My own notes\nKEEP-ME-1-3\n")

    added = driver.agnes("init", "--workspace", str(ws), "--client", "codex", cwd=ws, timeout=600)
    evidence(add_tail=(added.stdout + added.stderr)[-1500:])
    assert added.returncode == 0, (added.stdout + added.stderr)[-2000:]

    agents_text = (ws / "AGENTS.md").read_text()
    claude_text = claude.read_text()
    assert "KEEP-ME-1-3" in agents_text
    assert claude_text.startswith("@AGENTS.md") or "KEEP-ME-1-3" in claude_text
    manifest = json.loads((ws / ROOT_MARKER).read_text())
    assert manifest["clients"] == ["claude-code", "codex"]


@pytest.mark.scenario("1.4")
def test_non_git_workspace_opened_from_a_subfolder_finds_the_root(onboarded, evidence):
    driver, ws = onboarded
    assert not (ws / ".git").exists()
    skill = ws / ".claude" / "skills" / "acc-workspace-skill-1-4"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: acc-workspace-skill-1-4\ndescription: acceptance probe skill\n---\nprobe\n"
    )
    linked = driver.agnes("init", "--workspace", str(ws), "--client", "codex", cwd=ws, timeout=600)
    assert linked.returncode == 0, (linked.stdout + linked.stderr)[-2000:]
    assert (ws / ".agents" / "skills" / "acc-workspace-skill-1-4" / "SKILL.md").is_file()

    sub = ws / "projects" / "demo"
    sub.mkdir(parents=True)
    seen = driver.codex("debug", "prompt-input", cwd=sub).stdout
    evidence(prompt_bytes=len(seen))
    assert "# AGENTS.md instructions" in seen
    assert str(ws) in seen
    assert "agnes:begin" in seen
    assert "acc-workspace-skill-1-4" in seen


@pytest.mark.scenario("1.5")
def test_unreviewed_hooks_do_not_run_and_status_says_so(onboarded, evidence):
    driver, ws = onboarded
    status = driver.agnes("global", "status", "--client", "codex", "--json", cwd=ws)
    rows = report_of(status)["artifacts"]
    hooks = [r for r in rows if r["artifact"] == "codex/hooks"]
    evidence(hooks=hooks)
    assert hooks and hooks[0]["state"] == "awaiting_review", rows

    before = len(driver.invocations())
    unreviewed = driver.exec("say hi", cwd=ws, steps=[], hooks=False)
    assert unreviewed.returncode == 0, unreviewed.stderr[-1500:]
    assert hook_calls(driver.invocations()[before:]) == []

    before = len(driver.invocations())
    trusted = driver.exec("say hi", cwd=ws, steps=[], hooks=True)
    assert trusted.returncode == 0, trusted.stderr[-1500:]
    ran = hook_calls(driver.invocations()[before:])
    evidence(hooks_after_trust=ran)
    assert ["hook", "session-start", "--client", "codex"] in ran


@pytest.mark.scenario("1.6")
def test_onboard_twice_is_idempotent(onboarded, evidence):
    driver, ws = onboarded
    user_cfg = driver.home / ".codex" / "config.toml"
    project_cfg = ws / ".codex" / "config.toml"
    rails = driver.home / ".codex" / "AGENTS.md"
    before = {p: p.read_text() for p in (user_cfg, project_cfg, rails, ws / "CLAUDE.md", ws / ROOT_MARKER)}

    again = driver.onboard(ws)
    report = report_of(again)
    evidence(steps=report.get("steps"))
    assert again.returncode == 0, (again.stdout + again.stderr)[-2000:]
    init_rows = [s for s in report["steps"] if s["step"] == "init"]
    assert init_rows and init_rows[0]["status"] == "already-configured", init_rows

    for path, text in before.items():
        assert path.read_text() == text, f"{path} changed on the second onboard"
    assert rails.read_text().count(RAILS_BEGIN) == 1
