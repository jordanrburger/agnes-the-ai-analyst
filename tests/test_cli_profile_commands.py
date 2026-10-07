from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from cli import profile
from tests._cli import CliRunner

ACME = "https://agnes.acme.example.com"


def _jwt(jti: str, exp: int | None = None) -> str:
    import jwt

    claims = {"jti": jti, "email": "a@example.com"}
    if exp is not None:
        claims["exp"] = exp
    return jwt.encode(claims, "k", algorithm="HS256")


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    monkeypatch.setattr("cli.commands.global_scope._claude_cmd", lambda: None)
    profile.set_explicit_profile(None)
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.chdir(plain)
    (cfg / "config.yaml").write_text("server: https://agnes.example.com\n", encoding="utf-8")
    (cfg / "token.json").write_text(
        json.dumps({"access_token": _jwt("t-default"), "email": "d@example.com"}), encoding="utf-8"
    )
    acme = cfg / "profiles" / "acme"
    acme.mkdir(parents=True)
    (acme / "config.yaml").write_text(f"server: {ACME}\nworkspace_root: /work/acme\n", encoding="utf-8")
    (acme / "token.json").write_text(
        json.dumps({"access_token": _jwt("t-acme", 4102444800), "email": "a@example.com", "server": ACME}),
        encoding="utf-8",
    )
    (cfg / "profiles" / "other").mkdir()
    (cfg / "profiles" / "other" / "config.yaml").write_text(
        "server: https://agnes.other.example.com\n", encoding="utf-8"
    )
    yield {"cfg": cfg, "home": home, "acme": acme, "tmp": tmp_path}
    profile.set_explicit_profile(None)


def _app():
    from cli.main import app

    return app


def _tree(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def test_list_json(iso, monkeypatch):
    monkeypatch.setattr("sys.argv", ["agnes", "profile", "list"])
    before = _tree(iso["cfg"])
    result = CliRunner().invoke(_app(), ["profile", "list", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["active"] == "default"
    rows = {r["name"]: r for r in data["profiles"]}
    assert list(rows) == ["default", "acme", "other"]
    assert rows["acme"]["server"] == ACME
    assert rows["acme"]["email"] == "a@example.com"
    assert rows["acme"]["token_expires_in_days"] > 0
    assert rows["acme"]["workspace_root"] == "/work/acme"
    assert rows["other"]["signed_in"] is False and rows["other"]["email"] is None
    assert rows["default"]["active"] is True and rows["acme"]["active"] is False
    assert _tree(iso["cfg"]) == before


def test_list_text_marks_active(iso, monkeypatch):
    monkeypatch.setattr("sys.argv", ["agnes", "profile", "list"])
    result = CliRunner().invoke(_app(), ["--profile", "acme", "profile", "list"])
    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0].split() == ["NAME", "SERVER", "EMAIL", "TOKEN", "WORKSPACE"]
    assert any(line.startswith("* acme") for line in lines)
    assert any(line.startswith("  other") and " none " in line for line in lines)


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("flag", "flag"),
        ("env", "env"),
        ("none", "default"),
        ("workspace", "workspace"),
        ("unmarked", "workspace-unmarked"),
    ],
)
def test_show_reasons(iso, monkeypatch, setup, reason):
    args = ["profile", "show", "--json"]
    if setup == "flag":
        args = ["--profile", "acme", *args]
    elif setup == "env":
        monkeypatch.setenv("AGNES_PROFILE", "acme")
    elif setup in ("workspace", "unmarked"):
        ws = iso["tmp"] / "ws"
        (ws / ".claude").mkdir(parents=True)
        (ws / ".claude" / "init-complete").write_text("", encoding="utf-8")
        if setup == "workspace":
            profile.bind_workspace(ws, "acme", ACME)
        monkeypatch.chdir(ws)
    monkeypatch.setattr("sys.argv", ["agnes", *args])
    result = CliRunner().invoke(_app(), args)
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["reason"] == reason


