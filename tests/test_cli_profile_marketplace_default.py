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


def test_default_detects_agnes_pointing_at_another_profiles_clone(iso, monkeypatch):
    rec = _Recorder()
    rec.scripts[("claude", "plugin", "marketplace", "list", "--json")] = json.dumps(
        [{"name": "agnes", "path": str(iso["home"] / ".agnes" / "profiles" / "acme" / "marketplace")}]
    )
    monkeypatch.setattr(rm.subprocess, "run", rec.run)
    reason = rm._verify_profile_marketplace()
    assert reason is not None and "profiles" in reason


@pytest.mark.parametrize("path", ["/somewhere/custom/marketplace", None])
def test_default_keeps_todays_behaviour_for_other_paths(iso, monkeypatch, path):
    rec = _Recorder()
    rec.scripts[("claude", "plugin", "marketplace", "list", "--json")] = json.dumps(
        [{"name": "agnes", **({"path": path} if path else {})}]
    )
    monkeypatch.setattr(rm.subprocess, "run", rec.run)
    assert rm._verify_profile_marketplace() is None


def test_default_recovery_repoints_a_hijacked_agnes(iso, monkeypatch):
    _clone(iso["home"] / ".agnes" / "marketplace", "agnes")
    rec = _Recorder()
    rec.scripts[("claude", "plugin", "marketplace", "list", "--json")] = json.dumps(
        [{"name": "agnes", "path": str(iso["home"] / ".agnes" / "profiles" / "acme" / "marketplace")}]
    )
    monkeypatch.setattr(rm.subprocess, "run", rec.run)
    assert rm._ensure_marketplace_registered() is True
    assert rec.added_names == ["agnes"]
    adds = [c for c in rec.calls if c[:4] == ["claude", "plugin", "marketplace", "add"]]
    assert adds == [["claude", "plugin", "marketplace", "add", str(iso["home"] / ".agnes" / "marketplace")]]
