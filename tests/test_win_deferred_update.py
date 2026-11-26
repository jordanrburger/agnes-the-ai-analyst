"""Tests for the Windows deferred self-update helper (cli/commands/_win_deferred_update).

The helper runs OUTSIDE the agnes tool venv and does the swap after the agnes
process exits. These tests exercise its pure logic (PID-wait / uv-install /
verify / rollback / status) with subprocess mocked, so they run on any OS."""

import json

import pytest

from cli.commands import _win_deferred_update as h

_real_wait_for_exit = h._wait_for_exit


@pytest.fixture(autouse=True)
def _staging_process_exited(monkeypatch):
    monkeypatch.setattr(h, "_wait_for_exit", lambda pid, timeout_s, started: "")


@pytest.fixture(autouse=True)
def _tool_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tmp_path / "tools" / "bin"))
    (tmp_path / "tools" / h._TOOL_PKG / "Scripts").mkdir(parents=True)


def test_run_success_writes_status_and_lkg(monkeypatch, tmp_path):
    monkeypatch.setattr(h, "_uv_install", lambda wheel, **k: (0, ""))
    monkeypatch.setattr(h, "_installed_version_ok", lambda v: (True, v))

    wheel = tmp_path / "0.72.2.whl"
    wheel.write_bytes(b"new-wheel-bytes")
    cfg = tmp_path / "cfg"
    cfg.mkdir()

    rc = h.run(1234, str(wheel), "0.72.2", str(cfg), None)
    assert rc == 0

    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == "success"
    assert status["consecutive_failures"] == 0

    lkg = json.loads((cfg / "last_known_good.json").read_text())
    assert lkg["version"] == "0.72.2"
    assert lkg["wheel_filename"] == "0.72.2.whl"
    assert lkg["sha256"]


def test_write_status_preserves_pending_changelog_hint(tmp_path):
    """`self_upgrade.py::_spawn_windows_deferred_update` stages the pending
    "what's new" hint before handing off to this helper. `_write_status`
    must merge into the existing file rather than overwrite it, or the
    hint is silently lost the moment the deferred install finishes."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "upgrade_status.json").write_text(
        json.dumps(
            {
                "last_attempt_ts": 1,
                "last_outcome": "success",
                "consecutive_failures": 0,
                "last_upgrade_from": "0.72.1",
                "last_upgrade_to": "0.72.2",
                "changelog_hint_shown": False,
            }
        )
    )

    h._write_status(str(cfg), success=True)

    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == "success"
    assert status["last_upgrade_from"] == "0.72.1"
    assert status["last_upgrade_to"] == "0.72.2"
    assert status["changelog_hint_shown"] is False


def test_write_status_failure_preserves_hint_and_sets_reason(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "upgrade_status.json").write_text(
        json.dumps(
            {
                "last_upgrade_from": "0.72.1",
                "last_upgrade_to": "0.72.2",
                "changelog_hint_shown": False,
            }
        )
    )

    h._write_status(str(cfg), success=False, reason="verify mismatch")

    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == "failure"
    assert status["last_failure_reason"] == "verify mismatch"
    assert status["last_upgrade_from"] == "0.72.1"
    assert status["last_upgrade_to"] == "0.72.2"


def test_write_status_success_clears_stale_failure_reason(tmp_path):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "upgrade_status.json").write_text(json.dumps({"last_failure_reason": "old reason"}))

    h._write_status(str(cfg), success=True)

    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert "last_failure_reason" not in status


def test_write_status_success_clears_warned_at_failures(tmp_path):
    """A prior failure streak already warned at count 3
    (`cli.upgrade_status.mark_warned`); a successful deferred install must
    drop `warned_at_failures` along with `consecutive_failures`, or a LATER,
    entirely new streak that climbs back to 3 would silently skip its own
    warning (`should_warn`'s "already warned at this count" check would see
    the stale value and match)."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "upgrade_status.json").write_text(json.dumps({"consecutive_failures": 3, "warned_at_failures": 3}))

    h._write_status(str(cfg), success=True)

    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["consecutive_failures"] == 0
    assert "warned_at_failures" not in status


