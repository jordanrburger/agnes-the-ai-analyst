"""One cold Facts key must cost ONE graph query, not one per open tab.

Moving the Facts section behind a fragment (#2433) means every page load
issues its own request for it. Before the single-flight guard, concurrent
requests sharing a cache key all observed the same miss and all ran the
multi-second `collection_graph_summary` query, each holding its own pooled
Postgres connection — the pile-up the lazy split existed to remove.
"""

from __future__ import annotations

import threading
import time

import pytest

from app.web import library_state
from types import SimpleNamespace

_SCOPE = SimpleNamespace(cache_key=(), sp_enforced=False, source_anchors_exist=False, results_cacheable=True)


class _SlowFactsRepo:
    """Counts calls and takes long enough that peers genuinely overlap."""

    def __init__(self, delay: float = 0.25) -> None:
        self.calls = 0
        self._delay = delay
        self._lock = threading.Lock()

    def corpus_graph_version(self, _corpus_id: str) -> int:
        return 1

    def collection_graph_summary(self, _user, _corpus_id, *, limit, offset):
        with self._lock:
            self.calls += 1
        time.sleep(self._delay)
        return {"facts": [], "total": 0, "limit": limit, "offset": offset}


class _FailingFactsRepo(_SlowFactsRepo):
    def collection_graph_summary(self, _user, _corpus_id, *, limit, offset):
        with self._lock:
            self.calls += 1
        time.sleep(self._delay)
        raise RuntimeError("graph unavailable")


@pytest.fixture(autouse=True)
def _clear_cache():
    with library_state.facts_summary_cache_lock:
        library_state.facts_summary_cache.clear()
        library_state.facts_summary_inflight.clear()
    yield
    with library_state.facts_summary_cache_lock:
        library_state.facts_summary_cache.clear()
        library_state.facts_summary_inflight.clear()


def _hammer(repo, *, threads: int = 6, user=None):
    user = user or {"id": "u1"}
    results: list = []
    errors: list = []

    def go():
        try:
            results.append(library_state.cached_collection_facts_summary(repo, user, _SCOPE, "c1", limit=20, offset=0))
        except Exception as e:  # noqa: BLE001 - recorded for the assertions
            errors.append(e)

    ts = [threading.Thread(target=go) for _ in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in ts), "a caller never returned — the guard must not deadlock"
    return results, errors


def test_concurrent_cold_callers_run_the_query_once():
    repo = _SlowFactsRepo()
    results, errors = _hammer(repo)
    assert not errors
    assert len(results) == 6
    assert repo.calls == 1, f"expected one query for one cold key, got {repo.calls}"
    # Every peer got the leader's answer, not a placeholder.
    assert all(r == results[0] for r in results)


def test_a_failing_leader_does_not_cache_the_error_or_strand_peers():
    """A failure must wake the waiters and leave the key computable again."""
    repo = _FailingFactsRepo()
    results, errors = _hammer(repo, threads=3)
    assert not results
    assert len(errors) == 3, "every caller must see the failure, not hang"
    assert all(isinstance(e, RuntimeError) for e in errors)
    # Nothing was cached, and no in-flight marker was left behind to block
    # the next attempt.
    with library_state.facts_summary_cache_lock:
        assert library_state.facts_summary_cache == {}
        assert library_state.facts_summary_inflight == {}

    ok = _SlowFactsRepo(delay=0.01)
    library_state.cached_collection_facts_summary(ok, {"id": "u1"}, _SCOPE, "c1", limit=20, offset=0)
    assert ok.calls == 1, "the key must still be computable after a failure"


def test_different_callers_do_not_share_a_flight():
    """The key includes the caller: two users must not reuse one result, or a
    grant difference would leak across them."""
    repo = _SlowFactsRepo(delay=0.05)
    a, _ = _hammer(repo, threads=2, user={"id": "alice"})
    b, _ = _hammer(repo, threads=2, user={"id": "bob"})
    assert a and b
    assert repo.calls == 2, f"one query per caller, got {repo.calls}"


def test_one_caller_on_two_credential_surfaces_does_not_share_a_result():
    repo = _SlowFactsRepo(delay=0.01)
    library_state.cached_collection_facts_summary(
        repo, {"id": "admin", "credential_surface": "all"}, _SCOPE, "c1", limit=20, offset=0
    )
    library_state.cached_collection_facts_summary(
        repo, {"id": "admin", "credential_surface": "stack"}, _SCOPE, "c1", limit=20, offset=0
    )
    assert repo.calls == 2
