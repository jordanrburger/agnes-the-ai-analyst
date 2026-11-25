from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "agnes-computers-host.sh"
TOOLS = ("systemctl", "incus", "docker", "apt-get", "curl", "getent")


def _run(tmp_path: Path, instance_yaml: str | None) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
    app = tmp_path / "app"
    app.mkdir()
    (app / ".env").write_text("AGNES_TAG=stable\n")
    state = tmp_path / "state"
    state.mkdir()
    if instance_yaml is not None:
        (state / "instance.yaml").write_text(instance_yaml)
    tools = tmp_path / "bin"
    tools.mkdir()
    calls = tmp_path / "calls"
    for tool in TOOLS:
        stub = tools / tool
        stub.write_text(f"#!/bin/sh\necho {tool} >> {calls}\n")
        stub.chmod(0o755)
    env = {
        **os.environ,
        "AGNES_APP_DIR": str(app),
        "STATE_DIR": str(state),
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
    }
    result = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
    return result, app, calls


@pytest.mark.parametrize(
    "instance_yaml",
    ["features:\n  computers_enabled: false\n", "", None],
    ids=["computers-off", "empty-instance-file", "no-instance-file"],
)
def test_a_host_without_computers_on_is_left_alone(tmp_path, instance_yaml):
    result, app, calls = _run(tmp_path, instance_yaml)

    assert result.returncode == 0, result.stderr
    assert not calls.exists()
    assert (app / ".env").read_text() == "AGNES_TAG=stable\n"
