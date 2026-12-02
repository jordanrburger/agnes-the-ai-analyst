"""Tests for `agnes self-upgrade` — install path, smoke test, rollback
(with rc capture), recursion barrier, --force offline failure, AGNES_NO_UPDATE_CHECK
bypass for explicit upgrades, --quiet stderr behavior, version-mismatch
smoke detection."""

import json
import os
import shutil
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from cli.update_check import UpdateInfo
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def _isolate_config_dir(tmp_path, monkeypatch):
    """Point `_config_dir()` at a per-test tmp dir so self-upgrade's
    on-disk bookkeeping (last_known_good.json, update_check.json, and the
    upgrade_status.json failure counter added in #478) never touches the
    developer's real ~/.config/agnes and can't leak across tests."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "_agnes_cfg"))
    monkeypatch.setattr("cli.commands.self_upgrade._live_installed_version", lambda: None)
    yield


@pytest.fixture(autouse=True)
def _ensure_no_sentinel_leak(monkeypatch, request):
    """Pytest test order is not guaranteed; explicitly clear the recursion
    sentinel before every test so a leaked value from a prior test doesn't
    produce a false-positive 'cleared on exit' assertion.

    Also default ``_classify_install_method`` to the uv-tool path (and
    ``_python_is_uv_tool_install`` to True) so the bulk of existing tests
    (which exercise the uv install path) keep passing without each one having
    to mock routing. Tests that exercise the pip path override
    ``_classify_install_method`` to return ("venv", {}). Unit tests that
    exercise the routing helpers *themselves* opt out via
    ``@pytest.mark.no_routing_override``."""
    monkeypatch.delenv("AGNES_SELF_UPGRADE_IN_PROGRESS", raising=False)
    monkeypatch.setattr("cli.commands.self_upgrade._pip_available", lambda: True)
    from cli.commands.self_upgrade import _read_uv_receipt

    _read_uv_receipt.cache_clear()
    if "no_routing_override" not in request.keywords:
        monkeypatch.setattr(
            "cli.commands.self_upgrade._python_is_uv_tool_install",
            lambda: True,
        )
        monkeypatch.setattr(
            "cli.commands.self_upgrade._classify_install_method",
            lambda: ("uv-tool", {}),
        )
    yield


_OUTDATED_URL = "http://server.test/cli/wheel/agnes-0.40.0-py3-none-any.whl"
_PRIOR_URL = "http://server.test/cli/wheel/agnes-0.35.0-py3-none-any.whl"


def _outdated_info():
    return UpdateInfo(installed="0.30.0", latest="0.40.0", download_url=_OUTDATED_URL)


def _current_info():
    return UpdateInfo(installed="0.40.0", latest="0.40.0", download_url=None)


def _smoke_pass():
    return (True, "agnes 0.40.0")


def _smoke_fail():
    return (False, "exit 1: ImportError: cannot import name 'foo'")


def test_uv_available_but_python_outside_uv_tools_uses_pip(monkeypatch):
    """uv is on PATH but agnes runs from a project venv (sys.executable
    is NOT under uv's tool-install root). Self-upgrade MUST route through
    pip targeting sys.executable so the active binary is upgraded.

    Before this fix the routing condition was just `shutil.which("uv")`,
    which led to `uv tool install --force` rewriting `~/.local/bin/agnes`
    (a different binary entirely) while the user's `.venv/bin/agnes`
    stayed stale forever — and the stale-version banner spammed every
    subsequent command output because self-upgrade reported success but
    the running binary never changed."""
    monkeypatch.setattr(
        "cli.commands.self_upgrade._classify_install_method",
        lambda: ("venv", {}),
    )
    # uv IS on PATH (otherwise the bug doesn't manifest — pip path would
    # be taken anyway). The fix's job is to route on whether the running
    # python belongs to uv-tool, not on whether uv exists.
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch(
            "cli.commands.self_upgrade.shutil.which",
            side_effect=lambda name: "/usr/local/bin/uv" if name == "uv" else None,
        ),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_pass()),
        patch("cli.commands.self_upgrade._read_last_known_good", return_value=None),
        patch("cli.commands.self_upgrade._record_last_known_good"),
        patch("cli.commands.self_upgrade._invalidate_update_cache"),
    ):
        mock_run.return_value = MagicMock(returncode=0)
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 0
        cmds = [c.args[0] for c in mock_run.call_args_list]
        assert not any(len(cmd) >= 3 and cmd[:3] == ["uv", "tool", "install"] for cmd in cmds), (
            f"uv tool install was called despite python being outside uv-tool root: {cmds}"
        )
        pip_cmd = next(cmd for cmd in cmds if "pip" in cmd)
        assert pip_cmd[0] == sys.executable


def test_offline_without_force_does_not_touch_failure_counter():
    """Regression — Devin BUG_0001 on #601.

    Server-unreachable without `--force` (the implicit SessionStart hook
    path on a transient network blip) must NOT call `record_outcome(True)`
    — that would reset the consecutive-failure count an analyst has
    accumulated from real install failures, silently disarming the warning
    this feature exists to surface. Likewise it must NOT call
    `record_outcome(False)` — we have no opinion."""
    with (
        patch("cli.commands.self_upgrade.check", return_value=None),
        patch("cli.commands.self_upgrade._probe_redirect", return_value=None),
        patch("cli.commands.self_upgrade._invalidate_update_cache"),
        patch("cli.commands.self_upgrade.record_outcome") as mock_record,
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 0
        mock_record.assert_not_called()


def test_smoke_fail_triggers_rollback_when_prior_url_known():
    """Broken new wheel: smoke fails, rollback to last-known-good URL, exit 1."""
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_fail()),
        patch("cli.commands.self_upgrade._read_last_known_good", return_value=_PRIOR_URL),
        patch("cli.commands.self_upgrade._record_last_known_good") as mock_record,
    ):
        mock_run.return_value = MagicMock(returncode=0)
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 1
        urls_installed = [
            arg for c in mock_run.call_args_list for arg in c.args[0] if isinstance(arg, str) and arg.startswith("http")
        ]
        assert _OUTDATED_URL in urls_installed
        assert _PRIOR_URL in urls_installed
        mock_record.assert_not_called()
        assert "smoke test" in result.stderr


def test_smoke_fail_with_rollback_failure_surfaces_rc():
    """Forward install ok, smoke fail, rollback ALSO fails: stderr surfaces rc + recovery.

    Call order with staged-first fix: curl (staging) → uv install (local) → uv rollback.
    """
    install_results = [
        MagicMock(returncode=0),  # staging curl download
        MagicMock(returncode=0),  # uv tool install (forward, from staged local wheel)
        MagicMock(returncode=99),  # uv tool install (rollback via URL)
    ]
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run", side_effect=install_results),
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_fail()),
        patch("cli.commands.self_upgrade._read_last_known_good", return_value=_PRIOR_URL),
        patch("cli.commands.self_upgrade.get_server_url", return_value="http://server.test"),
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 1
        assert "rollback ALSO failed" in result.stderr
        assert "rc=99" in result.stderr
        assert "/cli/install.sh" in result.stderr


@pytest.mark.parametrize(
    "install_method,patch_target",
    [
        ("uv", "_uv_tool_bin_path"),
        ("pip", "_pip_bin_path"),
    ],
)
def test_smoke_test_detects_version_mismatch(install_method, patch_target):
    """Smoke test execs binary at install path (NOT shutil.which) and checks
    Version equality (NOT substring). Parametrized over uv + pip."""
    from pathlib import Path

    from cli.commands import self_upgrade as su

    fake_bin = f"/fake/{install_method}/bin/agnes"
    with patch.object(su, patch_target, return_value=Path(fake_bin)), patch.object(su.subprocess, "run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="agnes 0.30.0\n", stderr="")
        ok, detail = su._smoke_test_new_binary(install_method, expected_version="0.40.0")
        assert ok is False
        assert "version mismatch" in detail
        assert "0.40.0" in detail and "0.30.0" in detail
        assert mock_run.call_args.args[0][0] == fake_bin


def test_self_upgrade_bypasses_24h_cache_without_force(tmp_path, monkeypatch):
    """Plain `agnes self-upgrade` (no --force) MUST re-probe /cli/latest
    even when the local update_check.json cache claims we're current.

    Pre-fix the cache short-circuited and the command was a silent no-op
    after a server bump within the 24h window. Empirically observed:
    prod 0.47.1 → 0.47.2 didn't propagate to clients with a fresh cache.
    """
    import json
    import time

    from cli import update_check as uc
    from cli.commands import self_upgrade as su

    # Redirect the on-disk cache to tmp_path via _config_dir's env override.
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))

    # Arrange: stale cache claims installed=latest=0.47.1, written 1 minute
    # ago — well within the 24h positive-cache TTL.
    cache_path = tmp_path / "update_check.json"
    cache_path.write_text(
        json.dumps(
            {
                "installed": "0.47.1",
                "server_url": "http://server.test",
                "latest": "0.47.1",
                "download_url": "http://server.test/cli/wheel/agnes-0.47.1-py3-none-any.whl",
                "checked_at": time.time() - 60,
            }
        ),
        encoding="utf-8",
    )

    # Mock the network probe to return 0.47.2 — the bumped server.
    monkeypatch.setattr(
        uc,
        "_fetch_latest",
        lambda url: {
            "version": "0.47.2",
            "download_url_path": "/cli/wheel/agnes-0.47.2-py3-none-any.whl",
        },
    )
    # Pin the installed version to 0.47.1 (matches the stale cache).
    monkeypatch.setattr(uc, "_installed_version", lambda: "0.47.1")
    # Pin the server URL so the cache key matches.
    monkeypatch.setattr(su, "get_server_url", lambda: "http://server.test")

    # Act: explicit self-upgrade WITHOUT --force.
    info = su._resolve_info(force=False)

    # Assert: returns UpdateInfo carrying the FRESH 0.47.2, not cached 0.47.1.
    assert info is not None and not isinstance(info, su._Unreachable)
    assert info.latest == "0.47.2", (
        f"expected fresh probe to return 0.47.2; got {info.latest} (cache short-circuit regressed)"
    )
    assert info.installed == "0.47.1"
    assert info.download_url == ("http://server.test/cli/wheel/agnes-0.47.2-py3-none-any.whl")

    # Assert: cache was rewritten with the fresh latest. Proves the probe
    # actually ran rather than the stale cache satisfying the call via
    # some other path that happened to leave 0.47.1 untouched on disk.
    refreshed = json.loads(cache_path.read_text(encoding="utf-8"))
    assert refreshed["latest"] == "0.47.2"


def test_smoke_test_passes_with_pep440_local_version():
    """Use Version() comparison, not substring (so "0.40.0" doesn't match "0.40.10")."""
    from pathlib import Path

    from cli.commands import self_upgrade as su

    with (
        patch.object(su, "_uv_tool_bin_path", return_value=Path("/fake/agnes")),
        patch.object(su.subprocess, "run") as mock_run,
    ):
        mock_run.return_value = MagicMock(returncode=0, stdout="agnes 0.40.0\n", stderr="")
        ok, _ = su._smoke_test_new_binary("uv", expected_version="0.40.0")
        assert ok is True
        mock_run.return_value = MagicMock(returncode=0, stdout="agnes 0.40.10\n", stderr="")
        ok, detail = su._smoke_test_new_binary("uv", expected_version="0.40.0")
        assert ok is False
        assert "version mismatch" in detail


# ---------------------------------------------------------------------------
# Workspace hook auto-refresh (PR #242 — ZdenekSrotyr #2 silent-stop fix)
# ---------------------------------------------------------------------------


def test_hook_refresh_fires_when_cli_already_current(monkeypatch):
    """The info-is-None fast path must still refresh hooks. Covers the
    v0.48→v0.49 migration moment when the operator already self-upgraded
    the CLI (so the second self-upgrade call from a SessionStart hook
    finds nothing to install), but their workspace settings.json was
    written by the older CLI version and lacks the new capture-session
    hook entry."""
    monkeypatch.setenv("AGNES_LOCAL_DIR", "/fake/workspace")
    with (
        patch("cli.commands.self_upgrade.check", return_value=_current_info()),
        patch("cli.commands.self_upgrade.maybe_refresh_claude_hooks") as mock_refresh,
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 0
        mock_refresh.assert_called_once()


# ---------------------------------------------------------------------------
# _python_is_uv_tool_install — install-manager detection
# ---------------------------------------------------------------------------


@pytest.mark.no_routing_override
def test_python_is_uv_tool_install_no_uv_on_path(monkeypatch):
    """No uv on PATH → not a uv-tool install (routes to pip)."""
    from cli.commands import self_upgrade as su

    monkeypatch.setattr("cli.commands.self_upgrade.shutil.which", lambda _name: None)
    assert su._python_is_uv_tool_install() is False


@pytest.mark.no_routing_override
def test_python_is_uv_tool_install_symlinked_prefix(monkeypatch, tmp_path):
    """REGRESSION (#521): the venv's `bin/python` is a symlink to the base
    interpreter OUTSIDE the uv tree. Detection must anchor on `sys.prefix`
    (the real venv dir, under uv root) and return True. The old code did
    `Path(sys.executable).resolve()`, which followed the symlink out to the
    base interpreter → False → routed to pip → `No module named pip`.

    Both `sys.prefix` and `sys.executable` are set so that reverting to the
    `sys.executable`-based check re-breaks this test."""
    from cli.commands import self_upgrade as su

    fake_uv_root = tmp_path / "uv" / "tools"
    venv_dir = fake_uv_root / "agnes-the-ai-analyst"
    (venv_dir / "bin").mkdir(parents=True)
    outside_python = tmp_path / "homebrew" / "python3.12"
    outside_python.parent.mkdir(parents=True)
    outside_python.touch()
    venv_python = venv_dir / "bin" / "python"
    try:
        venv_python.symlink_to(outside_python)
    except (OSError, NotImplementedError):  # pragma: no cover — Windows w/o priv
        pytest.skip("symlink creation not permitted on this platform")
    monkeypatch.setattr(
        "cli.commands.self_upgrade.shutil.which", lambda name: "/usr/local/bin/uv" if name == "uv" else None
    )
    monkeypatch.setattr(
        "cli.commands.self_upgrade.subprocess.run",
        lambda *a, **kw: MagicMock(returncode=0, stdout=f"{fake_uv_root}\n"),
    )
    monkeypatch.setattr("cli.commands.self_upgrade.sys.prefix", str(venv_dir))
    monkeypatch.setattr("cli.commands.self_upgrade.sys.executable", str(venv_python))
    assert su._python_is_uv_tool_install() is True


@pytest.mark.no_routing_override
def test_python_is_uv_tool_install_sys_prefix_in_project_venv(monkeypatch, tmp_path):
    """`sys.prefix` is a project venv outside uv's tool root → not a uv-tool
    install (routes to pip). Bug scenario: uv is installed (other uv-managed
    tools) but agnes came in via `pip install -e .` into a project venv."""
    from cli.commands import self_upgrade as su

    fake_uv_root = tmp_path / "uv" / "tools"
    fake_uv_root.mkdir(parents=True)
    project_venv = tmp_path / "project" / ".venv"
    project_venv.mkdir(parents=True)
    monkeypatch.setattr(
        "cli.commands.self_upgrade.shutil.which", lambda name: "/usr/local/bin/uv" if name == "uv" else None
    )
    monkeypatch.setattr(
        "cli.commands.self_upgrade.subprocess.run",
        lambda *a, **kw: MagicMock(returncode=0, stdout=f"{fake_uv_root}\n"),
    )
    monkeypatch.setattr("cli.commands.self_upgrade.sys.prefix", str(project_venv))
    assert su._python_is_uv_tool_install() is False


@pytest.mark.no_routing_override
def test_path_is_within_containment_and_siblings(tmp_path):
    """`_path_is_within` is component-aware: a sibling with a shared prefix
    string (`/a/bc` vs `/a/b`) is NOT contained."""
    from cli.commands import self_upgrade as su

    parent = tmp_path / "a" / "b"
    assert su._path_is_within(parent / "c" / "d", parent) is True
    assert su._path_is_within(parent, parent) is True
    assert su._path_is_within(tmp_path / "a" / "bc", parent) is False


@pytest.mark.no_routing_override
def test_path_is_within_cross_drive_is_false(monkeypatch):
    """Different Windows drives make `os.path.commonpath` raise ValueError;
    `_path_is_within` swallows it and returns False (routes to pip)."""
    from cli.commands import self_upgrade as su

    def _raise(_paths):
        raise ValueError("Paths don't have the same drive")

    monkeypatch.setattr("cli.commands.self_upgrade.os.path.commonpath", _raise)
    assert su._path_is_within(Path("/x"), Path("/y")) is False


@pytest.mark.no_routing_override
def test_python_is_uv_tool_install_uv_tool_dir_nonzero_exit(monkeypatch):
    """`uv tool dir` exits non-zero (e.g. corrupt uv config) → treat as
    not-uv-tool so self-upgrade falls back to pip rather than crashing."""
    from cli.commands import self_upgrade as su

    monkeypatch.setattr(
        "cli.commands.self_upgrade.shutil.which", lambda name: "/usr/local/bin/uv" if name == "uv" else None
    )
    monkeypatch.setattr(
        "cli.commands.self_upgrade.subprocess.run",
        lambda *a, **kw: MagicMock(returncode=1, stdout=""),
    )
    assert su._python_is_uv_tool_install() is False


_WIN_PROFILE = "C:\\Users\\analyst\\AppData"
_WIN_UV_TOOL_ROOT = _WIN_PROFILE + "\\Roaming\\uv\\tools"
_WIN_PACKAGED_ROAMING = _WIN_PROFILE + "\\Local\\Packages\\Claude_1a2b3c4d5e6f7\\LocalCache\\Roaming"
_WIN_USER = "C:\\Users\\analyst"
_WIN_AGNES_TOOL_VENV = _WIN_USER + "\\.agnes\\uv\\tools\\agnes-the-ai-analyst"


def _as_windows_with_uv_tool_root(monkeypatch, prefix: str) -> None:
    monkeypatch.setattr("cli.commands.self_upgrade.sys.platform", "win32")
    monkeypatch.setenv("APPDATA", _WIN_PROFILE + "\\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", _WIN_PROFILE + "\\Local")
    monkeypatch.setattr(
        "cli.commands.self_upgrade.shutil.which", lambda name: "C:\\uv\\uv.exe" if name == "uv" else None
    )
    monkeypatch.setattr(
        "cli.commands.self_upgrade.subprocess.run",
        lambda *a, **kw: MagicMock(returncode=0, stdout=f"{_WIN_UV_TOOL_ROOT}\n"),
    )
    monkeypatch.setattr("cli.commands.self_upgrade.sys.prefix", prefix)
    monkeypatch.setattr("cli.commands.self_upgrade.sys.base_prefix", "C:\\Python312")
    monkeypatch.setattr("cli.commands.self_upgrade._is_editable_install", lambda: False)
    monkeypatch.setattr("cli.commands.self_upgrade._in_pipx_venv", lambda: False)


@pytest.mark.no_routing_override
def test_windows_packaged_app_redirected_uv_tool_venv_is_uv_tool(monkeypatch):
    from cli.commands import self_upgrade as su

    _as_windows_with_uv_tool_root(monkeypatch, _WIN_PACKAGED_ROAMING + "\\uv\\tools\\agnes-the-ai-analyst")
    assert su._classify_install_method() == ("uv-tool", {})


@pytest.mark.no_routing_override
def test_windows_literal_uv_tool_prefix_is_uv_tool_when_realpath_follows_the_redirect(monkeypatch):
    from cli.commands import self_upgrade as su

    literal = _WIN_UV_TOOL_ROOT + "\\agnes-the-ai-analyst"
    _as_windows_with_uv_tool_root(monkeypatch, literal)
    redirected = {literal: _WIN_PACKAGED_ROAMING + "\\uv\\tools\\agnes-the-ai-analyst"}
    monkeypatch.setattr("cli.commands.self_upgrade.os.path.realpath", lambda p: redirected.get(p, p))
    assert su._classify_install_method() == ("uv-tool", {})


@pytest.mark.no_routing_override
@pytest.mark.parametrize(
    ("prefix", "uv_tool_dir"),
    [
        (_WIN_AGNES_TOOL_VENV, _WIN_USER + "\\.agnes\\uv\\tools"),
        (_WIN_UV_TOOL_ROOT + "\\agnes-the-ai-analyst", None),
        (_WIN_PACKAGED_ROAMING + "\\uv\\tools\\agnes-the-ai-analyst", None),
    ],
)
def test_windows_uv_tool_install_keeps_the_dirs_it_was_installed_with(monkeypatch, prefix, uv_tool_dir):
    from cli.commands import self_upgrade as su

    _as_windows_with_uv_tool_root(monkeypatch, prefix)
    monkeypatch.setenv("USERPROFILE", _WIN_USER)
    assert su._classify_install_method() == ("uv-tool", {})
    env = su._uv_env()
    assert (env or {}).get("UV_TOOL_DIR") == uv_tool_dir
    if uv_tool_dir:
        assert env["UV_TOOL_BIN_DIR"] == _WIN_USER + "\\.local\\bin"
        assert env["UV_PYTHON_INSTALL_DIR"] == _WIN_USER + "\\.agnes\\uv\\python"


@pytest.mark.no_routing_override
@pytest.mark.parametrize(
    "prefix",
    ["C:\\work\\project\\.venv", _WIN_PACKAGED_ROAMING + "\\project\\.venv"],
)
def test_windows_venv_outside_uv_tool_root_stays_venv(monkeypatch, prefix):
    from cli.commands import self_upgrade as su

    _as_windows_with_uv_tool_root(monkeypatch, prefix)
    assert su._classify_install_method() == ("venv", {})


def _uv_tool_env_with_receipt(monkeypatch, tmp_path, platform_name: str) -> tuple[Path, Path]:
    tool_root = tmp_path / "share" / "uv" / "tools"
    prefix = tool_root / "agnes-the-ai-analyst"
    prefix.mkdir(parents=True)
    shim_dir = tmp_path / "shims"
    shim = (shim_dir / "agnes.exe").as_posix() if platform_name == "win32" else str(shim_dir / "agnes")
    (prefix / "uv-receipt.toml").write_text(
        f'[tool]\nentrypoints = [\n    {{ name = "agnes", install-path = "{shim}", from = "agnes-the-ai-analyst" }},\n]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("cli.commands.self_upgrade.sys.platform", platform_name)
    monkeypatch.setattr("cli.commands.self_upgrade.sys.prefix", str(prefix))
    monkeypatch.setattr("cli.commands.self_upgrade.sys.base_prefix", str(tmp_path / "python"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr("cli.commands.self_upgrade._is_editable_install", lambda: False)
    return tool_root, shim_dir


@pytest.mark.no_routing_override
@pytest.mark.parametrize("platform_name", ["win32", "darwin"])
def test_a_uv_tool_env_outside_the_printed_tool_dir_is_upgraded_in_place(monkeypatch, tmp_path, platform_name):
    from cli.commands import self_upgrade as su

    tool_root, shim_dir = _uv_tool_env_with_receipt(monkeypatch, tmp_path, platform_name)
    monkeypatch.setattr("cli.commands.self_upgrade.shutil.which", lambda name: "/usr/bin/uv" if name == "uv" else None)
    with patch(
        "cli.commands.self_upgrade.subprocess.run",
        return_value=MagicMock(returncode=0, stdout=f"{tmp_path / 'elsewhere'}\n"),
    ) as mock_run:
        assert su._classify_install_method() == ("uv-tool", {})
        shutil.rmtree(tool_root / "agnes-the-ai-analyst")
        su._install_local_wheel(tmp_path / "agnes.whl", method="uv", quiet=True, user=False)

    install = mock_run.call_args_list[-1]
    assert install.args[0][:3] == ["uv", "tool", "install"]
    assert install.kwargs["env"]["UV_TOOL_DIR"] == str(tool_root)
    assert Path(install.kwargs["env"]["UV_TOOL_BIN_DIR"]) == shim_dir


@pytest.mark.no_routing_override
@pytest.mark.parametrize("platform_name", ["win32", "darwin"])
def test_a_uv_tool_env_finds_uv_off_path(monkeypatch, tmp_path, platform_name):
    from cli.commands import self_upgrade as su

    tool_root, shim_dir = _uv_tool_env_with_receipt(monkeypatch, tmp_path, platform_name)
    monkeypatch.setattr("cli.commands.self_upgrade.shutil.which", lambda _name: None)
    agnes_bin = tmp_path / "home" / ".local" / "bin"
    monkeypatch.setattr(
        "cli.commands.self_upgrade._agnes_uv_dirs",
        lambda: {"UV_TOOL_DIR": str(tmp_path / "home" / ".agnes" / "uv" / "tools"), "UV_TOOL_BIN_DIR": str(agnes_bin)},
    )
    expected = agnes_bin / "uv.exe" if platform_name == "win32" else shim_dir / "uv"
    expected.parent.mkdir(parents=True)
    expected.touch()
    uv = su._uv_executable()

    assert su._classify_install_method() == ("uv-tool", {})
    assert su._install_refusal("uv-tool") is None
    assert Path(uv) == expected
    assert su._uv_tool_install("agnes.whl")[0] == uv
    monkeypatch.setattr(su, "_helper_interpreter", lambda: r"C:\base\python.exe")
    monkeypatch.setattr(su, "_wheel_cache_dir", lambda: tmp_path / "wheels")
    monkeypatch.setattr(su, "_download_wheel", lambda url, dest, *, quiet: Path(dest))
    monkeypatch.setattr(su.shutil, "copyfile", lambda src, dst: None)
    info = UpdateInfo(installed="1.0", latest="1.1", download_url="http://s/agnes_the_ai_analyst-1.1-py3-none-any.whl")
    with patch("cli.commands.self_upgrade.subprocess.Popen") as mock_popen:
        assert su._spawn_windows_deferred_update(info, {}, quiet=True) is True
    env = mock_popen.call_args.kwargs["env"]
    assert env["UV_TOOL_DIR"] == str(tool_root)
    assert env["PATH"].split(os.pathsep)[0] == str(Path(uv).parent)


@pytest.mark.parametrize(
    ("platform_name", "method", "pip", "uv", "reason"),
    [
        (
            "darwin",
            "venv",
            False,
            "uv",
            "nothing installed: the Python environment agnes runs in has no pip; recover with curl",
        ),
        (
            "win32",
            "venv",
            False,
            "uv",
            "nothing installed: the Python environment agnes runs in has no pip; reinstall the CLI",
        ),
        (
            "darwin",
            "uv-tool",
            True,
            None,
            "nothing installed: agnes is a uv tool install and uv was not found; recover with",
        ),
    ],
)
def test_an_install_without_its_installer_is_refused_before_anything_runs(
    monkeypatch, platform_name, method, pip, uv, reason
):
    from cli import upgrade_status as us
    from cli.commands import update as upd

    monkeypatch.setattr("cli.commands.self_upgrade.sys.platform", platform_name)
    monkeypatch.setattr("cli.commands.self_upgrade._classify_install_method", lambda: (method, {}))
    monkeypatch.setattr("cli.commands.self_upgrade._pip_available", lambda: pip)
    monkeypatch.setattr("cli.commands.self_upgrade._uv_executable", lambda: uv)
    report: list[dict] = []
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade.subprocess.Popen") as mock_popen,
    ):
        result = runner.invoke(app, ["self-upgrade"])
        upd._step_cli(quiet=True, report=report)

    assert result.exit_code == 1, result.output
    assert "nothing installed" in result.stderr
    mock_run.assert_not_called()
    mock_popen.assert_not_called()
    assert us.read_status()["last_failure_reason"].startswith(reason)
    assert report == [{"stage": "cli", "status": "error", "detail": us.read_status()["last_failure_reason"]}]


# ---------------------------------------------------------------------------
# _classify_install_method — routing + refuse (FIX 2)
# ---------------------------------------------------------------------------


@pytest.mark.no_routing_override
def test_classify_editable_wins(monkeypatch):
    """An editable checkout classifies as "editable" even inside a venv."""
    from cli.commands import self_upgrade as su

    monkeypatch.setattr("cli.commands.self_upgrade._is_editable_install", lambda: True)
    assert su._classify_install_method() == ("editable", {})


def _as_app_bundle(monkeypatch, tmp_path):
    prefix = tmp_path / "bundle"
    prefix.mkdir()
    (prefix / "agnes-app-bundle.json").write_text("{}")
    monkeypatch.setattr("cli.commands.self_upgrade.sys.prefix", str(prefix))


@pytest.mark.no_routing_override
def test_app_bundle_marker_wins_the_classification(monkeypatch, tmp_path):
    from cli.commands import self_upgrade as su

    monkeypatch.setattr("cli.commands.self_upgrade._is_editable_install", lambda: True)
    _as_app_bundle(monkeypatch, tmp_path)
    assert su._classify_install_method() == ("app-bundle", {})


@pytest.mark.parametrize("flags", [[], ["--force"], ["--quiet"]])
def test_app_bundle_is_never_upgraded_by_self_upgrade(monkeypatch, tmp_path, flags):
    _as_app_bundle(monkeypatch, tmp_path)
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._install_with_uv") as mock_uv,
        patch("cli.commands.self_upgrade._install_with_pip") as mock_pip,
    ):
        result = runner.invoke(app, ["self-upgrade", *flags])
    assert result.exit_code == 0, result.output
    mock_run.assert_not_called()
    mock_uv.assert_not_called()
    mock_pip.assert_not_called()
    if "--quiet" not in flags:
        assert "update the app" in result.output


def test_app_bundle_check_only_still_reports_an_outdated_cli(monkeypatch, tmp_path):
    _as_app_bundle(monkeypatch, tmp_path)
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
    ):
        result = runner.invoke(app, ["self-upgrade", "--check-only"])
    assert result.exit_code == 1, result.output
    mock_run.assert_not_called()


def test_app_bundle_install_boundary_reports_a_typed_skip(monkeypatch, tmp_path):
    from cli.commands import self_upgrade as su
    from cli.commands.update import _step_cli

    _as_app_bundle(monkeypatch, tmp_path)
    assert su._do_install_with_smoke_and_rollback(_outdated_info(), quiet=True, force=True) == su._INSTALL_APP_BUNDLE

    report = []
    with patch("cli.commands.self_upgrade.check", return_value=_outdated_info()):
        _step_cli(quiet=True, report=report)
    assert len(report) == 1
    assert report[0]["stage"] == "cli"
    assert report[0]["status"] == "skipped"
    assert report[0]["reason"] == "app_bundle"


def test_self_upgrade_refuses_editable(monkeypatch):
    """An editable install is refused: exit 1, no install subprocess runs."""
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade._classify_install_method", return_value=("editable", {})),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 1
        mock_run.assert_not_called()  # nothing installed


def test_self_upgrade_refuses_system(monkeypatch):
    """A system/base Python is refused: exit 1, no install subprocess runs."""
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade._classify_install_method", return_value=("system", {})),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 1
        mock_run.assert_not_called()


def test_install_with_pip_drops_no_deps(monkeypatch):
    """The pip install must NOT pass --no-deps (so a dep bump resolves)."""
    from cli.commands import self_upgrade as su

    calls = []
    monkeypatch.setattr(
        "cli.commands.self_upgrade.subprocess.run",
        lambda cmd, **kw: calls.append(cmd) or MagicMock(returncode=0),
    )
    assert su._install_with_pip("http://s/agnes.whl", quiet=True) == 0
    pip_cmd = next(c for c in calls if "pip" in c)
    assert "--no-deps" not in pip_cmd
    assert "--force-reinstall" in pip_cmd
    assert "--user" not in pip_cmd


# ---------------------------------------------------------------------------
# Local wheel cache / rollback-from-cache / preflight (FIX 3)
# ---------------------------------------------------------------------------


def test_record_and_cached_wheel_roundtrip(tmp_path):
    from cli.commands import self_upgrade as su

    src = tmp_path / "src.whl"
    src.write_bytes(b"wheelbytes")
    meta = su._record_wheel_cache("1.0.0", src)
    assert meta["version"] == "1.0.0"
    # PEP 427-valid name — `uv tool install <path>` rejects a bare `<version>.whl`
    # ("Must have a version"), which would silently break rollback.
    assert meta["wheel_filename"] == "agnes_the_ai_analyst-1.0.0-py3-none-any.whl"
    assert meta["wheel_filename"] != "1.0.0.whl"
    assert meta["sha256"]
    cached = su._cached_wheel_for(meta)
    assert cached is not None and cached.exists()


def test_cached_wheel_for_sha_mismatch_and_missing(tmp_path):
    from cli.commands import self_upgrade as su

    src = tmp_path / "src.whl"
    src.write_bytes(b"good")
    meta = su._record_wheel_cache("2.0.0", src)
    # tamper with the cached copy → sha no longer matches → None
    (su._wheel_cache_dir() / meta["wheel_filename"]).write_bytes(b"tampered")
    assert su._cached_wheel_for(meta) is None
    # missing file / empty meta → None
    assert su._cached_wheel_for({"wheel_filename": "nope.whl", "sha256": "x"}) is None
    assert su._cached_wheel_for({}) is None


def test_successful_install_caches_wheel_and_records_sha(tmp_path):
    """On smoke pass, the wheel is cached and last_known_good.json gets sha256."""
    from cli.commands import self_upgrade as su

    def fake_download(url, dest_dir, *, quiet):
        p = Path(dest_dir) / "agnes.whl"
        p.write_bytes(b"realwheel")
        return p

    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run", return_value=MagicMock(returncode=0)),
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_pass()),
        patch("cli.commands.self_upgrade._read_last_known_good_meta", return_value={}),
        patch("cli.commands.self_upgrade._download_wheel", side_effect=fake_download),
        patch("cli.commands.self_upgrade._invalidate_update_cache"),
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 0
    meta = su._read_last_known_good_meta()
    assert meta.get("wheel_filename") and meta.get("sha256")
    assert su._cached_wheel_for(meta) is not None


def test_rollback_uses_cached_wheel_not_url(tmp_path):
    """Smoke fail with a valid cached prior wheel → rollback installs the LOCAL
    cached wheel, never the (possibly-404) prior URL."""
    from cli.commands import self_upgrade as su

    src = tmp_path / "prior.whl"
    src.write_bytes(b"priorwheel")
    prior_meta = {"download_url": _PRIOR_URL, **su._record_wheel_cache("0.35.0", src)}
    cached = su._cached_wheel_for(prior_meta)
    assert cached is not None

    installed = []
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch(
            "cli.commands.self_upgrade.subprocess.run",
            side_effect=lambda cmd, **kw: installed.append(cmd) or MagicMock(returncode=0),
        ),
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_fail()),
        patch("cli.commands.self_upgrade._read_last_known_good_meta", return_value=prior_meta),
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 1
        flat = [a for cmd in installed for a in cmd]
        assert str(cached) in flat  # rolled back from the local cache
        assert _PRIOR_URL not in flat  # never touched the prior URL


def test_rollback_skipped_when_no_cache_and_no_url(tmp_path):
    """Smoke fail, prior meta names a wheel whose cache is corrupt AND no URL →
    rollback skipped, bootstrap recovery printed."""
    from cli.commands import self_upgrade as su

    src = tmp_path / "prior.whl"
    src.write_bytes(b"priorwheel")
    meta = su._record_wheel_cache("0.35.0", src)  # no download_url key
    (su._wheel_cache_dir() / meta["wheel_filename"]).write_bytes(b"tampered")
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run", return_value=MagicMock(returncode=0)),
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_fail()),
        patch("cli.commands.self_upgrade._read_last_known_good_meta", return_value=meta),
        patch("cli.commands.self_upgrade.get_server_url", return_value="http://server.test"),
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 1
        assert "no usable cached wheel" in result.stderr
        assert "/cli/install.sh" in result.stderr


