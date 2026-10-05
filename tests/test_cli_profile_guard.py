from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from cli import profile

ACME = "https://agnes.acme.example.com"
DEFAULT = "https://agnes.example.com"


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    acme = cfg / "profiles" / "acme"
    acme.mkdir(parents=True)
    (cfg / "config.yaml").write_text(f"server: {DEFAULT}\n", encoding="utf-8")
    (acme / "config.yaml").write_text(f"server: {ACME}\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    profile.set_explicit_profile(None)
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    yield {"cfg": cfg, "acme": acme, "tmp": tmp_path, "plain": plain, "home": home}
    profile.set_explicit_profile(None)


def _ws(root: Path, name: str | None = None, server: str | None = None) -> Path:
    (root / ".claude").mkdir(parents=True)
    (root / ".claude" / "init-complete").write_text("", encoding="utf-8")
    if name is not None:
        profile.bind_workspace(root, name, server or (ACME if name == "acme" else DEFAULT))
    return root


def test_acme_workspace_refuses_default(iso):
    ws = _ws(iso["tmp"] / "ws", "acme")
    profile.set_explicit_profile("default")
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.check_workspace_binding(ws)
    e = exc.value
    assert e.kind == "profile"
    assert e.user_message == (
        f"workspace {ws} is bound to CLI profile 'acme' ({ACME}), but this command runs as profile 'default' ({DEFAULT})"
    )
    assert e.hint == (
        "Run it as the workspace's profile: agnes --profile acme <command>; "
        "or re-bind the workspace: agnes --profile default init"
    )


def test_default_workspace_refuses_acme(iso):
    ws = _ws(iso["tmp"] / "ws", "default")
    with profile.activated("acme"), pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.check_workspace_binding(ws)
    assert exc.value.kind == "profile"


def test_matching_binding_passes(iso):
    ws = _ws(iso["tmp"] / "ws", "acme")
    with profile.activated("acme"):
        profile.check_workspace_binding(ws)


def test_unmarked_workspace_passes_for_default_and_refuses_acme(iso):
    ws = _ws(iso["tmp"] / "ws")
    profile.check_workspace_binding(ws)
    with profile.activated("acme"), pytest.raises(profile.WorkspaceProfileMismatch):
        profile.check_workspace_binding(ws)


def test_server_mismatch_for_recreated_profile(iso):
    ws = _ws(iso["tmp"] / "ws", "acme")
    (iso["acme"] / "config.yaml").write_text("server: https://other.example.com\n", encoding="utf-8")
    with profile.activated("acme"), pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.check_workspace_binding(ws)
    assert exc.value.kind == "server"
    assert f"auth login --server {ACME}" in exc.value.hint


def test_server_mismatch_from_env(iso, monkeypatch):
    ws = _ws(iso["tmp"] / "ws", "acme")
    monkeypatch.setenv("AGNES_SERVER", "https://other.example.com")
    with profile.activated("acme"), pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.check_workspace_binding(ws)
    assert exc.value.kind == "server"


def test_missing_profile(iso):
    import shutil

    ws = _ws(iso["tmp"] / "ws", "acme")
    shutil.rmtree(iso["acme"])
    with profile.activated("acme"), pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.check_workspace_binding(ws)
    assert exc.value.kind in ("missing-profile", "untrusted-marker")


@pytest.mark.parametrize("server", [ACME + "/", "HTTPS://Agnes.Acme.Example.com", "https://agnes.acme.example.com:443"])
def test_server_normalisation(iso, server):
    ws = _ws(iso["tmp"] / "ws", "acme", server)
    with profile.activated("acme"):
        profile.check_workspace_binding(ws)


def test_resolver_refuses_env_dir(iso, monkeypatch):
    from cli.lib.workspace_resolve import resolve_data_workspace

    ws = _ws(iso["tmp"] / "ws", "acme")
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(ws))
    with pytest.raises(profile.WorkspaceProfileMismatch):
        resolve_data_workspace()


def test_resolver_refuses_cwd_when_flag_differs(iso, monkeypatch):
    from cli.lib.workspace_resolve import resolve_data_workspace

    ws = _ws(iso["tmp"] / "ws", "acme")
    monkeypatch.chdir(ws)
    profile.set_explicit_profile("default")
    with pytest.raises(profile.WorkspaceProfileMismatch):
        resolve_data_workspace()


def test_resolver_refuses_anchor_from_subdirectory(iso, monkeypatch):
    from cli.lib.workspace_resolve import resolve_data_workspace

    ws = _ws(iso["tmp"] / "ws", "acme")
    (iso["cfg"] / "config.yaml").write_text(f"server: {DEFAULT}\nworkspace_root: {ws}\n", encoding="utf-8")
    with pytest.raises(profile.WorkspaceProfileMismatch):
        resolve_data_workspace()


def test_resolver_accepts_own_workspace(iso, monkeypatch):
    from cli.lib.workspace_resolve import resolve_data_workspace

    ws = _ws(iso["tmp"] / "ws", "acme")
    monkeypatch.chdir(ws)
    assert resolve_data_workspace() == ws.resolve()


def test_update_resolver_refuses_foreign_anchor(iso, monkeypatch):
    from cli.commands.update import _resolve_workspace

    ws = _ws(iso["tmp"] / "ws", "acme")
    (iso["cfg"] / "config.yaml").write_text(f"server: {DEFAULT}\nworkspace_root: {ws}\n", encoding="utf-8")
    with pytest.raises(profile.WorkspaceProfileMismatch):
        _resolve_workspace()


def test_push_refuses_foreign_workspace(iso, monkeypatch):
    from cli.main import app
    from tests._cli import CliRunner

    ws = _ws(iso["tmp"] / "ws", "acme")
    (iso["cfg"] / "config.yaml").write_text(f"server: {DEFAULT}\nworkspace_root: {ws}\n", encoding="utf-8")
    (iso["cfg"] / "token.json").write_text('{"access_token": "t", "email": "a@x"}', encoding="utf-8")
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    uploads = []
    monkeypatch.setattr("cli.commands.push._upload_one", lambda *a, **k: uploads.append(a) or (True, {}))
    result = CliRunner().invoke(app, ["push", "--quiet"])
    assert result.exit_code != 0
    assert isinstance(result.exception, profile.WorkspaceProfileMismatch)
    assert uploads == []


def test_main_renders_mismatch(iso):
    ws = _ws(iso["tmp"] / "ws", "acme")
    import os

    env = {k: v for k, v in os.environ.items() if k not in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER")}
    env.update({"HOME": str(iso["home"]), "AGNES_CONFIG_DIR": str(iso["cfg"]), "AGNES_NO_UPDATE_CHECK": "1"})
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    (iso["cfg"] / "config.yaml").write_text(f"server: {DEFAULT}\nworkspace_root: {ws}\n", encoding="utf-8")
    (iso["cfg"] / "token.json").write_text('{"access_token": "t", "email": "a@x"}', encoding="utf-8")
    r = subprocess.run(
        [sys.executable, "-m", "cli.main", "push", "--quiet"],
        cwd=iso["plain"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 2
    assert r.stderr.startswith(f"error: workspace {ws} is bound to CLI profile 'acme'")
    assert "agnes --profile acme <command>" in r.stderr
