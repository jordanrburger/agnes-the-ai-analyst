"""Tests for per-issue advisory file locking (connectors/jira/file_lock.py).

Verifies that issue_json_lock correctly:
- Acquires and releases locks via context manager
- Auto-creates the .locks/ directory
- Provides mutual exclusion for the same issue key (threading)
- Allows concurrent locks on different issue keys
"""

import fcntl
import threading
from pathlib import Path

import pytest

from connectors.jira.file_lock import issue_json_lock


def _held(lock_path: Path) -> bool:
    with open(lock_path, "w") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(probe, fcntl.LOCK_UN)
        return False


class TestBasicLockUnlock:
    """Context manager acquires and releases the lock cleanly."""

    def test_lock_creates_lock_file(self, tmp_path: Path) -> None:
        """Lock file is created when the context manager is entered."""
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()

        with issue_json_lock(issues_dir, "SUPPORT-100"):
            lock_file = issues_dir / ".locks" / "SUPPORT-100.lock"
            assert lock_file.exists(), "Lock file should exist while lock is held"

    def test_lock_file_persists_after_release(self, tmp_path: Path) -> None:
        """Lock file remains on disk after context manager exits (only the advisory lock is released)."""
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()

        with issue_json_lock(issues_dir, "SUPPORT-200"):
            pass

        lock_file = issues_dir / ".locks" / "SUPPORT-200.lock"
        assert lock_file.exists(), "Lock file should persist after release"

    def test_lock_can_be_reacquired(self, tmp_path: Path) -> None:
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()
        lock_path = issues_dir / ".locks" / "SUPPORT-300.lock"

        with issue_json_lock(issues_dir, "SUPPORT-300"):
            assert _held(lock_path)
        assert not _held(lock_path)

        with issue_json_lock(issues_dir, "SUPPORT-300"):
            assert _held(lock_path)
        assert not _held(lock_path)


class TestLocksDirectoryCreation:
    """The .locks/ subdirectory is created automatically."""

    def test_locks_dir_created_when_missing(self, tmp_path: Path) -> None:
        """If .locks/ does not exist, it is created on first lock acquisition."""
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()

        locks_dir = issues_dir / ".locks"
        assert not locks_dir.exists(), "Precondition: .locks/ should not exist yet"

        with issue_json_lock(issues_dir, "TEST-1"):
            assert locks_dir.is_dir(), ".locks/ directory should be created"

    def test_nested_parent_creation(self, tmp_path: Path) -> None:
        """If issues_dir itself does not exist, parents are created (parents=True)."""
        issues_dir = tmp_path / "deep" / "nested" / "issues"
        # issues_dir does not exist yet

        with issue_json_lock(issues_dir, "TEST-3"):
            assert (issues_dir / ".locks").is_dir()


class TestConcurrentLockExclusion:
    """Two threads cannot hold the same issue lock simultaneously."""

    def test_mutual_exclusion_same_issue(self, tmp_path: Path) -> None:
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()
        lock_path = issues_dir / ".locks" / "SUPPORT-999.lock"

        order: list[str] = []
        holder_in = threading.Event()
        release_holder = threading.Event()

        def holder() -> None:
            with issue_json_lock(issues_dir, "SUPPORT-999"):
                order.append("enter:A")
                holder_in.set()
                release_holder.wait(timeout=5)
                order.append("exit:A")

        def contender() -> None:
            with issue_json_lock(issues_dir, "SUPPORT-999"):
                order.append("enter:B")

        t1 = threading.Thread(target=holder)
        t1.start()
        assert holder_in.wait(timeout=5)
        assert _held(lock_path)

        t2 = threading.Thread(target=contender)
        t2.start()
        assert _held(lock_path)
        assert order == ["enter:A"]

        release_holder.set()
        t1.join(timeout=5)
        t2.join(timeout=5)

        assert not t1.is_alive() and not t2.is_alive()
        assert order == ["enter:A", "exit:A", "enter:B"]
        assert not _held(lock_path)

    def test_counter_integrity_under_contention(self, tmp_path: Path) -> None:
        """Multiple threads incrementing a shared counter must not lose updates.

        Without locking, concurrent read-modify-write would cause lost updates.
        With locking, the final counter value must equal the number of increments.
        """
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()

        counter_file = tmp_path / "counter.txt"
        counter_file.write_text("0")

        num_threads = 4
        increments_per_thread = 20
        barrier = threading.Barrier(num_threads)

        def increment_worker() -> None:
            barrier.wait()
            for _ in range(increments_per_thread):
                with issue_json_lock(issues_dir, "COUNTER-ISSUE"):
                    value = int(counter_file.read_text())
                    value += 1
                    counter_file.write_text(str(value))

        threads = [threading.Thread(target=increment_worker) for _ in range(num_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        expected = num_threads * increments_per_thread
        actual = int(counter_file.read_text())
        assert actual == expected, (
            f"Counter should be {expected} but got {actual} (indicates lost updates due to missing mutual exclusion)"
        )


class TestDifferentIssuesNotBlocked:
    """Locks on different issue keys do not block each other."""

    def test_different_keys_lock_concurrently(self, tmp_path: Path) -> None:
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()
        locks_dir = issues_dir / ".locks"

        inside: list[str] = []

        def other() -> None:
            with issue_json_lock(issues_dir, "BETA-2"):
                inside.append("BETA-2")

        with issue_json_lock(issues_dir, "ALPHA-1"):
            t = threading.Thread(target=other)
            t.start()
            t.join(timeout=5)
            assert not t.is_alive()
            assert inside == ["BETA-2"]
            assert _held(locks_dir / "ALPHA-1.lock")
            assert not _held(locks_dir / "BETA-2.lock")

    def test_separate_lock_files_created(self, tmp_path: Path) -> None:
        """Each issue key gets its own lock file."""
        issues_dir = tmp_path / "issues"
        issues_dir.mkdir()

        with issue_json_lock(issues_dir, "FOO-1"):
            with issue_json_lock(issues_dir, "BAR-2"):
                locks_dir = issues_dir / ".locks"
                lock_files = sorted(f.name for f in locks_dir.iterdir())
                assert "BAR-2.lock" in lock_files
                assert "FOO-1.lock" in lock_files
