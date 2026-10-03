from __future__ import annotations

import json
from pathlib import Path

import pytest

from cli import profile


@pytest.fixture
def iso(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(cfg))
    for name in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER", "AGNES_TOKEN", "AGNES_LOCAL_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("cli.profile.agnes_home", lambda: home / ".agnes")
    profile.set_explicit_profile(None)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    yield {"home": home, "cfg": cfg, "tmp": tmp_path, "work": work}
    profile.set_explicit_profile(None)


def _marked_workspace(root: Path, name: str, server: str = "https://agnes.acme.example.com") -> Path:
    (root / ".claude" / "agnes").mkdir(parents=True)
    (root / ".claude" / "init-complete").write_text("", encoding="utf-8")
    profile.write_marker(root, name, server)
    return root


@pytest.mark.parametrize("name", ["a", "acme", "a-1", "default", "0x", "a" * 32])
def test_validate_name_accepts(name):
    assert profile.validate_name(name) == name


@pytest.mark.parametrize("name", ["Acme", "-a", "a_b", "a" * 33, "", "../x", "default/..", "a b", "acme\n"])
def test_validate_name_rejects(name):
    with pytest.raises(profile.InvalidProfileName):
        profile.validate_name(name)


def test_profile_dirs(iso):
    base = iso["cfg"]
    assert profile.config_base() == base
    assert profile.profile_config_dir("default") == base
    assert profile.profile_config_dir("acme") == base / "profiles" / "acme"
    assert not (base / "profiles").exists()
    assert profile.profile_agnes_dir("default") == iso["home"] / ".agnes"
    assert profile.profile_agnes_dir("acme") == iso["home"] / ".agnes" / "profiles" / "acme"
    assert not (iso["home"] / ".agnes").exists()
    assert profile.profile_config_dir("acme", create=True).is_dir()
    assert profile.install_state_dir() == base


def test_config_base_without_env(iso, monkeypatch):
    monkeypatch.delenv("AGNES_CONFIG_DIR")
    assert profile.config_base() == iso["home"] / ".config" / "agnes"


def test_bootstrap_token_path(iso):
    assert profile.bootstrap_token_path("default") == iso["home"] / ".agnes" / "token"
    assert profile.bootstrap_token_path("acme") == iso["home"] / ".agnes" / "profiles" / "acme" / "token"
    with profile.activated("acme"):
        assert profile.bootstrap_token_path() == iso["home"] / ".agnes" / "profiles" / "acme" / "token"


def test_list_profiles_ignores_invalid_entries(iso):
    base = iso["cfg"] / "profiles"
    (base / "zeta").mkdir(parents=True)
    (base / "acme").mkdir()
    (base / "Bad_Name").mkdir()
    (base / "file").write_text("", encoding="utf-8")
    assert profile.list_profiles() == ["default", "acme", "zeta"]
    assert profile.profile_exists("default")
    assert profile.profile_exists("acme")
    assert not profile.profile_exists("nope")


def test_list_profiles_without_profiles_dir(iso):
    assert profile.list_profiles() == ["default"]


def test_resolve_default(iso):
    r = profile.resolve()
    assert (r.name, r.reason, r.workspace) == ("default", "default", None)
    assert profile.active_profile() == "default"
    assert profile.is_default()


