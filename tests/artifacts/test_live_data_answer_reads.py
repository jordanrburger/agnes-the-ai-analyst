"""How much a viewer refresh's answer, and the data-status manifest, read.

The run and its commit read strictly fresh. The answer after the commit, and
``manifest_for``, re-check every cached entry; these tests pin that they do
it under one request memo and one table-registry snapshot, judge the cadence
on the state they already hold, and still answer exactly what a separate
``next_allowed_at`` call would.
"""

from __future__ import annotations

import pytest

from src.artifacts.live_data import _iso
from tests.artifacts import test_live_data as _live

VIEWER = _live.VIEWER
_artifact = _live._artifact

store = _live.store
runner = _live.runner
cache = _live.cache
limits = _live.limits
repos = _live.repos
svc = _live.svc
audience = _live.audience
access = _live.access
live = _live.live


class CountingCatalog(_live.FakeCatalog):
    """The registry double, counting the full reads made while ``counting``."""

    def __init__(self) -> None:
        self.counting = False
        self.reads = 0

    def list_all(self):
        if self.counting:
            self.reads += 1
        return super().list_all()


def _queries(n: int) -> list[dict]:
    return [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders", "description": None} for i in range(n)]


def _count_after_commit(live, monkeypatch, catalog: CountingCatalog, reads_back: list) -> None:
    """Start counting once the commit returns: what follows is the answer."""
    real_commit = live._commit_viewer_refresh
    real_entry_at = live._viewer_entry_at

    def committed(*args, **kwargs):
        answer = real_commit(*args, **kwargs)
        catalog.counting = True
        return answer

    def entry_at(key):
        if catalog.counting:
            reads_back.append(key)
        return real_entry_at(key)

    monkeypatch.setattr(live, "_commit_viewer_refresh", committed)
    monkeypatch.setattr(live, "_viewer_entry_at", entry_at)


@pytest.mark.parametrize("n", [2, 8])
def test_a_viewer_refresh_answer_reads_the_registry_a_bounded_number_of_times(svc, repos, live, monkeypatch, n):
    catalog = CountingCatalog()
    live._catalog = catalog
    reads_back: list = []
    pub = _artifact(svc, repos, mode="viewer", queries=_queries(n))
    _count_after_commit(live, monkeypatch, catalog, reads_back)

    out = live.refresh_viewer(pub, viewer=VIEWER)

    assert out["refreshed"] is True and sorted(out["results"]) == sorted(f"q{i}" for i in range(n))
    assert all(entry["rows"] == [[1]] for entry in out["results"].values())
    assert 1 <= catalog.reads <= 2
    assert reads_back == []


@pytest.mark.parametrize("failing", [False, True])
def test_the_answered_cadence_equals_next_allowed_at(svc, repos, live, runner, failing):
    pub = _artifact(svc, repos, mode="viewer", queries=_queries(3))
    if failing:
        runner.results["SELECT 1 AS n FROM orders"] = RuntimeError("warehouse down")

    out = live.refresh_viewer(pub, viewer=VIEWER)

    assert out["refreshed"] is True
    assert out["next_allowed_at"] == _iso(live.next_allowed_at(pub, VIEWER))
    assert (out["next_allowed_at"] is None) is failing


def test_a_throttled_answer_keeps_the_cadence_of_next_allowed_at(svc, repos, live):
    pub = _artifact(svc, repos, mode="viewer", queries=_queries(2))
    live.refresh_viewer(pub, viewer=VIEWER)

    out = live.refresh_viewer(pub, viewer=VIEWER)

    assert out["refreshed"] is False
    assert out["next_allowed_at"] == _iso(live.next_allowed_at(pub, VIEWER)) is not None


@pytest.mark.parametrize("failing", [False, True])
def test_manifest_for_checks_each_cached_entry_once(svc, repos, live, runner, monkeypatch, failing):
    pub = _artifact(svc, repos, mode="viewer", queries=_queries(3))
    if failing:
        runner.results["SELECT 2 AS n FROM orders"] = RuntimeError("warehouse down")
    live.refresh_viewer(pub, viewer=VIEWER)
    expected_next = _iso(live.next_allowed_at(pub, VIEWER))
    expected_can = live.can_refresh(pub, VIEWER)
    calls = {"_entitled": 0, "_viewer_cached": 0}
    for name in calls:
        real = getattr(live, name)

        def counted(*args, _real=real, _name=name, **kwargs):
            calls[_name] += 1
            return _real(*args, **kwargs)

        monkeypatch.setattr(live, name, counted)

    manifest = live.manifest_for(pub, viewer=VIEWER)

    assert calls == {"_entitled": 1, "_viewer_cached": 1}
    assert manifest["next_allowed_at"] == expected_next
    assert manifest["can_refresh"] is expected_can is failing
    assert [q["name"] for q in manifest["queries"]] == ["q0", "q1", "q2"]
