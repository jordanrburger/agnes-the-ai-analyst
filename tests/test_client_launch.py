import json
import os
import subprocess
import sys

import pytest

from cli.lib import client_launch

_ECHO_ARGS = "import json, sys\nprint(json.dumps(sys.argv[1:]))\n"


@pytest.fixture
def windows_path(tmp_path, monkeypatch):
    def install(*files):
        dirs = []
        for rel in files:
            path = tmp_path / rel
            path.parent.mkdir(exist_ok=True)
            if path.suffix == ".cmd":
                (path.parent / "echo_args.py").write_text(_ECHO_ARGS)
                path.write_text(f'@"{sys.executable}" "%~dp0echo_args.py" %*\r\n')
            else:
                path.write_text("#!/bin/sh\n")
            path.chmod(0o755)
            if path.parent not in dirs:
                dirs.append(path.parent)
        monkeypatch.setenv("PATH", os.pathsep.join(str(d) for d in dirs))
        monkeypatch.setattr(client_launch, "_is_windows", lambda: True)
        return tmp_path

    return install


def test_the_extensionless_npm_shim_is_skipped_and_the_native_exe_wins(windows_path):
    root = windows_path("npm dir/claude", "npm dir/claude.cmd", "native/claude.exe")
    assert client_launch.resolve_client("claude") == str(root / "native" / "claude.exe")


def test_an_npm_only_install_launches_its_cmd_shim(windows_path):
    root = windows_path("npm dir/codex", "npm dir/codex.cmd")
    shim = client_launch.resolve_client("codex")
    assert shim == str(root / "npm dir" / "codex.cmd")
    if sys.platform == "win32":
        args = ["plugin", "marketplace", "add", r"C:\Users\Jane Doe\.codex\market"]
        result = subprocess.run([shim, *args], capture_output=True, text=True, check=True, timeout=60)
        assert json.loads(result.stdout) == args