def test_show_sandbox(iso, monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ID", "s")
    monkeypatch.setattr("sys.argv", ["agnes", "profile", "show"])
    result = CliRunner().invoke(_app(), ["profile", "show", "--json"])
    assert json.loads(result.stdout)["reason"] == "sandbox"


def test_remove_default_refused(iso):
    result = CliRunner().invoke(_app(), ["profile", "remove", "default", "--yes"])
    assert result.exit_code == 2
    assert "use agnes auth logout" in result.output


def test_remove_unknown_lists_profiles(iso):
    result = CliRunner().invoke(_app(), ["profile", "remove", "nope", "--yes"])
    assert result.exit_code != 0
    assert isinstance(result.exception, profile.ProfileNotFound)
    assert result.exception.existing == ["default", "acme", "other"]


def test_remove_declined_changes_nothing(iso):
    before = _tree(iso["cfg"])
    result = CliRunner().invoke(_app(), ["profile", "remove", "acme"], input="n\n")
    assert result.exit_code != 0
    assert _tree(iso["cfg"]) == before


def test_remove_revokes_with_own_token_against_own_server(iso, monkeypatch):
    calls = []

    def fake_delete(path, **kwargs):
        from cli.config import get_server_url

        calls.append((get_server_url(), path, kwargs["headers"]["Authorization"]))

        class _R:
            status_code = 204

        return _R()

    monkeypatch.setattr("cli.client.api_delete", fake_delete)
    recorded = []

    def fake_run(cmd, *a, **k):
        recorded.append(list(cmd))
        if cmd[-1] == "--json":
            return subprocess.CompletedProcess(
                cmd, 0, stdout=json.dumps([{"name": "agnes-acme", "path": "/x"}]), stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr("cli.commands.refresh_marketplace.shutil.which", lambda n: "claude" if n == "claude" else None)
    monkeypatch.setattr("subprocess.run", fake_run)
    agnes_dir = iso["home"] / ".agnes" / "profiles" / "acme"
    (agnes_dir / "marketplace").mkdir(parents=True)
    result = CliRunner().invoke(_app(), ["profile", "remove", "acme", "--yes", "--json"])
    assert result.exit_code == 0, result.output
    assert calls == [(ACME, "/auth/tokens/t-acme", f"Bearer {_jwt('t-acme', 4102444800)}")]
    assert ["claude", "plugin", "marketplace", "remove", "agnes-acme"] in recorded
    data = json.loads(result.stdout)
    assert data["server_token_revoked"] is True and data["marketplace_unregistered"] is True
    assert data["workspace_root"] == "/work/acme"
    assert not iso["acme"].exists()
    assert not agnes_dir.exists()
    assert (iso["cfg"] / "token.json").exists()
    assert (iso["cfg"] / "profiles" / "other").is_dir()
    assert profile.explicit_profile() is None


def test_remove_prints_workspace_sentence(iso, monkeypatch):
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda token=None: False)
    monkeypatch.setattr("cli.commands.profile._unregister_marketplace", lambda name: False)
    result = CliRunner().invoke(_app(), ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Workspace /work/acme is now bound to a removed profile" in result.stdout


def test_remove_refuses_symlinked_profile_dir(iso, monkeypatch):
    import shutil

    outside = iso["tmp"] / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x", encoding="utf-8")
    shutil.copy(iso["acme"] / "config.yaml", outside / "config.yaml")
    shutil.rmtree(iso["acme"])
    iso["acme"].symlink_to(outside, target_is_directory=True)
    monkeypatch.setattr("cli.commands.auth._revoke_server_token", lambda token=None: False)
    result = CliRunner().invoke(_app(), ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 2
    assert "refusing to delete" in result.output
    assert (outside / "keep.txt").exists()


def test_remove_refused_in_sandbox(iso, monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ID", "s")
    result = CliRunner().invoke(_app(), ["profile", "remove", "acme", "--yes"])
    assert result.exit_code == 2
    assert iso["acme"].exists()