def test_preflight_defers_unattended_when_artifact_missing(tmp_path):
    """--quiet + prior meta names a wheel that's missing → defer (exit 0), no
    install attempted, failure counter untouched."""
    from cli import upgrade_status as us

    us.record_outcome(False)
    us.record_outcome(False)  # counter = 2
    prior_meta = {
        "download_url": _PRIOR_URL,
        "version": "0.35.0",
        "wheel_filename": "0.35.0.whl",
        "sha256": "deadbeef",
    }  # file absent
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_pass()),
        patch("cli.commands.self_upgrade._read_last_known_good_meta", return_value=prior_meta),
    ):
        result = runner.invoke(app, ["self-upgrade", "--quiet"])
        assert result.exit_code == 0
        assert mock_run.call_count == 0  # nothing installed
    assert us.consecutive_failures() == 2  # counter untouched by a defer


def test_preflight_proceeds_first_ever_unattended(tmp_path):
    """--quiet + NO prior meta (first-ever) → proceed; blocking would freeze
    fresh installs."""
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_pass()),
        patch("cli.commands.self_upgrade._read_last_known_good_meta", return_value={}),
        patch("cli.commands.self_upgrade._download_wheel", return_value=None),
        patch("cli.commands.self_upgrade._invalidate_update_cache"),
    ):
        mock_run.return_value = MagicMock(returncode=0)
        result = runner.invoke(app, ["self-upgrade", "--quiet"])
        assert result.exit_code == 0
        cmds = [c.args[0] for c in mock_run.call_args_list]
        assert any(len(cmd) >= 3 and cmd[:3] == ["uv", "tool", "install"] for cmd in cmds)


