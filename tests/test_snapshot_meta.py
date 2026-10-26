import json
import pytest
from pathlib import Path

from cli.snapshot_meta import (
    snapshot_lock,
)


@pytest.fixture
def snap_dir(tmp_path):
    d = tmp_path / "snapshots"
    d.mkdir()
    return d


class TestSnapshotLock:

    def test_lock_works_without_fcntl_module(self, snap_dir):
        """``cli.snapshot_meta`` must not hard-depend on POSIX ``fcntl``.

        Runs in a FRESH interpreter with ``sys.modules["fcntl"] = None``
        installed before the first import, so every ``import fcntl`` below it
        raises ImportError: ``cli.snapshot_meta`` must still import, and the
        lock must still be acquirable and release cleanly. A fresh process
        rather than ``importlib.reload`` — reloading in-process rebinds
        ``SnapshotMeta`` to a new class, and dataclass ``__eq__`` compares by
        class, so other tests holding the old one would start failing under
        any ordering that put them after this one.

        This does NOT exercise the native Windows backend (``msvcrt`` via
        ``filelock``). ``filelock`` picks its backend by platform: on a POSIX
        host with ``fcntl`` masked it falls back to ``SoftFileLock``, never to
        the Windows one. That backend was verified manually on native
        Windows; no CI job runs it.

        ``-W ignore::UserWarning`` because that POSIX fallback warns ("only
        soft file lock is available") — expected here, and the child must not
        turn it into an error under an inherited ``PYTHONWARNINGS``.
        """
        import subprocess
        import sys

        child = (
            "import sys; sys.modules['fcntl'] = None; "
            "from pathlib import Path; "
            "import cli.snapshot_meta as sm; "
            "d = Path(sys.argv[1]); "
            "lock = sm.snapshot_lock(d); lock.__enter__(); "
            "assert (d / '.lock').exists(); "
            "lock.__exit__(None, None, None); "
            "print('ok')"
        )
        proc = subprocess.run(
            [sys.executable, "-W", "ignore::UserWarning", "-c", child, str(snap_dir)],
            capture_output=True,
            text=True,
            timeout=30,
            cwd=str(Path(__file__).resolve().parents[1]),
        )
        assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
        assert proc.stdout.strip() == "ok"

    def test_lock_is_exclusive_across_processes(self, snap_dir):
        """A second *process* blocks until the first releases (OS-level lock).

        The thread test above proves nothing on a lock that is only
        thread-local; snapshot installs run in separate ``agnes`` processes.
        """
        import subprocess
        import sys

        child = (
            "import sys; from pathlib import Path; "
            "from filelock import FileLock, Timeout; "
            "from cli.snapshot_meta import snapshot_lock; "
            "d = Path(sys.argv[1]); "
            "probe = FileLock(str(d / '.lock')); "
            "busy = False\n"
            "try:\n"
            "    probe.acquire(timeout=0)\n"
            "    probe.release()\n"
            "except Timeout:\n"
            "    busy = True\n"
            "print('busy' if busy else 'free', flush=True)\n"
            "sys.stdin.readline()\n"
            "with snapshot_lock(d):\n"
            "    print('acquired', flush=True)\n"
        )
        with snapshot_lock(snap_dir):
            proc = subprocess.Popen(
                [sys.executable, "-c", child, str(snap_dir)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                cwd=str(Path(__file__).resolve().parents[1]),
            )
            assert proc.stdout.readline().strip() == "busy"
        out, _ = proc.communicate("\n", timeout=10)
        assert proc.returncode == 0, out
        assert out.strip() == "acquired"
