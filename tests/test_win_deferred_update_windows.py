import base64
import hashlib
import json
import subprocess
import sys
import zipfile

import pytest

from cli.commands import _win_deferred_update as h

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="needs the mandatory file locks of Windows"),
    pytest.mark.timeout(600),
]

_EXITED_PID = 2147483647


def _wheel(directory, version):
    dist = f"agnes_the_ai_analyst-{version}.dist-info"
    files = {
        "agnes_probe.py": f"def main():\n    print('agnes {version}')\n",
        f"{dist}/METADATA": f"Metadata-Version: 2.1\nName: agnes-the-ai-analyst\nVersion: {version}\n",
        f"{dist}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{dist}/entry_points.txt": "[console_scripts]\nagnes = agnes_probe:main\n",
    }
    record = []
    for name, text in files.items():
        data = text.encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{name},sha256={digest},{len(data)}")
    record.append(f"{dist}/RECORD,,")
    path = directory / f"agnes_the_ai_analyst-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
        zf.writestr(f"{dist}/RECORD", "\n".join(record) + "\n")
    return path


def _tree(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_update_defers_while_the_venv_runs_and_installs_once_it_exits(monkeypatch, tmp_path):
    monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tmp_path / "bin"))
    monkeypatch.setattr(h, "_MOVE_BUDGET_S", 5.0)
    monkeypatch.setattr(h, "_INSTALL_BACKOFF_S", 0.5)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    old_wheel = _wheel(tmp_path, "1.0.0")
    new_wheel = _wheel(tmp_path, "2.0.0")
    venv = tmp_path / "tools" / h._TOOL_PKG

    subprocess.run(["uv", "tool", "install", "--force", str(old_wheel)], check=True)
    holder = subprocess.Popen(
        [str(venv / "Scripts" / "python.exe"), "-c", "import sys; print('ready', flush=True); sys.stdin.read()"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "ready"
        before = _tree(venv)

        assert h.run(_EXITED_PID, str(new_wheel), "2.0.0", str(cfg)) == h._DEFERRED_RC

        assert _tree(venv) == before
        assert [p.name for p in venv.parent.glob(h._TOOL_PKG + "*")] == [h._TOOL_PKG]
        assert new_wheel.exists()
        assert json.loads((cfg / "upgrade_status.json").read_text())["last_outcome"] == "deferred"
        assert h._installed_version_ok("1.0.0")[0]
    finally:
        holder.stdin.close()
        holder.wait(timeout=60)

    assert h.run(_EXITED_PID, str(new_wheel), "2.0.0", str(cfg)) == 0
    assert h._installed_version_ok("2.0.0")[0]
    assert [p.name for p in venv.parent.glob(h._TOOL_PKG + "*")] == [h._TOOL_PKG]
    assert json.loads((cfg / "upgrade_status.json").read_text())["last_outcome"] == "success"
