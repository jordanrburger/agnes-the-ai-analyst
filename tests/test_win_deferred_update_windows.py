import base64
import hashlib
import json
import os
import shutil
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
        "agnes_probe.py": (
            "import os, sys\n"
            "def main():\n"
            "    if sys.argv[1:] == ['hold']:\n"
            "        print(os.getpid(), flush=True)\n"
            "        sys.stdin.read()\n"
            "        return\n"
            "    if sys.argv[1:] == ['mcp']:\n"
            "        print('serving', flush=True)\n"
            "        sys.stdin.read()\n"
            "        return\n"
            f"    print('agnes {version}')\n"
        ),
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


def _wait_from_a_later_process(helper, pid, started, timeout_s):
    code = (
        f"helper = __import__('runpy').run_path({str(helper)!r}); "
        f"chain = helper['_staging_chain']({pid}, {started}); "
        "print(len(chain), flush=True); "
        f"print(helper['_wait_for_chain'](chain, {timeout_s}) or 'exited')"
    )
    return subprocess.Popen([sys.executable, "-I", "-c", code], stdout=subprocess.PIPE, text=True)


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
        [str(tmp_path / "bin" / "agnes.exe"), "hold"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        staging = int(holder.stdout.readline())
        helper = tmp_path / "agnes_deferred_update.py"
        shutil.copyfile(h.__file__, helper)
        chain = h._staging_chain(staging, None)
        me = os.getpid()
        assert h.own_start_time() == h._process_table(ancestors_of=me)[me].created
        assert [p.pid for p in chain][::2] == [staging, holder.pid]
        assert [os.path.basename(p.exe).lower() for p in chain] == ["python.exe", "python.exe", "agnes.exe"]
        alive = _wait_from_a_later_process(helper, staging, chain[0].created, 1.0).communicate(timeout=60)[0].split()
        assert alive[0] == "3"
        assert " ".join(alive[1:]) == h._STILL_RUNNING
        before = _tree(venv)

        assert h.run(_EXITED_PID, str(new_wheel), "2.0.0", str(cfg)) == h._DEFERRED_RC

        assert _tree(venv) == before
        assert [p.name for p in venv.parent.glob(h._TOOL_PKG + "*")] == [h._TOOL_PKG]
        assert new_wheel.exists()
        assert json.loads((cfg / "upgrade_status.json").read_text())["last_outcome"] == "deferred"
        assert h._installed_version_ok("1.0.0")[0]
        waiter = _wait_from_a_later_process(helper, staging, chain[0].created, 60.0)
        assert waiter.stdout.readline().strip() == "3"
    finally:
        holder.stdin.close()

    assert waiter.communicate(timeout=120)[0].strip() == "exited"
    assert holder.poll() is not None
    assert h.run(_EXITED_PID, str(new_wheel), "2.0.0", str(cfg)) == 0
    assert h._installed_version_ok("2.0.0")[0]
    assert [p.name for p in venv.parent.glob(h._TOOL_PKG + "*")] == [h._TOOL_PKG]
    assert json.loads((cfg / "upgrade_status.json").read_text())["last_outcome"] == "success"


_ORPHAN_STARTER = (
    "import subprocess, sys\n"
    "p = subprocess.Popen([sys.argv[1], 'mcp'], stdin=sys.stdin, stdout=subprocess.PIPE, "
    "stderr=subprocess.DEVNULL, text=True)\n"
    "print(p.stdout.readline().strip(), p.pid, flush=True)\n"
)


def test_update_stops_servers_of_closed_sessions_and_keeps_open_ones(monkeypatch, tmp_path):
    monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
    monkeypatch.setenv("UV_TOOL_BIN_DIR", str(tmp_path / "bin"))
    monkeypatch.setattr(h, "_MOVE_BUDGET_S", 5.0)
    monkeypatch.setattr(h, "_INSTALL_BACKOFF_S", 0.5)
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    old_wheel = _wheel(tmp_path, "1.0.0")
    new_wheel = _wheel(tmp_path, "2.0.0")
    venv = tmp_path / "tools" / h._TOOL_PKG
    agnes = tmp_path / "bin" / "agnes.exe"

    subprocess.run(["uv", "tool", "install", "--force", str(old_wheel)], check=True)
    live = subprocess.Popen([str(agnes), "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    read_fd, write_fd = os.pipe()
    try:
        assert live.stdout.readline().strip() == "serving"
        started = subprocess.run(
            [sys.executable, "-c", _ORPHAN_STARTER, str(agnes)],
            stdin=read_fd,
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        word, orphan_pid = started.stdout.split()
        assert word == "serving"

        table = h._process_table()
        open_servers, orphaned = h._servers(table, str(venv), str(agnes))
        assert [chain[-1].pid for chain in open_servers] == [live.pid]
        assert [chain[-1].pid for chain in orphaned] == [int(orphan_pid)]
        host = h._session_host(table, open_servers[0][0])
        assert host.pid == os.getpid()
        live_gone = h._exit_watch(open_servers[0][-1])
        assert live_gone() is False

        assert h.run(_EXITED_PID, str(new_wheel), "2.0.0", str(cfg)) == h._DEFERRED_RC

        status = json.loads((cfg / "upgrade_status.json").read_text())
        assert status["deferred_reason"] == "held by 1 open session; stopped 1 left over"
        assert int(orphan_pid) not in h._process_table()
        assert live.poll() is None
        assert h._installed_version_ok("1.0.0")[0]
    finally:
        os.close(read_fd)
        os.close(write_fd)
        live.stdin.close()
        live.wait(timeout=60)

    assert live_gone() is True
    assert h.run(_EXITED_PID, str(new_wheel), "2.0.0", str(cfg)) == 0
    assert h._installed_version_ok("2.0.0")[0]
    assert "deferred_reason" not in json.loads((cfg / "upgrade_status.json").read_text())
