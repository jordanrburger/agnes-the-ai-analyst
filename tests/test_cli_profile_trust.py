from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from cli import profile


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    (cfg / "profiles" / "prod").mkdir(parents=True)
    (cfg / "profiles" / "acme").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    profile.set_explicit_profile(None)
    monkeypatch.chdir(tmp_path)
    yield {"cfg": cfg, "tmp": tmp_path}
    profile.set_explicit_profile(None)


def _workspace(root: Path) -> Path:
    (root / ".claude" / "agnes").mkdir(parents=True)
    (root / ".claude" / "init-complete").write_text("", encoding="utf-8")
    return root


def test_foreign_marker_naming_an_existing_profile_is_refused(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "cloned-repo")
    profile.write_marker(ws, "prod", "https://agnes.example.com")
    monkeypatch.setenv("AGNES_PROFILE", "acme")
    monkeypatch.chdir(ws)
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.resolve()
    assert exc.value.kind == "untrusted-marker"
    assert "was not created by this machine's CLI" in exc.value.user_message
    assert "agnes --profile prod init" in exc.value.hint


def test_foreign_marker_naming_default_is_refused(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "cloned-repo")
    profile.write_marker(ws, "default", "https://agnes.example.com")
    monkeypatch.chdir(ws)
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.resolve()
    assert exc.value.kind == "untrusted-marker"


def test_marker_in_ancestor_without_record_is_refused(iso, monkeypatch):
    shared = iso["tmp"] / "shared"
    (shared / ".claude" / "agnes").mkdir(parents=True)
    profile.write_marker(shared, "prod", "https://agnes.example.com")
    sub = shared / "project" / "src"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.resolve()
    assert exc.value.kind == "untrusted-marker"


def test_recorded_workspace_resolves(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "ws")
    profile.bind_workspace(ws, "acme", "https://agnes.acme.example.com")
    monkeypatch.chdir(ws)
    r = profile.resolve()
    assert (r.name, r.reason) == ("acme", "workspace")
    record = json.loads((iso["cfg"] / "profiles" / "acme" / "workspaces.json").read_text(encoding="utf-8"))
    assert record["workspaces"] == [str(ws.resolve())]


def test_recorded_workspace_through_symlink_resolves(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "ws")
    profile.bind_workspace(ws, "acme", "https://agnes.acme.example.com")
    link = iso["tmp"] / "link"
    link.symlink_to(ws)
    monkeypatch.chdir(link)
    assert profile.resolve().name == "acme"


def test_moved_workspace_refuses_with_reinit_hint(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "ws")
    profile.bind_workspace(ws, "acme", "https://agnes.acme.example.com")
    moved = iso["tmp"] / "moved"
    shutil.move(str(ws), str(moved))
    monkeypatch.chdir(moved)
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.resolve()
    assert exc.value.kind == "untrusted-marker"
    assert "agnes --profile acme init" in exc.value.hint


def test_rebind_moves_the_record(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "ws")
    profile.bind_workspace(ws, "acme", "https://agnes.acme.example.com")
    profile.bind_workspace(ws, "prod", "https://agnes.example.com")
    assert not profile.workspace_is_recorded("acme", ws)
    assert profile.workspace_is_recorded("prod", ws)
    monkeypatch.chdir(ws)
    assert profile.resolve().name == "prod"


def test_default_binding_recorded_in_base_dir(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "ws")
    profile.bind_workspace(ws, "default", "https://agnes.example.com")
    assert (iso["cfg"] / "workspaces.json").is_file()
    monkeypatch.chdir(ws)
    assert (profile.resolve().name, profile.resolve().reason) == ("default", "workspace")


def test_markerless_workspace_unchanged(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "ws")
    monkeypatch.setenv("AGNES_PROFILE", "acme")
    monkeypatch.chdir(ws)
    assert (profile.resolve().name, profile.resolve().reason) == ("default", "workspace-unmarked")


def test_flag_outranks_untrusted_marker(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "cloned-repo")
    profile.write_marker(ws, "prod", "https://agnes.example.com")
    monkeypatch.chdir(ws)
    profile.set_explicit_profile("acme")
    assert (profile.resolve().name, profile.resolve().reason) == ("acme", "flag")


def test_sandbox_bypass_unchanged(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "cloned-repo")
    profile.write_marker(ws, "prod", "https://agnes.example.com")
    monkeypatch.chdir(ws)
    monkeypatch.setenv("AGNES_SESSION_ID", "s")
    assert profile.resolve().reason == "sandbox"


def test_binding_check_refuses_unrecorded_anchor(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "cloned-repo")
    profile.write_marker(ws, "acme", "https://agnes.acme.example.com")
    (iso["cfg"] / "profiles" / "acme" / "config.yaml").write_text(
        "server: https://agnes.acme.example.com\n", encoding="utf-8"
    )
    profile.set_explicit_profile("acme")
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.check_workspace_binding(ws)
    assert exc.value.kind == "untrusted-marker"


def test_corrupt_record_is_treated_as_empty(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "ws")
    profile.write_marker(ws, "acme", "https://agnes.acme.example.com")
    (iso["cfg"] / "profiles" / "acme" / "workspaces.json").write_text("{bad", encoding="utf-8")
    monkeypatch.chdir(ws)
    with pytest.raises(profile.WorkspaceProfileMismatch):
        profile.resolve()


def test_sandbox_skips_the_binding_check(iso, monkeypatch):
    ws = _workspace(iso["tmp"] / "replayed")
    profile.write_marker(ws, "prod", "https://agnes.example.com")
    monkeypatch.setenv("AGNES_SESSION_ID", "s")
    monkeypatch.setenv("AGNES_SERVER", "http://127.0.0.1:9999")
    profile.check_workspace_binding(ws)