# ---------------------------------------------------------------------------
# upgrade_status recording — silent self-upgrade failure surfacing (#478)
# ---------------------------------------------------------------------------


def test_install_failure_increments_failure_counter(monkeypatch, tmp_path):
    """A failed (quiet) self-upgrade increments the persisted failure
    counter so repeated silent failures become visible later."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import upgrade_status as us

    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._read_last_known_good", return_value=None),
    ):
        mock_run.return_value = MagicMock(returncode=42, stdout="", stderr="")
        result = runner.invoke(app, ["self-upgrade", "--quiet"])
        assert result.exit_code == 1
    assert us.consecutive_failures() == 1
    assert us.read_status()["last_outcome"] == "failure"


def test_successful_install_resets_failure_counter(monkeypatch, tmp_path):
    """A successful self-upgrade resets the counter to 0 even after prior
    failures."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import upgrade_status as us

    us.record_outcome(success=False)
    us.record_outcome(success=False)
    assert us.consecutive_failures() == 2
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_pass()),
        patch("cli.commands.self_upgrade._read_last_known_good", return_value=None),
        patch("cli.commands.self_upgrade._record_last_known_good"),
        patch("cli.commands.self_upgrade._invalidate_update_cache"),
        patch("cli.commands.self_upgrade.maybe_refresh_claude_hooks"),
    ):
        mock_run.return_value = MagicMock(returncode=0)
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 0
    assert us.consecutive_failures() == 0
    assert us.read_status()["last_outcome"] == "success"