def test_write_status_failure_preserves_warned_at_failures(tmp_path):
    """A FAILURE write must not itself clear `warned_at_failures` -- that
    bookkeeping belongs to `should_warn`/`mark_warned` on the next non-quiet
    command, not to this helper."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "upgrade_status.json").write_text(json.dumps({"consecutive_failures": 3, "warned_at_failures": 3}))

    h._write_status(str(cfg), success=False, reason="still failing")

    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["consecutive_failures"] == 4
    assert status["warned_at_failures"] == 3


def test_run_verify_fails_rolls_back(monkeypatch, tmp_path):
    installs = []
    monkeypatch.setattr(h.subprocess, "run", _fake_uv(tmp_path / "tools", "0.72.1", installs, partial=True))
    monkeypatch.setattr(h.shutil, "rmtree", lambda path, **k: None)

    staged = tmp_path / "0.72.2.whl"
    staged.write_bytes(b"new")
    rollback = tmp_path / "0.72.1.whl"
    rollback.write_bytes(b"old")
    cfg = tmp_path / "cfg"
    cfg.mkdir()

    rc = h.run(1, str(staged), "0.72.2", str(cfg), str(rollback))
    assert rc == 1
    assert [cmd[-1] for cmd in installs] == [str(staged), str(rollback)]

    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == "failure"


def test_main_parses_args_and_empty_rollback_is_none(monkeypatch):
    seen = {}

    def _cap(*a):
        seen["args"] = a
        return 0

    monkeypatch.setattr(h, "run", _cap)
    rc = h.main(["1234", "w.whl", "0.72.2", "/cfg", ""])
    assert rc == 0
    assert seen["args"] == (1234, "w.whl", "0.72.2", "/cfg", None, "/cfg", "", "", None)
    assert h.main(["1234:133000000000000000", "w.whl", "0.72.2", "/cfg", ""]) == 0
    assert seen["args"][0] == 1234
    assert seen["args"][-1] == 133000000000000000


def test_main_passes_install_state_dir(monkeypatch):
    seen = {}

    def _cap(*a):
        seen["args"] = a
        return 0

    monkeypatch.setattr(h, "run", _cap)
    assert h.main(["1234", "w.whl", "0.72.2", "/cfg/profiles/acme", "", "/cfg"]) == 0
    assert seen["args"] == (1234, "w.whl", "0.72.2", "/cfg/profiles/acme", None, "/cfg", "", "", None)
    assert h.main(["1234", "w.whl", "0.72.2", "/cfg", "", "/cfg", "relocate", "C:\\py\\python.exe"]) == 0
    assert seen["args"][-3:-1] == ("relocate", "C:\\py\\python.exe")


def test_run_writes_shared_state_to_install_state_dir(monkeypatch, tmp_path):
    sentinel_seen = []

    def _install(wheel, **k):
        sentinel_seen.append((tmp_path / "shared" / h._UPDATING_SENTINEL).exists())
        return (0, "")

    monkeypatch.setattr(h, "_uv_install", _install)
    monkeypatch.setattr(h, "_installed_version_ok", lambda v: (True, v))
    wheel = tmp_path / "0.72.2.whl"
    wheel.write_bytes(b"w")
    cfg = tmp_path / "profile-cfg"
    shared = tmp_path / "shared"
    cfg.mkdir()
    shared.mkdir()
    assert h.run(1234, str(wheel), "0.72.2", str(cfg), None, str(shared)) == 0
    assert sentinel_seen == [True]
    assert (shared / "last_known_good.json").exists()
    assert not (cfg / "last_known_good.json").exists()
    assert (cfg / "upgrade_status.json").exists()
    assert not (shared / "upgrade_status.json").exists()
    assert not (shared / h._UPDATING_SENTINEL).exists()


def test_run_clears_updating_sentinel_on_install_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(h, "_uv_install", lambda wheel, **k: (2, ""))
    cfg = tmp_path / "cfg"
    cfg.mkdir()

    assert h.run(1, str(tmp_path / "x.whl"), "0.72.3", str(cfg), None) == 2
    assert not (cfg / "deferred-update.active").exists()


def test_looks_like_lock_only_matches_real_locks():
    # Real Windows file-lock errors are retried; anything else (a bad wheel
    # filename, uv missing) must NOT be treated as a lock — otherwise it burns
    # the whole retry budget mislabeled as "venv locked", which is exactly what
    # hid the staged-wheel-filename bug.
    assert h._looks_like_lock("failed to remove directory ...Scripts: Access is denied. (os error 5)")
    assert h._looks_like_lock("cannot access the file because it is being used by another process")
    assert not h._looks_like_lock('The wheel filename "0.72.4.whl" is invalid: Must have a version')
    assert not h._looks_like_lock("")


class _FakeProc:
    def __init__(self, returncode, stderr="", stdout=""):
        self.returncode = returncode
        self.stderr = stderr
        self.stdout = stdout


def test_uv_install_non_lock_error_fails_fast(monkeypatch, tmp_path):
    # A non-lock uv failure (bad wheel, uv missing) will not fix itself, so
    # `_uv_install` must return on the FIRST attempt instead of retrying until
    # the budget drains — the mislabel-as-lock bug that hid the staged-wheel
    # filename regression.
    calls = []

    def fake_run(cmd, **k):
        calls.append(cmd)
        return _FakeProc(2, stderr='The wheel filename "x.whl" is invalid: Must have a version')

    monkeypatch.setattr(h.subprocess, "run", fake_run)
    slept = []
    monkeypatch.setattr(h.time, "sleep", lambda s: slept.append(s))

    rc, _ = h._uv_install("x.whl", config_dir=str(tmp_path), budget_s=5.0, backoff_s=0.01)
    assert rc == 2
    assert len(calls) == 1  # fail-fast: no retry on a non-lock error
    assert slept == []


def test_uv_install_lock_then_success_retries(monkeypatch, tmp_path):
    # A transient Windows lock (a concurrent statusline render holding the
    # venv) IS retried; the second attempt lands once the lock clears.
    monkeypatch.setattr(h.time, "sleep", lambda s: None)  # no real backoff wait
    outcomes = iter([
        _FakeProc(1, stderr="Access is denied. (os error 5)"),
        _FakeProc(0, stderr=""),
    ])
    seen = []

    def fake_run(cmd, **k):
        p = next(outcomes)
        seen.append(p.returncode)
        return p

    monkeypatch.setattr(h.subprocess, "run", fake_run)

    rc, _ = h._uv_install("x.whl", config_dir=str(tmp_path), budget_s=5.0, backoff_s=0.01)
    assert rc == 0
    assert seen == [1, 0]  # retried after the lock error, then succeeded


def test_installed_version_ok_exact_match_not_substring(monkeypatch):
    # `agnes --version` prints "agnes <version>". The check must compare the
    # version TOKEN exactly, not substring-match: expecting 0.72.9 against a
    # binary that reports 0.72.90 (a failed/partial swap) must be a MISMATCH so
    # the caller rolls back instead of scoring it as success.
    monkeypatch.setattr(h.subprocess, "run",
                        lambda *a, **k: _FakeProc(0, stdout="agnes 0.72.90\n"))
    assert h._installed_version_ok("0.72.9")[0] is False

    monkeypatch.setattr(h.subprocess, "run",
                        lambda *a, **k: _FakeProc(0, stdout="agnes 0.72.9\n"))
    assert h._installed_version_ok("0.72.9")[0] is True

    # Non-zero exit is never OK regardless of stdout.
    monkeypatch.setattr(h.subprocess, "run",
                        lambda *a, **k: _FakeProc(1, stdout="agnes 0.72.9\n"))
    assert h._installed_version_ok("0.72.9")[0] is False


def test_installed_version_ok_accepts_the_wheel_filename_spelling(monkeypatch):
    monkeypatch.setattr(h.subprocess, "run",
                        lambda *a, **k: _FakeProc(0, stdout="agnes 1.3.0+2026.09.36912345678\n"))
    assert h._installed_version_ok("1.3.0+2026.9.36912345678")[0] is True
    assert h._installed_version_ok("1.3.0+2026.9.36912345679")[0] is False
    assert h._installed_version_ok("1.3.0")[0] is False


def test_installed_version_ok_ignores_trailing_zero_release_parts(monkeypatch):
    monkeypatch.setattr(h.subprocess, "run",
                        lambda *a, **k: _FakeProc(0, stdout="agnes 1.3.0.0+2026.9.1\n"))
    assert h._installed_version_ok("1.3.0+2026.9.1")[0] is True
    assert h._installed_version_ok("1.3+2026.9.1")[0] is True
    assert h._installed_version_ok("1.3.1+2026.9.1")[0] is False


def test_uv_install_keeps_the_target_venvs_base_python(monkeypatch, tmp_path):
    venv = tmp_path / "agnes-the-ai-analyst"
    (venv / "Scripts").mkdir(parents=True)
    home = tmp_path / "Python312"
    home.mkdir()
    (home / "python.exe").write_text("")
    (venv / "pyvenv.cfg").write_text(f"home = {home}\nimplementation = CPython\nversion_info = 3.12.7\n")
    calls = []
    monkeypatch.setattr(h.subprocess, "run", lambda cmd, **k: calls.append(cmd) or _FakeProc(0, stderr=""))
    rc, _ = h._uv_install("x.whl", python=h._venv_base_python(str(venv)), config_dir=str(tmp_path))
    assert rc == 0
    assert calls == [["uv", "tool", "install", "--force", "--python", str(home / "python.exe"), "x.whl"]]


def test_venv_base_python_falls_back_to_the_venvs_version(tmp_path):
    venv = tmp_path / "agnes-the-ai-analyst"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text(f"home = {tmp_path / 'gone'}\nversion_info = 3.12.7\n")
    assert h._venv_base_python(str(venv)) == "3.12"
    assert h._venv_base_python(str(tmp_path / "missing")) is None


def _fake_uv(tool_dir, version, installs, *, install_rc=0, partial=False, stderr="error: invalid wheel", runs=True):
    def run(cmd, **k):
        if cmd[:3] == ["uv", "tool", "dir"]:
            return _FakeProc(0, stdout=str(tool_dir / "bin" if "--bin" in cmd else tool_dir))
        if cmd[:3] == ["uv", "tool", "install"]:
            installs.append(cmd)
            if partial:
                (tool_dir / h._TOOL_PKG / "Lib").mkdir(parents=True, exist_ok=True)
            return _FakeProc(install_rc, stderr="" if install_rc == 0 else stderr)
        if not runs:
            return _FakeProc(1, stderr="ModuleNotFoundError: No module named 'cli'")
        return _FakeProc(0, stdout=f"agnes {version}\n")

    return run


def _tool_venv(tmp_path):
    tools = tmp_path / "tools"
    (tools / h._TOOL_PKG / "Scripts" / "python.exe").write_bytes(b"old")
    wheel = tmp_path / "agnes_the_ai_analyst-0.72.2-py3-none-any.whl"
    wheel.write_bytes(b"new")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "upgrade_status.json").write_text('{"consecutive_failures": 1}')
    return tools, wheel, cfg


@pytest.mark.parametrize("mode", ["", "relocate"])
@pytest.mark.parametrize("held", ["open_file", "running_image"])
def test_run_defers_without_touching_a_venv_that_is_in_use(monkeypatch, tmp_path, held, mode):
    tools, wheel, cfg = _tool_venv(tmp_path)
    installs = []
    monkeypatch.setattr(h.subprocess, "run", _fake_uv(tools, "0.72.2", installs))
    monkeypatch.setattr(h.time, "sleep", lambda s: None)
    monkeypatch.setattr(h, "_MOVE_BUDGET_S", 0.0)

    def denied(src, *a, **k):
        raise PermissionError(13, "Access is denied", src)

    if held == "open_file":
        monkeypatch.setattr(h.os, "rename", denied)
    else:
        real_open = open
        monkeypatch.setattr(
            h,
            "open",
            lambda f, mode="r", *a, **k: (
                denied(f) if f.endswith(".exe") and mode == "r+b" else real_open(f, mode, *a, **k)
            ),
            raising=False,
        )

    assert h.run(1, str(wheel), "0.72.2", str(cfg), None, None, mode, "C:\\py\\python.exe") == h._DEFERRED_RC

    assert installs == []
    assert (tools / h._TOOL_PKG / "Scripts" / "python.exe").read_bytes() == b"old"
    assert wheel.exists()
    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == "deferred"
    assert status["consecutive_failures"] == 1


@pytest.mark.parametrize("mode", ["", "relocate"])
def test_run_restores_the_moved_venv_when_the_install_fails(monkeypatch, tmp_path, mode):
    tools, wheel, cfg = _tool_venv(tmp_path)
    installs = []
    progress = ["Resolved 74 packages in 1.20s", "Prepared 74 packages in 3.40s", "Installed 74 packages in 5.60s"]
    progress += [f" + dependency-{i}==1.0.{i}" for i in range(73)]
    progress.append(" + agnes-the-ai-analyst==0.72.2 (from file:///C:/Users/<user>/.config/agnes/cache/x.whl)")
    error = [
        "error: Failed to install entrypoints for `agnes-the-ai-analyst`",
        "  Caused by: failed to write C:\\Users\\<user>\\.local\\bin\\agnes.exe",
        "  Caused by: trampoline not written",
    ]
    stderr = "\n".join(progress + error)
    monkeypatch.setattr(h.subprocess, "run",
                        _fake_uv(tools, "0.72.2", installs, install_rc=2, partial=True, stderr=stderr))

    assert h.run(1, str(wheel), "0.72.2", str(cfg), None, None, mode, "C:\\py\\python.exe") == 2

    assert len(installs) == 1
    assert (tools / h._TOOL_PKG / "Scripts" / "python.exe").read_bytes() == b"old"
    assert not (tools / h._TOOL_PKG / "Lib").exists()
    assert sorted(p.name for p in tools.iterdir()) == [h._TOOL_PKG]
    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == "failure"
    assert status["consecutive_failures"] == 2
    assert "rc=2" in status["last_failure_reason"]
    assert "Caused by: trampoline not written" in status["last_failure_reason"]
    failed = next(x for x in (cfg / "deferred-update.log").read_text().splitlines() if "uv install failed" in x)
    assert all(line.strip() in failed for line in error)
    assert "dependency-" not in failed
    assert len(failed) < 400


def test_run_defers_while_another_helper_holds_the_swap(monkeypatch, tmp_path):
    tools, wheel, cfg = _tool_venv(tmp_path)
    installs = []
    monkeypatch.setattr(h.subprocess, "run", _fake_uv(tools, "0.72.2", installs))
    held = h._acquire_swap_lock(str(cfg))
    try:
        assert h.run(1, str(wheel), "0.72.2", str(cfg), None) == h._DEFERRED_RC
    finally:
        held.close()

    assert installs == []
    assert (tools / h._TOOL_PKG / "Scripts" / "python.exe").read_bytes() == b"old"
    assert h.run(1, str(wheel), "0.72.2", str(cfg), None) == 0


def test_write_deferred_drops_the_hint_staged_for_the_deferred_version(tmp_path):
    (tmp_path / "upgrade_status.json").write_text(
        json.dumps({"last_upgrade_from": "1.2.0", "last_upgrade_to": "1.3.0", "changelog_hint_shown": False})
    )
    h._write_deferred(str(tmp_path), "1.3.0")
    status = json.loads((tmp_path / "upgrade_status.json").read_text())
    assert "last_upgrade_to" not in status
    assert status["last_outcome"] == "deferred"


@pytest.mark.parametrize(("verify_ok", "expected_rc", "launcher_after"), [(True, 0, "new"), (False, 1, "old")])
def test_relocate_installs_into_the_env_dirs_and_keeps_the_old_launcher_on_failure(
    monkeypatch, tmp_path, verify_ok, expected_rc, launcher_after
):
    launcher = tmp_path / "bin" / "agnes.exe"
    launcher.parent.mkdir()
    launcher.write_text("old")
    pins = []

    def fake_install(wheel, *, python=None, config_dir=None):
        pins.append(python)
        launcher.write_text("new")
        return 0, ""

    monkeypatch.setattr(h, "_launcher_path", lambda: str(launcher))
    monkeypatch.setattr(h, "_uv_install", fake_install)
    monkeypatch.setattr(h, "_installed_version_ok", lambda v: (verify_ok, v if verify_ok else "verify reported ''"))
    wheel = tmp_path / "agnes_the_ai_analyst-9.0.1-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    cfg = tmp_path / "cfg"
    cfg.mkdir()

    rc = h.run(1, str(wheel), "9.0.1", str(cfg), None, None, "relocate", "C:\\py\\python.exe")

    assert rc == expected_rc
    assert pins == ["C:\\py\\python.exe"]
    assert launcher.read_text() == launcher_after
    assert not (tmp_path / "bin" / "agnes.exe.relocate-backup").exists()
    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == ("success" if verify_ok else "failure")


_VENV = "C:\\Users\\u\\AppData\\Roaming\\uv\\tools\\agnes-the-ai-analyst"
_BIN = "C:\\Users\\u\\.local\\bin\\agnes.exe"


def _launch(pid, ppid, created, args="mcp", agnes=_BIN, venv=_VENV):
    tramp = h._Proc(pid, ppid, created, agnes, f'"{agnes}" {args}')
    venv_python = f"{venv}\\Scripts\\python.exe"
    launcher = h._Proc(pid + 1, pid, created + 1, venv_python, f'"{venv_python}" "{agnes}" {args}')
    interp = h._Proc(pid + 2, pid + 1, created + 2, "C:\\py\\python.exe", f'"C:\\py\\python.exe" "{agnes}" {args}')
    return [tramp, launcher, interp]


def _table():
    procs = [
        h._Proc(100, 1, 10, "C:\\claude\\claude.exe", "claude"),
        h._Proc(500, 1, 50, "C:\\Windows\\notepad.exe", "notepad"),
        *_launch(200, 100, 20),
        *_launch(300, 999, 30),
        *_launch(400, 500, 40),
        *_launch(600, 100, 60, args="--profile work mcp serve"),
        h._Proc(700, 100, 70, "C:\\Windows\\System32\\cmd.exe", "cmd.exe /c agnes.cmd mcp"),
        h._Proc(720, 100, 72, "C:\\Windows\\System32\\cmd.exe", 'cmd.exe /d /s /c "agnes --profile=work mcp"'),
        *_launch(730, 720, 73),
        *_launch(710, 700, 71),
        *_launch(800, 999, 80, args="statusline"),
        *_launch(900, 999, 90, agnes="D:\\other\\Scripts\\agnes.exe", venv="D:\\other"),
        h._Proc(950, 999, 95, f"{_VENV}\\Scripts\\python.exe", None),
    ]
    return {p.pid: p for p in procs}


def test_servers_split_by_whether_their_session_is_open():
    live, orphaned = h._servers(_table(), _VENV, _BIN)

    assert sorted([p.pid for p in chain] for chain in live) == [
        [202, 201, 200],
        [602, 601, 600],
        [712, 711, 710, 700],
        [732, 731, 730, 720],
    ]
    assert sorted([p.pid for p in chain] for chain in orphaned) == [[302, 301, 300], [402, 401, 400]]


def test_session_host_looks_past_the_launch_chain():
    table = _table()

    assert h._session_host(table, table[202]).pid == 100
    assert h._session_host(table, table[712]).pid == 100
    assert h._session_host(table, table[302]) is None
    assert h._session_host(table, table[402]) is None


@pytest.mark.parametrize(
    ("held_by_live", "expected_rc", "reason"),
    [(True, h._DEFERRED_RC, "held by 1 open session; stopped 2 left over"), (False, 0, None)],
)
def test_swap_stops_left_over_servers_and_names_what_holds_the_venv(
    monkeypatch, tmp_path, held_by_live, expected_rc, reason
):
    tools, wheel, cfg = _tool_venv(tmp_path)
    table = _table()
    stopped = []

    def terminate(proc):
        stopped.append(proc.pid)
        table.pop(proc.pid)
        return True

    def in_use(venv):
        return any(pid in table for pid in (302, 402)) or held_by_live

    monkeypatch.setattr(h.subprocess, "run", _fake_uv(tools, "0.72.2", []))
    monkeypatch.setattr(h, "_process_table", lambda: dict(table))
    monkeypatch.setattr(h, "_launcher_path", lambda: _BIN)
    monkeypatch.setattr(h, "_terminate", terminate)
    monkeypatch.setattr(h, "_images_in_use", in_use)
    monkeypatch.setattr(h, "_venv_dir", lambda: _VENV)
    monkeypatch.setattr(h.os.path, "isdir", lambda p: True)
    monkeypatch.setattr(h.os, "rename", lambda src, dst: None)
    monkeypatch.setattr(h, "_restore", lambda venv, aside: True)
    monkeypatch.setattr(h, "_MOVE_BUDGET_S", 0.0)

    assert h.run(1, str(wheel), "0.72.2", str(cfg), None) == expected_rc

    assert sorted(stopped) == [300, 301, 302, 400, 401, 402]
    assert stopped.index(302) < stopped.index(300)
    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status.get("deferred_reason") == reason
    assert "stopped 2 agnes mcp servers" in (cfg / "deferred-update.log").read_text()


@pytest.mark.parametrize("profile", ["default", "work"])
def test_the_registered_mcp_command_is_recognised_as_a_server(monkeypatch, profile):
    import subprocess

    from cli.commands import global_scope

    monkeypatch.setattr(global_scope, "_profile", lambda: profile)
    argv = global_scope._mcp_add_argv(["claude"], _BIN)
    registered = argv[argv.index("--") + 1 :]

    assert h._launcher_in(subprocess.list2cmdline(registered)) == _BIN
    assert h._launcher_in(subprocess.list2cmdline([*registered[:-1], "statusline"])) is None


def test_recorded_reason_is_redacted_like_upgrade_status(tmp_path):
    from cli import upgrade_status as us

    assert [p.pattern for p in h._SECRET_PATTERNS] == [p.pattern for p in us._SECRET_PATTERNS]
    assert h._REASON_LEN == us.MAX_REASON_LEN
    h._write_status(str(tmp_path), success=False, reason="rc=2: error: GET https://user:s3cret@index.example/simple")
    assert "s3cret" not in json.loads((tmp_path / "upgrade_status.json").read_text())["last_failure_reason"]
    assert "aaaa" not in h.output_tail("error: " + "x" * 100 + "?token=" + "a" * 50, 30)


class _FakeKernel:
    def __init__(self, alive_for, *, created=None, open_error=h._ERROR_INVALID_PARAMETER):
        self.alive_for = dict(alive_for)
        self.created = created or {}
        self.open_error = open_error
        self.handles = {}
        self.waited = []

    def GetProcessTimes(self, handle, created, *rest):
        value = self.created.get(self.handles[handle])
        if value is None:
            return 0
        created._obj.value = value
        return 1

    def OpenProcess(self, access, inherit, pid):
        if pid not in self.alive_for:
            return 0
        handle = f"{pid}#{len(self.handles)}"
        self.handles[handle] = pid
        return handle

    def WaitForSingleObject(self, handle, ms):
        pid = self.handles[handle]
        self.waited.append(pid)
        if self.alive_for[pid] > 0:
            self.alive_for[pid] -= 1
            return 258
        return h._WAIT_OBJECT_0

    def CloseHandle(self, handle):
        self.handles.pop(handle, None)


def _kernel(monkeypatch, kernel, table=None):
    monkeypatch.setattr(h, "_wait_for_exit", _real_wait_for_exit)
    monkeypatch.setattr(h, "_win_api", lambda: (kernel, None))
    monkeypatch.setattr(h, "_last_error", lambda: kernel.open_error)
    monkeypatch.setattr(h, "_process_table", lambda ancestors_of=None: table or {})
    monkeypatch.setattr(h.time, "sleep", lambda s: None)


def test_wait_holds_until_the_staging_process_exits(monkeypatch):
    kernel = _FakeKernel({30: 3}, created={30: 40})
    _kernel(monkeypatch, kernel)

    assert h._wait_for_exit(30, 60.0, 40) == ""
    assert kernel.waited == [30, 30, 30, 30]


def test_a_staging_process_that_cannot_be_checked_is_not_treated_as_exited(monkeypatch):
    kernel = _FakeKernel({}, open_error=5)
    _kernel(monkeypatch, kernel)

    assert h._wait_for_exit(30, 0.0) == h._UNCHECKED


@pytest.mark.parametrize("seen_in_snapshot", [False, True])
def test_a_reused_pid_counts_as_exited(monkeypatch, seen_in_snapshot):
    kernel = _FakeKernel({30: 99, 20: 99}, created={30: 5, 20: 1})
    table = {30: h._Proc(30, 20, 5, "C:\\py\\python.exe", None), 20: h._Proc(20, 1, 1, "agnes.exe", None)}
    _kernel(monkeypatch, kernel, table if seen_in_snapshot else None)

    assert h._wait_for_exit(30, 0.0, 40) == ""
    assert kernel.waited == []


def test_wait_covers_the_launchers_the_staging_process_runs_under(monkeypatch, tmp_path):
    venv = tmp_path / "tools" / h._TOOL_PKG
    (venv / "pyvenv.cfg").write_text("home = C:\\py\n")
    table = {
        30: h._Proc(30, 20, 40, "C:\\py\\python.exe", None),
        20: h._Proc(20, 10, 30, str(venv / "Scripts" / "python.exe"), None),
        10: h._Proc(10, 5, 20, "C:\\Users\\<user>\\.agnes\\bin\\agnes.exe", None),
        5: h._Proc(5, 1, 10, "C:\\Program Files\\Claude\\claude.exe", None),
    }
    kernel = _FakeKernel({30: 0, 20: 2, 10: 1, 5: 99}, created={30: 40, 20: 30, 10: 20, 5: 10})
    _kernel(monkeypatch, kernel, table)

    assert h._wait_for_exit(30, 60.0, 40) == ""
    assert kernel.waited == [30, 20, 20, 20, 10, 10]


def test_run_defers_while_the_staging_process_still_runs(monkeypatch, tmp_path):
    tools, wheel, cfg = _tool_venv(tmp_path)
    (cfg / h._UPDATING_SENTINEL).write_text("staged")
    kernel = _FakeKernel({30: 10**6})
    _kernel(monkeypatch, kernel)
    monkeypatch.setattr(h, "_WAIT_TIMEOUT_S", 0.0)
    moved = []
    monkeypatch.setattr(h, "_move_aside", lambda *a: moved.append(a) or (True, ""))

    assert h.run(30, str(wheel), "0.72.2", str(cfg), None) == h._DEFERRED_RC

    assert moved == []
    assert not (cfg / h._UPDATING_SENTINEL).exists()
    assert (tools / h._TOOL_PKG / "Scripts" / "python.exe").read_bytes() == b"old"
    assert wheel.exists()
    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_outcome"] == "deferred"
    assert status["deferred_reason"] == h._STILL_RUNNING


@pytest.mark.parametrize("mode", ["", "relocate"])
def test_a_restored_venv_that_does_not_run_is_not_reported_as_restored(monkeypatch, tmp_path, mode):
    tools, wheel, cfg = _tool_venv(tmp_path)
    (tools / h._TOOL_PKG / "Lib" / "site-packages" / "agnes_the_ai_analyst-0.72.1.dist-info").mkdir(parents=True)
    monkeypatch.setattr(h.subprocess, "run", _fake_uv(tools, "0.72.2", [], install_rc=2, runs=False))

    assert h.run(1, str(wheel), "0.72.2", str(cfg), None, None, mode, "C:\\py\\python.exe") == 2

    log = (cfg / "deferred-update.log").read_text()
    assert "expected 0.72.1" in log
    assert "restored the previous venv" not in log
    status = json.loads((cfg / "upgrade_status.json").read_text())
    assert status["last_failure_reason"] == h._redact(h._reinstall_reason(str(wheel)))
