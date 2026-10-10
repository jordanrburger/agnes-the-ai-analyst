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
    profile.bind_workspace(root, name, server)
    return root


@pytest.mark.parametrize("name", ["a", "acme", "a-1", "default", "0x", "a" * 32])
def test_validate_name_accepts(name):
    assert profile.validate_name(name) == name


@pytest.mark.parametrize("name", ["Acme", "-a", "a_b", "a" * 33, "", "../x", "default/..", "a b", "acme\n"])
def test_validate_name_rejects(name):
    with pytest.raises(profile.InvalidProfileName):
        profile.validate_name(name)


def test_config_base_empty_env_falls_back_to_default(iso, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", "")
    assert profile.config_base() == iso["home"] / ".config" / "agnes"
    assert profile.profile_config_dir("default", create=True) == iso["home"] / ".config" / "agnes"
    assert list(iso["work"].iterdir()) == []


@pytest.mark.parametrize("value", [".", "rel/agnes"])
def test_config_base_keeps_explicit_relative_paths(iso, monkeypatch, value):
    monkeypatch.setenv("AGNES_CONFIG_DIR", value)
    assert profile.config_base() == Path(value)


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


@pytest.mark.parametrize("value", ["", "default"])
def test_env_empty_or_default(iso, monkeypatch, value):
    monkeypatch.setenv("AGNES_PROFILE", value)
    assert (profile.resolve().name, profile.resolve().reason) == ("default", "env")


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


def _run_cli(args, iso, extra_env=None):
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k not in ("AGNES_PROFILE", "AGNES_SESSION_ID", "AGNES_SERVER")}
    env.update({"HOME": str(iso["home"]), "AGNES_CONFIG_DIR": str(iso["cfg"]), "AGNES_NO_UPDATE_CHECK": "1"})
    env.update(extra_env or {})
    repo = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "cli.main", *args], cwd=iso["work"], env=env, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    "args",
    [
        ["--profile", "acme", "profile", "show", "--json"],
        ["profile", "show", "--json", "--profile", "acme"],
        ["profile", "--profile=acme", "show", "--json"],
    ],
)
def test_subprocess_profile_flag_any_position(iso, args):
    (iso["cfg"] / "profiles" / "acme").mkdir(parents=True)
    r = _run_cli(args, iso)
    assert r.returncode == 0, r.stderr
    data = json.loads(r.stdout)
    assert (data["profile"], data["reason"]) == ("acme", "flag")


def test_subprocess_invalid_flag_exits_2(iso):
    r = _run_cli(["--profile", "Bad", "profile", "show"], iso)
    assert r.returncode == 2
    assert r.stderr.startswith("error: ")


def test_subprocess_missing_profile_exits_2(iso):
    r = _run_cli(["--profile", "nope", "profile", "show"], iso)
    assert r.returncode == 2
    assert "profile 'nope' does not exist" in r.stderr
    assert "default" in r.stderr
    assert not (iso["cfg"] / "profiles" / "nope").exists()


def test_subprocess_invalid_env_exits_2(iso):
    r = _run_cli(["profile", "show"], iso, {"AGNES_PROFILE": "Bad"})
    assert r.returncode == 2
    assert "AGNES_PROFILE='Bad'" in r.stderr


@pytest.mark.parametrize(
    "argv",
    [
        ["agnes", "--profile", "acme", "update"],
        ["agnes", "--profile=acme", "update", "--quiet"],
    ],
)
def test_first_command_skips_profile(monkeypatch, argv):
    from cli.main import _first_command, _is_maintenance_command

    monkeypatch.setattr("sys.argv", argv)
    assert _first_command() == "update"
    assert _is_maintenance_command() is True


def test_missing_profile_allowed_for_creating_command(iso, monkeypatch):
    from cli.main import app
    from tests._cli import CliRunner

    monkeypatch.setattr("sys.argv", ["agnes", "config", "set-server", "https://agnes.example.com"])
    result = CliRunner().invoke(app, ["--profile", "nope", "config", "set-server", "https://agnes.example.com"])
    assert result.exit_code == 0, result.output
    assert (iso["cfg"] / "profiles" / "nope" / "config.yaml").is_file()


def test_spawn_background_update_passes_profile(iso):
    from unittest.mock import patch

    from cli.main import _spawn_background_update

    with patch("subprocess.Popen") as popen:
        _spawn_background_update("9.9.9")
    argv = popen.call_args.args[0]
    i = argv.index("cli.main")
    assert argv[i + 1 : i + 3] == ["--profile", "default"]
    assert argv[-2:] == ["update", "--quiet"]