def test_current_cli_resets_failure_counter(monkeypatch, tmp_path):
    """`agnes self-upgrade` when already current (info is None) records a
    success — the CLI is in a known-good state, so prior failures clear."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import upgrade_status as us

    us.record_outcome(success=False)
    us.record_outcome(success=False)
    us.record_outcome(success=False)
    assert us.should_warn() is True
    with (
        patch("cli.commands.self_upgrade.check", return_value=_current_info()),
        patch("cli.commands.self_upgrade.maybe_refresh_claude_hooks"),
    ):
        result = runner.invoke(app, ["self-upgrade"])
        assert result.exit_code == 0
    assert us.consecutive_failures() == 0
    assert us.should_warn() is False


def test_smoke_fail_rollback_records_failure(monkeypatch, tmp_path):
    """A smoke-test rollback (forward install ok, new binary broken) counts
    as a failure for the counter."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import upgrade_status as us

    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="/usr/local/bin/uv"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._smoke_test_new_binary", return_value=_smoke_fail()),
        patch("cli.commands.self_upgrade._read_last_known_good", return_value=_PRIOR_URL),
        patch("cli.commands.self_upgrade._record_last_known_good"),
    ):
        mock_run.return_value = MagicMock(returncode=0)
        result = runner.invoke(app, ["self-upgrade", "--quiet"])
        assert result.exit_code == 1
    assert us.consecutive_failures() == 1