def test_sandbox_beats_flag(iso, monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_ID", "s")
    profile.set_explicit_profile("acme")
    assert (profile.resolve().name, profile.resolve().reason) == ("default", "sandbox")


def test_flag_beats_marker(iso):
    _marked_workspace(iso["work"], "acme")
    profile.set_explicit_profile("other")
    assert (profile.resolve().name, profile.resolve().reason) == ("other", "flag")


def test_marker_beats_env(iso, monkeypatch):
    ws = _marked_workspace(iso["work"], "acme")
    monkeypatch.setenv("AGNES_PROFILE", "other")
    r = profile.resolve()
    assert (r.name, r.reason, r.workspace) == ("acme", "workspace", ws)


def test_walk_up_finds_marker_from_subdirectory(iso, monkeypatch):
    ws = _marked_workspace(iso["work"], "acme")
    sub = ws / "a" / "b"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    r = profile.resolve()
    assert (r.name, r.reason, r.workspace) == ("acme", "workspace", ws)


def test_unmarked_workspace_is_default_even_with_env(iso, monkeypatch):
    (iso["work"] / ".claude").mkdir()
    (iso["work"] / ".claude" / "init-complete").write_text("", encoding="utf-8")
    monkeypatch.setenv("AGNES_PROFILE", "acme")
    r = profile.resolve()
    assert (r.name, r.reason, r.workspace) == ("default", "workspace-unmarked", iso["work"])


@pytest.mark.parametrize("value", ["", "default"])
def test_env_empty_or_default(iso, monkeypatch, value):
    monkeypatch.setenv("AGNES_PROFILE", value)
    assert (profile.resolve().name, profile.resolve().reason) == ("default", "env")


def test_env_named(iso, monkeypatch):
    monkeypatch.setenv("AGNES_PROFILE", "acme")
    assert (profile.resolve().name, profile.resolve().reason) == ("acme", "env")


def test_invalid_env_raises_only_when_reached(iso, monkeypatch):
    monkeypatch.setenv("AGNES_PROFILE", "Bad")
    with pytest.raises(profile.InvalidProfileName) as exc:
        profile.resolve()
    assert "AGNES_PROFILE='Bad'" in exc.value.user_message
    _marked_workspace(iso["work"], "acme")
    assert profile.resolve().name == "acme"


def test_activated_restores(iso):
    assert profile.explicit_profile() is None
    with profile.activated("acme"):
        assert profile.active_profile() == "acme"
        with profile.activated("other"):
            assert profile.active_profile() == "other"
        assert profile.active_profile() == "acme"
    assert profile.explicit_profile() is None


def test_activated_validates(iso):
    with pytest.raises(profile.InvalidProfileName), profile.activated("Bad"):
        pass


def test_invalid_marker_raises(iso):
    (iso["work"] / ".claude" / "agnes").mkdir(parents=True)
    (iso["work"] / profile.MARKER_RELPATH).write_text("{not json", encoding="utf-8")
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.resolve()
    assert exc.value.kind == "invalid-marker"


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["agnes", "--profile", "acme", "update"], (["agnes", "update"], "acme")),
        (["agnes", "update", "--profile", "acme", "--quiet"], (["agnes", "update", "--quiet"], "acme")),
        (["agnes", "query", "--profile=acme", "select 1"], (["agnes", "query", "select 1"], "acme")),
        (["agnes", "query", "--", "--profile", "acme"], (["agnes", "query", "--", "--profile", "acme"], None)),
        (["agnes", "query", "select '--profile acme'"], (["agnes", "query", "select '--profile acme'"], None)),
        (["agnes", "catalog"], (["agnes", "catalog"], None)),
        (["agnes", "--profile", "default", "whoami"], (["agnes", "whoami"], "default")),
    ],
)
def test_strip_profile_argv(argv, expected):
    assert profile.strip_profile_argv(argv) == expected


@pytest.mark.parametrize(
    "argv",
    [
        ["agnes", "--profile", "a", "update", "--profile", "b"],
        ["agnes", "--profile=a", "--profile=a"],
        ["agnes", "update", "--profile"],
        ["agnes", "--profile=", "update"],
        ["agnes", "--profile", "Bad", "update"],
    ],
)
def test_strip_profile_argv_errors(argv):
    with pytest.raises(profile.InvalidProfileName):
        profile.strip_profile_argv(argv)


def test_strip_profile_argv_twice_message():
    with pytest.raises(profile.InvalidProfileName) as exc:
        profile.strip_profile_argv(["agnes", "--profile", "a", "x", "--profile", "b"])
    assert "--profile given twice" in exc.value.user_message


def test_marker_round_trip_bytes(iso):
    ws = iso["work"]
    path = profile.write_marker(ws, "acme", "https://agnes.acme.example.com")
    assert path == ws / ".claude" / "agnes" / "profile.json"
    assert path.read_text(encoding="utf-8") == (
        '{\n  "version": 1,\n  "profile": "acme",\n  "server": "https://agnes.acme.example.com"\n}\n'
    )
    assert profile.read_marker(ws) == {"version": 1, "profile": "acme", "server": "https://agnes.acme.example.com"}


def test_read_marker_absent(iso):
    assert profile.read_marker(iso["work"]) is None


@pytest.mark.parametrize(
    "content",
    [
        "[]",
        "{not json",
        json.dumps({"version": 1, "profile": "Bad", "server": "https://x"}),
        json.dumps({"version": 1, "profile": "acme", "server": ""}),
        json.dumps({"version": 1, "profile": "acme"}),
    ],
)
def test_read_marker_invalid(iso, content):
    (iso["work"] / ".claude" / "agnes").mkdir(parents=True)
    (iso["work"] / profile.MARKER_RELPATH).write_text(content, encoding="utf-8")
    with pytest.raises(profile.WorkspaceProfileMismatch) as exc:
        profile.read_marker(iso["work"])
    assert exc.value.kind == "invalid-marker"
    assert "init" in exc.value.hint


def test_module_does_not_import_cli_config():
    import subprocess
    import sys

    code = "import sys, cli.profile; print('cli.config' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
