import json
import time
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

import pytest

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(10)]

RAILS_BEGIN = "<!-- agnes:begin -->"
ROOT_MARKER = ".agnes/workspace.json"
HOOKS_PLUGIN_ID = "agnes-hooks@agnes-local"


def instance_host(base_url: str) -> str:
    parts = urlsplit(base_url)
    return f"{parts.hostname}:{parts.port}" if parts.port else str(parts.hostname)


def tree(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def ok(done) -> None:
    assert done.returncode == 0, (done.stdout + done.stderr)[-2000:]


def without_lock_contention(run):
    for _ in range(24):
        done = run()
        if "holds the convergence lock" not in (done.stdout + done.stderr):
            return done
        time.sleep(5)
    return done


def installed_plugins(driver) -> list[str]:
    listing = driver.codex("plugin", "list", "--json")
    payload = json.loads(listing.stdout or "{}")
    return sorted(
        entry["pluginId"]
        for key in ("installed", "available")
        for entry in payload.get(key) or []
        if isinstance(entry, dict) and entry.get("installed") and entry.get("pluginId")
    )


@pytest.mark.scenario("10.1")
def test_remove_client_and_disable_restore_everything(driver, evidence):
    ws = driver.workspace()
    ok(
        driver.agnes(
            "init",
            "--server-url",
            driver.base_url,
            "--workspace",
            str(ws),
            "--no-shortcut",
            cwd=ws,
            timeout=900,
        )
    )
    claude_before = (ws / "CLAUDE.md").read_bytes()
    files_before = tree(ws)
    user_cfg = driver.home / ".codex" / "config.toml"
    user_cfg.write_text('model = "mine"\n')

    ok(driver.agnes("init", "--workspace", str(ws), "--client", "codex", cwd=ws, timeout=600))
    ok(without_lock_contention(lambda: driver.agnes("global", "enable", "--client", "codex", cwd=ws, timeout=600)))
    assert (ws / "AGENTS.md").is_file()
    assert {"agnes", "agnes_server"} <= set(tomllib.loads(user_cfg.read_text())["mcp_servers"])
    plugins_enabled = installed_plugins(driver)
    evidence(plugins_while_enabled=plugins_enabled)
    assert HOOKS_PLUGIN_ID in plugins_enabled

    removed = driver.agnes("init", "--workspace", str(ws), "--remove-client", "codex", cwd=ws)
    disabled = without_lock_contention(
        lambda: driver.agnes("global", "disable", "--client", "codex", cwd=ws, timeout=300)
    )
    evidence(
        remove_tail=(removed.stdout + removed.stderr)[-800:],
        disable_tail=(disabled.stdout + disabled.stderr)[-800:],
    )
    ok(removed)
    ok(disabled)

    assert (ws / "CLAUDE.md").read_bytes() == claude_before
    assert not (ws / "AGENTS.md").exists()
    assert not (ws / ".codex").exists()
    assert not (ws / ".agents").exists()
    assert not (ws / ROOT_MARKER).exists()
    assert tree(ws) == files_before, sorted(tree(ws) ^ files_before)

    user = tomllib.loads(user_cfg.read_text())
    evidence(user_config_after=user)
    assert user.get("model") == "mine"
    assert not {"agnes", "agnes_server"} & set(user.get("mcp_servers") or {})
    domains = ((user.get("features") or {}).get("network_proxy") or {}).get("domains") or {}
    assert instance_host(driver.base_url) not in domains
    assert ROOT_MARKER not in (user.get("project_root_markers") or []), "project_root_markers still names Agnes"

    for rails in (driver.home / ".codex" / "AGENTS.md", driver.home / ".codex" / "AGENTS.override.md"):
        assert not rails.exists() or RAILS_BEGIN not in rails.read_text()

    plugins_after = installed_plugins(driver)
    evidence(plugins_after=plugins_after)
    assert not [p for p in plugins_after if p.endswith("@agnes") or p == HOOKS_PLUGIN_ID]
