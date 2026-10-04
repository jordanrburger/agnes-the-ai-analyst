from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import cli.commands.refresh_marketplace as rm
from cli import profile


class _Recorder:
    def __init__(self, clone: Path | None = None):
        self.calls: list[list[str]] = []
        self.scripts: dict[tuple[str, ...], str] = {}
        self.clone = clone
        self.added_names: list[str] = []

    def run(self, cmd, *args, **kwargs):
        cmd = list(cmd)
        self.calls.append(cmd)
        if cmd[:4] == ["claude", "plugin", "marketplace", "add"]:
            manifest = Path(cmd[4]) / ".claude-plugin" / "marketplace.json"
            self.added_names.append(json.loads(manifest.read_text(encoding="utf-8"))["name"])
        for prefix, stdout in sorted(self.scripts.items(), key=lambda kv: -len(kv[0])):
            if tuple(cmd[: len(prefix)]) == prefix:
                return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    (cfg / "profiles" / "acme").mkdir(parents=True)
    (cfg / "profiles" / "acme" / "token.json").write_text(
        json.dumps({"access_token": "t", "email": "a@x", "server": "https://agnes.acme.example.com"})
    )
    (cfg / "profiles" / "acme" / "config.yaml").write_text("server: https://agnes.acme.example.com\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "CLAUDE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    monkeypatch.setattr(rm.shutil, "which", lambda n: "claude" if n == "claude" else None)
    profile.set_explicit_profile(None)
    monkeypatch.chdir(tmp_path)
    yield {"home": home, "cfg": cfg, "tmp": tmp_path}
    profile.set_explicit_profile(None)


def _clone(root: Path, name: str) -> Path:
    (root / ".git").mkdir(parents=True)
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "marketplace.json").write_text(json.dumps({"name": name, "plugins": []}))
    return root


@pytest.mark.parametrize("with_config_dir", [False, True])
def test_claude_json_path_follows_claude_config_dir(iso, monkeypatch, with_config_dir):
    from cli.lib.session_paths import claude_json_path

    if with_config_dir:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(iso["tmp"] / "claude-cfg"))
        assert claude_json_path() == iso["tmp"] / "claude-cfg" / ".claude.json"
    else:
        assert claude_json_path() == iso["home"] / ".claude.json"


@pytest.mark.parametrize("with_config_dir", [False, True])
def test_recorded_http_entry_is_read_from_the_claude_config_dir(iso, monkeypatch, with_config_dir):
    import cli.commands.global_scope as gs

    target = iso["tmp"] / "claude-cfg" if with_config_dir else iso["home"]
    if with_config_dir:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(target))
    target.mkdir(exist_ok=True)
    (target / ".claude.json").write_text(
        json.dumps({"mcpServers": {"agnes_server": {"headersHelper": "/x/agnes mcp headers"}}})
    )
    assert gs._recorded_http_mcp_is_ours() is True


def test_profile_remove_entry_check_reads_the_claude_config_dir(iso, monkeypatch):
    from cli.commands.profile import _user_scope_mcp_names

    target = iso["tmp"] / "claude-cfg"
    target.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(target))
    (target / ".claude.json").write_text(json.dumps({"mcpServers": {"agnes-acme": {}}}))
    assert _user_scope_mcp_names() == {"agnes-acme"}
