from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from connectors.snowflake import attach

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "install-adbc-driver.sh"


def _stub_python(tmp_path: Path, exit_code: int) -> tuple[Path, Path]:
    calls = tmp_path / "calls.log"
    stub = tmp_path / "fake-python"
    stub.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\nexit {exit_code}\n')
    stub.chmod(0o755)
    return stub, calls


def _run_script(stub: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), str(REPO)],
        env={"PATH": "/usr/bin:/bin", "AGNES_PYTHON": str(stub)},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_script_refuses_instead_of_installing_an_unpinned_driver(tmp_path):
    stub, calls = _stub_python(tmp_path, exit_code=1)

    result = _run_script(stub)

    assert result.returncode == 1
    assert "scripts/ci/install-from-lock.sh" in result.stderr
    assert f"INSTALL_PYTHON={stub}" in result.stderr
    assert calls.read_text().splitlines() == ["-c import adbc_driver_snowflake"]


def test_printed_recovery_command_survives_a_path_with_spaces(tmp_path):
    spaced = tmp_path / "dir with space"
    spaced.mkdir()
    stub, _calls = _stub_python(spaced, exit_code=1)

    result = _run_script(stub)

    line = next(ln for ln in result.stderr.splitlines() if "install-from-lock.sh" in ln)
    command = line.strip().split(" scripts/ci/install-from-lock.sh")[0]
    echoed = subprocess.run(
        ["bash", "-c", f"{command} bash -c 'printf %s \"$INSTALL_PYTHON\"'"],
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    assert echoed.stdout == str(stub)


def test_script_still_copies_the_driver_when_it_is_installed(tmp_path):
    stub, calls = _stub_python(tmp_path, exit_code=0)

    result = _run_script(stub)

    assert result.returncode == 0
    assert calls.read_text().splitlines() == ["-c import adbc_driver_snowflake", "-"]


def test_missing_driver_error_points_to_the_lock_install(tmp_path, monkeypatch):
    monkeypatch.setattr(attach, "_duckdb_extension_dir", lambda: tmp_path)
    monkeypatch.setattr(attach, "_find_adbc_driver_library", lambda: None)

    with pytest.raises(RuntimeError) as excinfo:
        attach.install_snowflake_adbc_driver(missing_ok=False)

    message = str(excinfo.value)
    assert "scripts/ci/install-from-lock.sh" in message
