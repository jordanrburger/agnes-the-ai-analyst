import os
import time
from pathlib import Path

import pytest

from app.marketplace_server import git_backend

DAY = 24 * 3600
MB = 1024 * 1024


def _entry(root: Path, name: str, *, age: float, size: int = 1024, now: float) -> Path:
    path = root / name
    (path / "objects").mkdir(parents=True)
    (path / "objects" / "pack").write_bytes(b"x" * size)
    os.utime(path, (now - age, now - age))
    return path


@pytest.fixture
def root(tmp_path):
    path = tmp_path / "git-cache"
    path.mkdir()
    return path


def test_idle_entry_is_evicted_and_recent_one_kept(root):
    now = time.time()
    idle = _entry(root, "aaaa.v4.git", age=8 * DAY, now=now)
    recent = _entry(root, "bbbb.v4.git", age=1 * DAY, now=now)

    report = git_backend.evict_git_cache(root, now=now, max_bytes=100 * MB)

    assert not idle.exists()
    assert recent.is_dir()
    assert report.removed_idle == 1
    assert report.kept == 1


def test_stale_tmp_build_removed_but_in_flight_build_kept(root):
    now = time.time()
    stale = _entry(root, ".tmp-aaaa.0123.git", age=7 * 3600, now=now)
    in_flight = _entry(root, ".tmp-bbbb.4567.git", age=2 * 3600, now=now)

    report = git_backend.evict_git_cache(root, now=now, max_bytes=100 * MB)

    assert not stale.exists()
    assert in_flight.is_dir()
    assert report.removed_leftovers == 1


def test_interrupted_eviction_leftover_is_removed(root):
    now = time.time()
    leftover = _entry(root, ".evict-0123.git", age=10, now=now)

    git_backend.evict_git_cache(root, now=now, max_bytes=100 * MB)

    assert not leftover.exists()


