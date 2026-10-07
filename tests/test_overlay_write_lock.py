from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]

_HOLDER = """
import sys
from app.api.admin import _overlay_write_lock
with _overlay_write_lock:
    print("held", flush=True)
    sys.stdin.readline()
"""

_WRITER = """
import sys
from app.api.admin import _overlay_write_lock, _write_overlay_sections
from app.secrets import _state_dir
name = sys.argv[1]
for i in range(int(sys.argv[2])):
    with _overlay_write_lock:
        _write_overlay_sections(_state_dir() / "instance.yaml", {name: {f"k{i}": i}})
"""


def _env(tmp_path) -> dict[str, str]:
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "STATE_DIR"}
    env["DATA_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = str(REPO)
    return env


def test_an_overlay_save_waits_for_a_save_held_by_another_process(tmp_path, monkeypatch):
    from app.api.admin import _overlay_write_lock

    env = _env(tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STATE_DIR", raising=False)
    holder = subprocess.Popen(
        [sys.executable, "-c", _HOLDER], cwd=REPO, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        acquired = threading.Event()

        def save() -> None:
            with _overlay_write_lock:
                acquired.set()

        waiter = threading.Thread(target=save)
        waiter.start()
        assert not acquired.wait(1.0)
        holder.stdin.write("\n")
        holder.stdin.flush()
        assert acquired.wait(30)
        waiter.join(5)
    finally:
        holder.kill()
        holder.wait(30)


def test_two_processes_saving_the_overlay_lose_no_update(tmp_path):
    env = _env(tmp_path)
    writers = [
        subprocess.Popen([sys.executable, "-c", _WRITER, name, "40"], cwd=REPO, env=env) for name in ("first", "second")
    ]
    for writer in writers:
        assert writer.wait(120) == 0
    overlay = yaml.safe_load((tmp_path / "state" / "instance.yaml").read_text())
    assert overlay["first"] == {f"k{i}": i for i in range(40)}
    assert overlay["second"] == {f"k{i}": i for i in range(40)}
