import os
import subprocess
import sys

import pytest

from cli.lib import client_launch


@pytest.fixture
def windows_path(tmp_path, monkeypatch):
    def install(*files):
        dirs = []
        for rel in files:
            path = tmp_path / rel
            path.parent.mkdir(exist_ok=True)
            path.write_text("@echo off\r\necho launched %*\r\n" if path.suffix == ".cmd" else "#!/bin/sh\n")
            path.chmod(0o755)
            if path.parent not in dirs:
                dirs.append(path.parent)
        monkeypatch.setenv("PATH", os.pathsep.join(str(d) for d in dirs))
        if sys.platform != "win32":
            monkeypatch.setattr(client_launch.os, "name", "nt")
        return tmp_path

    return install


def test_the_extensionless_npm_shim_is_skipped_and_the_native_exe_wins(windows_path):
    root = windows_path("npm/claude", "npm/claude.cmd", "native/claude.exe")
    assert client_launch.resolve_client("claude") == str(root / "native" / "claude.exe")
    assert client_launch.client_argv("claude") == [str(root / "native" / "claude.exe")]


def test_an_npm_only_install_runs_through_cmd(windows_path):
    root = windows_path("npm/codex", "npm/codex.cmd")
    argv = client_launch.client_argv("codex")
    assert argv == ["cmd", "/c", str(root / "npm" / "codex.cmd")]
    if sys.platform == "win32":
        result = subprocess.run([*argv, "mcp"], capture_output=True, text=True, check=True, timeout=60)
        assert result.stdout.strip() == "launched mcp"
