"""The gate that decides whether a suggested question is worth offering.

A data package's ``example_questions`` are admin-authored and specific, which
is what makes them better than the categories they replaced and exactly what
makes them worse than nothing when the data behind them is gone. These pin the
three decisions that are easy to get backwards:

  * an unpinned table is not "unhealthy", it is "nothing to check";
  * an unreadable pinned source withholds its package's questions;
  * a failure to FIND OUT withholds nothing at all.

The last one is the subtle one. Fail-closed is right per row on the admin
dashboard, where the only cost is a green tick that stays grey. Here the cost
is every reader's suggestions disappearing because a vault call timed out, so
"could not determine" has to stay distinguishable from "determined: broken".
"""

from __future__ import annotations

import pytest

from app.web import router as web_router


class _Repo:
    def __init__(self, members, pinned):
        self._members, self._pinned = members, pinned

    def list_member_ids_bulk(self):
        return self._members

    def list_connection_ids_bulk(self):
        return self._pinned


@pytest.fixture
def gate(monkeypatch):
    """Drive `_chat_ready_packages` over fake repo maps."""

    def run(members, pinned, readable, *, readable_raises=False, repo_raises=False):
        import src.repositories as repos

        def _repo():
            if repo_raises:
                raise RuntimeError("registry unavailable")
            return _Repo(members, pinned)

        def _readable():
            if readable_raises:
                raise RuntimeError("vault unreachable")
            return set(readable)

        monkeypatch.setattr(repos, "data_packages_repo", _repo)
        monkeypatch.setattr(
            "app.services.admin_dashboard.readable_connection_ids", _readable
        )
        return web_router._chat_ready_packages()

    return run


def test_a_package_whose_pinned_sources_are_readable_is_ready(gate):
    assert gate({"p1": ["t1"]}, {"p1": ["c1"]}, {"c1"}) == {"p1"}


def test_a_package_with_an_unreadable_source_is_withheld(gate):
    assert gate({"p1": ["t1"]}, {"p1": ["c1"]}, set()) == set()


def test_one_bad_source_withholds_the_whole_package(gate):
    """Not "some of it works". A question is authored against the package, and
    nothing here knows which table it needs."""
    assert gate({"p1": ["t1", "t2"]}, {"p1": ["c1", "c2"]}, {"c1"}) == set()


def test_an_unpinned_table_does_not_block(gate):
    """A NULL ``connection_id`` is the internal / BigQuery / webhook case:
    local parquet or ambient auth, readable with no connection secret. The
    column arrived in v79 with no backfill, so reading "unknown" as "broken"
    would suppress those packages on every upgraded instance, forever."""
    assert gate({"p1": ["t1"]}, {}, set()) == {"p1"}


def test_a_package_holding_no_tables_is_not_ready(gate):
    """Authored, named, granted — and empty. It is a plan, not a dataset."""
    assert gate({"p1": []}, {}, {"c1"}) == set()


def test_a_package_absent_from_the_member_map_is_not_ready(gate):
    assert gate({}, {"p1": ["c1"]}, {"c1"}) == set()


def test_mixed_packages_are_gated_independently(gate):
    ready = gate(
        {"good": ["t1"], "bad": ["t2"], "unpinned": ["t3"]},
        {"good": ["c1"], "bad": ["c2"]},
        {"c1"},
    )
    assert ready == {"good", "unpinned"}


def test_a_vault_that_cannot_answer_withholds_NOTHING(gate):
    """The fail-open, and the reason it is not a fail-closed.

    A landing page that answers a registry blip by hiding every suggestion
    has turned a monitoring problem into a product one — and worse, tells
    admins by name that working sources "can't be read right now"."""
    assert gate({"p1": ["t1"]}, {"p1": ["c1"]}, set(), readable_raises=True) is None


def test_a_registry_that_cannot_answer_withholds_NOTHING(gate):
    assert gate({}, {}, set(), repo_raises=True) is None


def test_none_is_not_the_same_as_the_empty_set(gate):
    """Both are falsy, and the call sites branch on `is not None` for exactly
    this reason: an empty set gates everything out, None gates nothing."""
    determined_none_ready = gate({"p1": ["t1"]}, {"p1": ["c1"]}, set())
    could_not_tell = gate({"p1": ["t1"]}, {"p1": ["c1"]}, set(), readable_raises=True)
    assert determined_none_ready == set()
    assert could_not_tell is None
