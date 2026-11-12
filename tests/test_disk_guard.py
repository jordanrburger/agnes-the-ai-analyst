"""Tests for the basetemp disk lifecycle in ``tests/conftest.py``.

A full local run writes tens of GB of DuckDB/parquet/pgserver fixtures into
pytest's basetemp. Two conftest hooks manage that: a pre-flight disk guard
(refuse to start a run the disk cannot absorb — otherwise the suite emits
thousands of ``OSError: [Errno 28]`` teardown errors that bury the real
result and wedge the machine at 100% full) and a post-success sweep (a fully
green run deletes its own basetemp at session end; failed runs keep theirs
for debugging).

The guard is deliberately advisory above a very low floor: CI shards the
suite across many jobs (12 main, 16 db_pg) and needs far less headroom than a single
local run, so a threshold tuned for local use must never abort a CI shard.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import (
    basetemp_sweep_verdict,
    disk_guard_verdict,
)


class TestOptOut:
    def test_env_opt_out_silences_every_verdict(self, monkeypatch):
        monkeypatch.setenv("AGNES_SKIP_DISK_CHECK", "1")
        assert disk_guard_verdict(free_bytes=0)[0] == "ok"


class TestBasetempSweep:
    """The post-success sweep must only ever delete pytest's own numbered
    basetemp, only in the controller, and only after a fully green run."""

    def _verdict(self, **overrides) -> bool:
        params = dict(
            exitstatus=0,
            is_xdist_worker=False,
            user_basetemp=False,
            basetemp=Path("/tmp/pytest-of-dev/pytest-42"),
            keep_env="",
        )
        params.update(overrides)
        return basetemp_sweep_verdict(**params)

    def test_green_run_numbered_dir_is_swept(self):
        assert self._verdict() is True

    def test_xdist_worker_never_sweeps(self):
        # Workers finish before the controller; only the controller may
        # delete the shared numbered dir.
        assert self._verdict(is_xdist_worker=True) is False

    def test_user_specified_basetemp_is_never_deleted(self):
        assert self._verdict(user_basetemp=True) is False

    @pytest.mark.parametrize(
        "path",
        [
            Path("/tmp/pytest-of-dev/pytest-current"),
            Path("/tmp/pytest-of-dev/custom-dir"),
            Path("/tmp/somewhere-else/pytest-42"),
        ],
    )
    def test_only_pytests_own_numbered_dirs_qualify(self, path):
        assert self._verdict(basetemp=path) is False
