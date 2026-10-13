"""``pg_only``: a module marked with it is not collected for ``state_backend``'s DuckDB parameter."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.db_pg import conftest as db_pg_conftest


def _item(name, *, backend=None, pg_only=False):
    callspec = SimpleNamespace(params={"state_backend": backend} if backend else {})
    return SimpleNamespace(
        name=name,
        callspec=callspec if backend else None,
        get_closest_marker=lambda marker: object() if (pg_only and marker == "pg_only") else None,
    )


def _collect(items):
    deselected = []
    config = SimpleNamespace(hook=SimpleNamespace(pytest_deselected=lambda items: deselected.extend(items)))
    db_pg_conftest.pytest_collection_modifyitems(config, items)
    return [i.name for i in items], [i.name for i in deselected]


def test_the_duckdb_parameter_of_a_pg_only_module_is_dropped():
    items = [
        _item("a[duck]", backend="duckdb", pg_only=True),
        _item("a[pg]", backend="pg", pg_only=True),
    ]
    assert _collect(items) == (["a[pg]"], ["a[duck]"])


def test_a_module_without_the_marker_keeps_both_parameters():
    items = [_item("b[duck]", backend="duckdb"), _item("b[pg]", backend="pg")]
    assert _collect(items) == (["b[duck]", "b[pg]"], [])


def test_a_test_without_state_backend_is_never_dropped():
    items = [_item("c", pg_only=True)]
    assert _collect(items) == (["c"], [])
