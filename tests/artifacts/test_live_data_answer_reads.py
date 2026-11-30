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
    def __init__(self) -> None:
        self.counting = False
        self.reads = 0

    def list_all(self):
        if self.counting:
            self.reads += 1
        return super().list_all()


def _queries(n: int) -> list[dict]:
    return [{"name": f"q{i}", "sql": f"SELECT {i} AS n FROM orders", "description": None} for i in range(n)]


@pytest.mark.parametrize("n", [2, 8])
def test_a_viewer_refresh_answer_reads_the_registry_a_bounded_number_of_times(svc, repos, live, monkeypatch, n):
    catalog = CountingCatalog()
    live._catalog = catalog
    pub = _artifact(svc, repos, mode="viewer", queries=_queries(n))
    real_commit = live._commit_viewer_refresh

    def committed(*args, **kwargs):
        answer = real_commit(*args, **kwargs)
        catalog.counting = True
        return answer

    monkeypatch.setattr(live, "_commit_viewer_refresh", committed)

    out = live.refresh_viewer(pub, viewer=VIEWER)

    assert out["refreshed"] is True and sorted(out["results"]) == sorted(f"q{i}" for i in range(n))
    assert all(entry["rows"] == [[1]] for entry in out["results"].values())
    assert 1 <= catalog.reads <= 2


@pytest.mark.parametrize("failing", [False, True])
def test_manifest_for_answers_the_cadence_next_allowed_at_and_can_refresh_answer(svc, repos, live, runner, failing):
    pub = _artifact(svc, repos, mode="viewer", queries=_queries(3))
    if failing:
        runner.results["SELECT 2 AS n FROM orders"] = RuntimeError("warehouse down")
    live.refresh_viewer(pub, viewer=VIEWER)

    manifest = live.manifest_for(pub, viewer=VIEWER)

    assert manifest["next_allowed_at"] == _iso(live.next_allowed_at(pub, VIEWER))
    assert manifest["can_refresh"] is live.can_refresh(pub, VIEWER) is failing
    assert [q["name"] for q in manifest["queries"]] == ["q0", "q1", "q2"]