def test_check_only_does_not_touch_failure_counter(monkeypatch, tmp_path):
    """`--check-only` is read-only intent — it must not record an outcome."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import upgrade_status as us

    with patch("cli.commands.self_upgrade.check", return_value=_outdated_info()):
        result = runner.invoke(app, ["self-upgrade", "--check-only"])
        assert result.exit_code == 1
    assert us.read_status() == {}  # nothing recorded


# ---------------------------------------------------------------------------
# workspace_root back-fill (clients installed before the config anchor)
# ---------------------------------------------------------------------------


def test_backfill_sets_workspace_root_when_init_complete_present(tmp_path, monkeypatch):
    """A workspace with `.claude/init-complete` but no `workspace_root` in
    config gets the anchor recorded on the next self-upgrade SessionStart."""
    from cli.commands.self_upgrade import _maybe_backfill_workspace_root
    from cli.config import get_workspace_root

    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "init-complete").write_text("completed_at: x\n", encoding="utf-8")
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(ws))

    assert get_workspace_root() is None
    _maybe_backfill_workspace_root()
    assert get_workspace_root() == str(ws.resolve())


def test_backfill_noop_without_init_complete(tmp_path, monkeypatch):
    """Never record a workspace_root for a dir that isn't an initialized
    workspace root — the `.claude/init-complete` sentinel is the guard that
    keeps a nested subfolder from being recorded."""
    from cli.commands.self_upgrade import _maybe_backfill_workspace_root
    from cli.config import get_workspace_root

    ws = tmp_path / "not-a-workspace"
    ws.mkdir()
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(ws))

    _maybe_backfill_workspace_root()
    assert get_workspace_root() is None


def test_backfill_does_not_overwrite_existing_workspace_root(tmp_path, monkeypatch):
    """Once set, the anchor is left alone — back-fill only fills a gap."""
    from cli.commands.self_upgrade import _maybe_backfill_workspace_root
    from cli.config import get_workspace_root, set_workspace_root

    set_workspace_root("/already/set")
    ws = tmp_path / "ws"
    (ws / ".claude").mkdir(parents=True)
    (ws / ".claude" / "init-complete").write_text("x\n", encoding="utf-8")
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(ws))

    _maybe_backfill_workspace_root()
    assert get_workspace_root() == "/already/set"


# ---------------------------------------------------------------------------
# Failure-reason persistence + surfacing (FIX 4)
# ---------------------------------------------------------------------------


def test_record_outcome_redacts_secret_in_reason(tmp_path, monkeypatch):
    """A token embedded in the reason is scrubbed before it hits
    upgrade_status.json (which is not 0600)."""
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    from cli import upgrade_status as us

    secret_url = "smoke: exit 1: 404 for https://s/cli/wheel/x.whl?token=SEKRET12345&sig=abcdef"
    us.record_outcome(False, reason=secret_url)
    stored = us.read_status()["last_failure_reason"]
    assert "SEKRET12345" not in stored
    assert "[REDACTED]" in stored
    assert len(stored) <= us.MAX_REASON_LEN

    us.record_outcome(
        False, reason="rollback failed; recover with curl -fsSL https://ana:hunter2@s.example/cli/install.sh"
    )
    assert "https://[REDACTED]@s.example/cli/install.sh" in us.read_status()["last_failure_reason"]


# ---------------------------------------------------------------------------
# Windows deferred self-update (detached helper) — branch selection + spawn
# ---------------------------------------------------------------------------


def test_windows_uv_tool_routes_to_deferred_helper(monkeypatch):
    """On Windows + uv-tool, self-upgrade STAGES a detached helper (exit 0) and
    does NOT attempt the in-place install that would self-lock and corrupt."""
    monkeypatch.setattr("cli.commands.self_upgrade.sys.platform", "win32")
    spawned = {"n": 0}

    def fake_spawn(info, prior_meta, *, quiet):
        spawned["n"] += 1
        return True

    monkeypatch.setattr("cli.commands.self_upgrade._spawn_windows_deferred_update", fake_spawn)
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="uv.exe"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._read_last_known_good_meta", return_value={}),
    ):
        result = runner.invoke(app, ["self-upgrade", "--force"])
        assert result.exit_code == 0
        assert spawned["n"] == 1
        cmds = [c.args[0] for c in mock_run.call_args_list if c.args]
        assert not any(len(c) >= 3 and c[:3] == ["uv", "tool", "install"] for c in cmds), cmds


def test_windows_deferred_staging_failure_is_failsafe(monkeypatch):
    """If the helper can't be staged, self-upgrade FAILS SAFE (exit 1) — it must
    NOT fall through to the corrupting in-place swap."""
    monkeypatch.setattr("cli.commands.self_upgrade.sys.platform", "win32")
    monkeypatch.setattr(
        "cli.commands.self_upgrade._spawn_windows_deferred_update", lambda info, prior_meta, *, quiet: False
    )
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade.shutil.which", return_value="uv.exe"),
        patch("cli.commands.self_upgrade.subprocess.run") as mock_run,
        patch("cli.commands.self_upgrade._read_last_known_good_meta", return_value={}),
    ):
        result = runner.invoke(app, ["self-upgrade", "--force"])
        assert result.exit_code == 1
        cmds = [c.args[0] for c in mock_run.call_args_list if c.args]
        assert not any(len(c) >= 3 and c[:3] == ["uv", "tool", "install"] for c in cmds), cmds


@pytest.mark.no_routing_override
@pytest.mark.parametrize(
    ("prefix", "uv_tool_dir"),
    [(None, None), (_WIN_AGNES_TOOL_VENV, _WIN_USER + "\\.agnes\\uv\\tools")],
)
def test_spawn_windows_deferred_update_builds_detached_popen(monkeypatch, tmp_path, prefix, uv_tool_dir):
    from cli.commands import self_upgrade as su

    monkeypatch.setattr("cli.commands.self_upgrade.sys.platform", "win32")
    monkeypatch.setenv("USERPROFILE", _WIN_USER)
    if prefix:
        monkeypatch.setattr("cli.commands.self_upgrade.sys.prefix", prefix)
    monkeypatch.setattr("cli.commands.self_upgrade.shutil.which", lambda n: "uv.exe")
    monkeypatch.setattr(su, "_helper_interpreter", lambda: r"C:\base\python.exe")
    monkeypatch.setattr(su, "_wheel_cache_dir", lambda: tmp_path / "wheels")
    monkeypatch.setattr(su, "_config_dir", lambda: tmp_path / "cfg")
    monkeypatch.setattr(su, "_cached_wheel_for", lambda meta: None)
    monkeypatch.setattr("cli.commands._win_deferred_update.own_start_time", lambda: 133000000000000000)

    def fake_dl(url, dest, *, quiet):
        p = Path(dest) / "agnes.whl"
        p.write_bytes(b"wheel")
        return p

    monkeypatch.setattr(su, "_download_wheel", fake_dl)
    captured = {}

    def fake_popen(argv, **kw):
        captured["argv"] = argv
        captured["kw"] = kw
        return object()

    monkeypatch.setattr("cli.commands.self_upgrade.subprocess.Popen", fake_popen)
    info = UpdateInfo(
        installed="0.72.1", latest="0.72.2", download_url="http://s/agnes_the_ai_analyst-0.72.2-py3-none-any.whl"
    )

    ok = su._spawn_windows_deferred_update(info, {}, quiet=True)
    assert ok is True
    argv = captured["argv"]
    assert argv[0] == r"C:\base\python.exe"
    assert argv[2] == f"{os.getpid()}:133000000000000000"
    assert argv[4] == "0.72.2"  # expected version
    assert argv[6] == ""
    from cli.profile import install_state_dir

    assert argv[7] == str(install_state_dir())
    assert captured["kw"]["creationflags"] & 0x00000008  # DETACHED_PROCESS
    assert (captured["kw"]["env"] or {}).get("UV_TOOL_DIR") == uv_tool_dir
    # Staged under the real PEP 427 wheel filename (NOT a bare "<version>.whl",
    # which `uv tool install` rejects with "Must have a version" — that was the bug).
    assert (tmp_path / "wheels" / "agnes_the_ai_analyst-0.72.2-py3-none-any.whl").exists()

    from cli import upgrade_status as us

    # The pending "what's new" hint is recorded at hand-off, in THIS process
    # — the detached helper never imports `cli` and so cannot call
    # `record_outcome`/`stage_pending_hint` itself.
    assert us.pending_changelog_hint() == ("0.72.1", "0.72.2")


@pytest.mark.no_routing_override
def test_spawn_windows_deferred_update_no_interpreter_fails_safe(monkeypatch, tmp_path):
    from cli.commands import self_upgrade as su

    monkeypatch.setattr("cli.commands.self_upgrade.shutil.which", lambda n: "uv.exe")
    monkeypatch.setattr(su, "_helper_interpreter", lambda: None)  # no safe interpreter
    called = {"popen": 0}
    monkeypatch.setattr("cli.commands.self_upgrade.subprocess.Popen", lambda *a, **k: called.__setitem__("popen", 1))
    info = UpdateInfo(installed="0.72.1", latest="0.72.2", download_url="http://s/x.whl")
    assert su._spawn_windows_deferred_update(info, {}, quiet=True) is False
    assert called["popen"] == 0  # never spawned


def test_staged_wheel_name_keeps_real_pep427_filename():
    # uv tool install parses the wheel filename; the server's download_url ends
    # in the valid `name-version-tags.whl`, so we stage under THAT name — a bare
    # `<version>.whl` is rejected ("Must have a version") and broke every
    # Windows deferred update.
    from cli.commands.self_upgrade import _staged_wheel_name

    url = "https://s.example/cli/wheel/agnes_the_ai_analyst-0.72.4-py3-none-any.whl"
    assert _staged_wheel_name(url, "0.72.4") == "agnes_the_ai_analyst-0.72.4-py3-none-any.whl"


def test_install_lock_held_elsewhere_fails_cleanly(tmp_path, monkeypatch):
    from filelock import FileLock

    from cli import upgrade_status as us
    from cli.commands import self_upgrade as su
    from cli.profile import install_state_dir

    monkeypatch.setattr(su, "_INSTALL_LOCK_TIMEOUT_S", 0.1)
    installer = MagicMock(return_value=su._INSTALL_OK)
    monkeypatch.setattr(su, "_install_with_smoke_and_rollback_locked", installer)
    holder = FileLock(str(install_state_dir() / "install.lock"))
    holder.acquire()
    try:
        assert su._do_install_with_smoke_and_rollback(_outdated_info(), quiet=True) == su._INSTALL_FAIL
    finally:
        holder.release()
    installer.assert_not_called()
    assert "install.lock" in json.dumps(us.read_status())


def test_already_upgraded_by_another_run(tmp_path, monkeypatch):
    from cli.commands import self_upgrade as su

    installer = MagicMock(return_value=su._INSTALL_OK)
    monkeypatch.setattr(su, "_install_with_smoke_and_rollback_locked", installer)
    monkeypatch.setattr(su, "_live_installed_version", lambda: "0.40.0")
    assert su._do_install_with_smoke_and_rollback(_outdated_info(), quiet=True) == su._INSTALL_OK
    installer.assert_not_called()


def test_older_live_version_still_installs_under_the_lock(tmp_path, monkeypatch):
    from cli.commands import self_upgrade as su
    from cli.profile import install_state_dir

    seen = []

    def installer(info, *, quiet):
        from filelock import FileLock, Timeout

        try:
            FileLock(str(install_state_dir() / "install.lock"), timeout=0).acquire()
            seen.append("free")
        except Timeout:
            seen.append("held")
        return su._INSTALL_OK

    monkeypatch.setattr(su, "_install_with_smoke_and_rollback_locked", installer)
    monkeypatch.setattr(su, "_live_installed_version", lambda: "0.30.0")
    assert su._do_install_with_smoke_and_rollback(_outdated_info(), quiet=True) == su._INSTALL_OK
    assert seen == ["held"]


def test_every_uv_install_keeps_the_running_python():
    from cli.commands import self_upgrade as su

    running = su._running_base_python()
    with patch("cli.commands.self_upgrade.subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        su._install_with_uv("https://x.example/cli/wheel/a.whl", quiet=True)
        su._install_local_wheel(Path("/tmp/a-1.0-py3-none-any.whl"), method="uv", quiet=True, user=False)
    cmds = [c.args[0] for c in mock_run.call_args_list]
    assert len(cmds) == 2
    for cmd in cmds:
        assert cmd[:4] == ["uv", "tool", "install", "--force"]
        assert cmd[cmd.index("--python") + 1] == running


def test_the_pin_is_the_base_interpreter_outside_the_tool_venv(tmp_path, monkeypatch):
    from cli.commands import self_upgrade as su

    base = tmp_path / "base" / "bin" / "python3.13"
    base.parent.mkdir(parents=True)
    base.write_text("")
    monkeypatch.setattr(sys, "_base_executable", str(base), raising=False)
    monkeypatch.setattr(sys, "prefix", str(tmp_path / "tools" / "agnes-the-ai-analyst"))
    assert su._running_base_python() == str(base)


def test_the_pin_falls_back_to_the_running_version(tmp_path, monkeypatch):
    from cli.commands import self_upgrade as su

    monkeypatch.setattr(sys, "_base_executable", str(tmp_path / "missing"), raising=False)
    assert su._running_base_python() == f"{sys.version_info.major}.{sys.version_info.minor}"


@pytest.mark.no_routing_override
@pytest.mark.parametrize("base_visible", [True, False])
@pytest.mark.parametrize("uv_on_path", [True, False])
def test_packaged_install_hands_its_move_to_the_deferred_helper(monkeypatch, tmp_path, base_visible, uv_on_path):
    from cli.commands import self_upgrade as su

    dirs = {
        "UV_TOOL_DIR": str(tmp_path / "agnes-uv" / "tools"),
        "UV_TOOL_BIN_DIR": str(tmp_path / "bin"),
        "UV_PYTHON_INSTALL_DIR": str(tmp_path / "agnes-uv" / "python"),
    }
    base_python = str(tmp_path / "python.exe")
    Path(base_python).write_text("")
    if not base_visible:
        base_python = _WIN_PACKAGED_ROAMING + "\\uv\\python\\cpython-3.12\\python.exe"
    monkeypatch.setattr(su.sys, "platform", "win32")
    monkeypatch.setattr(su.sys, "prefix", _WIN_PACKAGED_ROAMING + "\\uv\\tools\\agnes-the-ai-analyst")
    monkeypatch.setattr(su.sys, "base_prefix", "C:\\Python312")
    monkeypatch.setenv("LOCALAPPDATA", _WIN_PROFILE + "\\Local")
    monkeypatch.setattr(su, "_agnes_uv_dirs", lambda: dict(dirs))
    monkeypatch.setattr(su, "_running_base_python", lambda: base_python)
    uv_found = "C:\\uv\\uv.exe" if uv_on_path else None
    monkeypatch.setattr(su.shutil, "which", lambda name: uv_found if name == "uv" else None)
    if not uv_on_path:
        (tmp_path / "bin").mkdir()
        (tmp_path / "bin" / "uv.exe").touch()
    info = UpdateInfo(
        installed="9.0.1", latest="9.0.1", download_url="http://s/agnes_the_ai_analyst-9.0.1-py3-none-any.whl"
    )
    monkeypatch.setattr(su, "_resolve_info", lambda force: info)
    spawned = []
    monkeypatch.setattr(su, "_spawn_windows_deferred_update", lambda *a, **kw: spawned.append((a, kw)) or True)

    row = su.relocate_out_of_package(quiet=True)

    assert row["status"] == "staged", row
    ((args, kwargs),) = spawned
    assert args[0] is info
    assert {k: kwargs["env"][k] for k in dirs} == dirs
    assert (kwargs["env"]["PATH"].split(os.pathsep)[0] == dirs["UV_TOOL_BIN_DIR"]) is not uv_on_path
    if base_visible:
        assert kwargs["relocate_python"] == base_python
        assert "UV_PYTHON_PREFERENCE" not in kwargs["env"] or kwargs["env"]["UV_PYTHON_PREFERENCE"] != "only-managed"
    else:
        assert kwargs["relocate_python"] == f"{sys.version_info[0]}.{sys.version_info[1]}"
        assert kwargs["env"]["UV_PYTHON_PREFERENCE"] == "only-managed"

    monkeypatch.setattr(
        su, "_resolve_info", lambda force: UpdateInfo(installed="9.0.1", latest="9.0.0", download_url=info.download_url)
    )
    assert su.relocate_out_of_package(quiet=True)["status"] == "deferred"
    assert len(spawned) == 1

    from cli import upgrade_status as us

    monkeypatch.setattr(su, "_resolve_info", lambda force: info)
    monkeypatch.setattr(su, "_spawn_windows_deferred_update", lambda *a, **kw: False)
    row = su.relocate_out_of_package(quiet=True)
    assert row["status"] == "failed"
    assert us.consecutive_failures() == 1
    assert us.read_status()["last_failure_reason"] == row["detail"]

    from cli.commands import update as upd

    moved = su._Redirected("http://old.example answered HTTP 308", "server moved to https://new.example")
    monkeypatch.setattr(su, "_resolve_info", lambda force: moved)
    report: list[dict] = []
    upd._step_cli(quiet=True, report=report)
    assert report == [
        {
            "stage": "cli",
            "status": "error",
            "detail": "server moved to https://new.example; run `agnes self-upgrade` for the remedy",
        }
    ]
    assert us.consecutive_failures() == 2
    assert us.read_status()["last_failure_reason"] == "server moved to https://new.example"


@pytest.mark.parametrize(("relocation", "step_status"), [("failed", "error"), ("deferred", "deferred")])
def test_a_move_out_of_the_package_that_did_not_stage_ends_the_cli_install(monkeypatch, relocation, step_status):
    from cli import upgrade_status as us
    from cli.commands import self_upgrade as su
    from cli.commands import update as upd

    detail = "agnes lives in the private folder of Claude_1a2b3c4d5e6f7"
    monkeypatch.setattr(su, "relocate_out_of_package", lambda *, quiet: su._relocation_row(relocation, detail))
    installs = []
    monkeypatch.setattr(su, "_do_install_with_smoke_and_rollback", lambda info, **kw: installs.append(info) or 0)
    current = UpdateInfo(
        installed="9.0.1", latest="9.0.1", download_url="http://s/agnes_the_ai_analyst-9.0.1-py3-none-any.whl"
    )
    us.record_outcome(success=False, reason=detail)
    report: list[dict] = []
    with (
        patch("cli.commands.self_upgrade.check", return_value=current),
        patch("cli.commands.self_upgrade.maybe_refresh_claude_hooks"),
    ):
        result = runner.invoke(app, ["self-upgrade", "--force"])
        upd._step_cli(quiet=True, report=report)

    assert result.exit_code == 1, result.output
    assert detail in result.stderr
    assert report == [{"stage": "cli", "status": step_status, "detail": detail}]
    assert installs == []
    assert us.consecutive_failures() == 1


@pytest.mark.parametrize(
    ("os_name", "machine", "wheel_only"),
    [("darwin", "x86_64", True), ("darwin", "arm64", False), ("linux", "x86_64", False)],
)
def test_only_an_intel_mac_install_refuses_to_build_cryptography(monkeypatch, os_name, machine, wheel_only):
    from cli.commands import self_upgrade as su

    monkeypatch.setattr(su.sys, "platform", os_name)
    monkeypatch.setattr(su.platform, "machine", lambda: machine)
    wheel = Path("/tmp/agnes_the_ai_analyst-1.0-py3-none-any.whl")
    with patch("cli.commands.self_upgrade.subprocess.run", return_value=MagicMock(returncode=0)) as mock_run:
        su._install_with_uv("https://x.example/cli/wheel/a.whl", quiet=True)
        su._install_local_wheel(wheel, method="uv", quiet=True, user=False)
        su._install_local_wheel(wheel, method="pip", quiet=True, user=True)
    uv_cmds = [c.args[0] for c in mock_run.call_args_list if c.args[0][0] == "uv"]
    (pip_cmd,) = [c.args[0] for c in mock_run.call_args_list if c.args[0][0] == sys.executable]
    assert len(uv_cmds) == 2
    for cmd in uv_cmds:
        assert (cmd[-3:-1] == ["--no-build-package", "cryptography"]) is wheel_only
    assert (["--only-binary", "cryptography"] == pip_cmd[-4:-2]) is wheel_only
    assert pip_cmd[-2:] == ["--user", str(wheel)]


def _fake_uv_tool(bin_path: Path, *, removes_on_failure: bool):
    def run(cmd, **kwargs):
        if cmd[:3] == ["uv", "tool", "install"]:
            target = Path(cmd[-1]).name
            if "0.40.0" in target:
                if removes_on_failure:
                    bin_path.unlink(missing_ok=True)
                return MagicMock(returncode=1)
            bin_path.write_text(target.split("-")[1])
            return MagicMock(returncode=0)
        if cmd[0] == "curl":
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"new wheel")
            return MagicMock(returncode=0)
        if cmd[0] == str(bin_path) and bin_path.exists():
            return MagicMock(returncode=0, stdout=f"agnes {bin_path.read_text()}\n", stderr="")
        raise FileNotFoundError(cmd[0])

    return run


@pytest.mark.parametrize(
    ("removes_on_failure", "installs", "detail"),
    [
        (True, 2, "install rc=1 (uv-tool); agnes was removed; rolled back to 0.30.0"),
        (False, 1, "install rc=1 (uv-tool); agnes 0.30.0 still installed"),
    ],
)
def test_a_failed_install_restores_agnes_only_when_it_removed_it(tmp_path, removes_on_failure, installs, detail):
    from cli.commands import self_upgrade as su
    from cli.commands import update as upd

    src = tmp_path / "prior.whl"
    src.write_bytes(b"prior wheel")
    su._record_last_known_good_meta({"download_url": _PRIOR_URL, **su._record_wheel_cache("0.30.0", src)})
    bin_path = tmp_path / "bin" / "agnes"
    bin_path.parent.mkdir()
    bin_path.write_text("0.30.0")
    fake = _fake_uv_tool(bin_path, removes_on_failure=removes_on_failure)
    report: list[dict] = []
    with (
        patch("cli.commands.self_upgrade.check", return_value=_outdated_info()),
        patch("cli.commands.self_upgrade._uv_tool_bin_path", lambda: bin_path if bin_path.exists() else None),
        patch("cli.commands.self_upgrade.subprocess.run", side_effect=fake) as mock_run,
    ):
        upd._step_cli(quiet=True, report=report)

    uv_installs = [c.args[0] for c in mock_run.call_args_list if c.args[0][:3] == ["uv", "tool", "install"]]
    assert len(uv_installs) == installs
    assert bin_path.read_text() == "0.30.0"
    assert report == [{"stage": "cli", "status": "error", "detail": detail}]