def test_size_cap_evicts_least_recently_served_first(root):
    now = time.time()
    oldest = _entry(root, "a.v4.git", age=3 * DAY, size=MB, now=now)
    middle = _entry(root, "b.v4.git", age=2 * DAY, size=MB, now=now)
    newest = _entry(root, "c.v4.git", age=1 * DAY, size=MB, now=now)

    report = git_backend.evict_git_cache(root, now=now, max_bytes=2 * MB + MB // 2)

    assert not oldest.exists()
    assert middle.is_dir()
    assert newest.is_dir()
    assert report.removed_over_cap == 1
    assert report.kept == 2


def test_size_cap_never_evicts_an_entry_inside_the_grace_window(root):
    now = time.time()
    just_served = _entry(root, "a.v4.git", age=60, size=2 * MB, now=now)
    just_built = _entry(root, "b.v4.git", age=5, size=2 * MB, now=now)

    report = git_backend.evict_git_cache(root, now=now, max_bytes=MB)

    assert just_served.is_dir()
    assert just_built.is_dir()
    assert report.removed_over_cap == 0


def test_entry_served_after_selection_is_restored(root):
    now = time.time()
    entry = _entry(root, "a.v4.git", age=8 * DAY, now=now)
    observed = entry.lstat().st_mtime
    os.utime(entry)

    assert git_backend._evict_entry(entry, observed) is False
    assert entry.is_dir()
    assert not [p for p in root.iterdir() if p.name.startswith(".evict-")]


def test_non_repo_files_in_cache_dir_are_left_alone(root):
    now = time.time()
    marker = root / ".last-evict"
    marker.write_text("")
    os.utime(marker, (now - 30 * DAY, now - 30 * DAY))

    git_backend.evict_git_cache(root, now=now, max_bytes=0)

    assert marker.exists()


def test_symlinked_entry_is_not_followed(root, tmp_path):
    now = time.time()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("x")
    link = root / "a.v4.git"
    link.symlink_to(outside)
    os.utime(link, (now - 30 * DAY, now - 30 * DAY), follow_symlinks=False)

    git_backend.evict_git_cache(root, now=now, max_bytes=0)

    assert (outside / "keep").exists()


@pytest.mark.parametrize(
    ("configured", "expected_mb"),
    [
        (None, git_backend.GIT_CACHE_DEFAULT_MAX_MB),
        (2048, 2048),
        ("512", 512),
        (0, git_backend.GIT_CACHE_DEFAULT_MAX_MB),
        ("x", git_backend.GIT_CACHE_DEFAULT_MAX_MB),
        (True, git_backend.GIT_CACHE_DEFAULT_MAX_MB),
    ],
)
def test_max_bytes_is_read_from_instance_config(monkeypatch, configured, expected_mb):
    def fake_get_value(*keys, default=None):
        assert keys == ("marketplace", "git_cache_max_mb")
        return default if configured is None else configured

    monkeypatch.setattr(git_backend, "get_value", fake_get_value)

    assert git_backend.git_cache_max_bytes() == expected_mb * MB


def test_request_sweep_is_throttled_by_marker(root, monkeypatch):
    started = []
    monkeypatch.setattr(git_backend, "_sweep", lambda r: started.append(r))

    assert git_backend.request_sweep(root) is True
    (root / ".last-evict").touch()
    assert git_backend.request_sweep(root) is False

    stale = time.time() - git_backend.GIT_CACHE_SWEEP_INTERVAL_SECONDS - 5
    os.utime(root / ".last-evict", (stale, stale))
    assert git_backend.request_sweep(root) is True

    deadline = time.time() + 5
    while len(started) < 2 and time.time() < deadline:
        time.sleep(0.01)
    assert started == [root, root]


def test_sweep_touches_marker_and_evicts(root):
    now = time.time()
    idle = _entry(root, "a.v4.git", age=8 * DAY, now=now)

    git_backend._sweep(root)

    assert not idle.exists()
    assert (root / ".last-evict").exists()


@pytest.fixture
def stub_marketplace(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(git_backend.marketplace_filter, "resolve_user_marketplace", lambda *a, **k: [])
    monkeypatch.setattr(git_backend.marketplace_filter, "compute_etag", lambda *a, **k: "e" * 16)
    sweeps = []

    def record(root):
        sweeps.append(sorted(p.name for p in root.iterdir() if not p.name.startswith(".")))
        return True

    monkeypatch.setattr(git_backend, "request_sweep", record)
    return sweeps


def test_cache_hit_refreshes_last_access(stub_marketplace):
    user = {"id": "u", "email": "u@example.com"}
    target = git_backend.ensure_repo_for_user(None, user)
    old = time.time() - 3 * DAY
    os.utime(target, (old, old))

    assert git_backend.ensure_repo_for_user(None, user) == target

    assert time.time() - target.stat().st_mtime < 60
    assert len(stub_marketplace) == 1


def test_cache_miss_requests_sweep_and_rebuilds_evicted_entry(stub_marketplace):
    user = {"id": "u", "email": "u@example.com"}
    target = git_backend.ensure_repo_for_user(None, user)
    old = time.time() - 8 * DAY
    os.utime(target, (old, old))
    git_backend.evict_git_cache(target.parent, max_bytes=100 * MB)
    assert not target.exists()

    assert git_backend.ensure_repo_for_user(None, user) == target

    assert (target / "HEAD").is_file()
    assert time.time() - target.stat().st_mtime < 60
    assert len(stub_marketplace) == 2


def test_sweep_after_a_miss_sees_the_new_repo(stub_marketplace):
    target = git_backend.ensure_repo_for_user(None, {"id": "u", "email": "u@example.com"})

    assert stub_marketplace == [[target.name]]


def test_sweep_is_requested_even_when_the_build_fails(stub_marketplace, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(git_backend, "build_bare_repo", fail)

    with pytest.raises(OSError):
        git_backend.ensure_repo_for_user(None, {"id": "u", "email": "u@example.com"})

    assert stub_marketplace == [[]]
