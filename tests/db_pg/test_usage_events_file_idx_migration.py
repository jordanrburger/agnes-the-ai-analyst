from __future__ import annotations

import importlib
import logging

import pytest


class _Bind:
    def __init__(self, large: bool) -> None:
        self.large = large

    def execute(self, stmt, *args, **kwargs):
        return self

    def scalar(self) -> bool:
        return self.large


class _Op:
    def __init__(self, large: bool) -> None:
        self._bind = _Bind(large)
        self.created: list[tuple] = []

    def get_bind(self) -> _Bind:
        return self._bind

    def create_index(self, name, table_name, columns, **kwargs) -> None:
        self.created.append((name, table_name, tuple(columns)))


@pytest.fixture
def migration():
    return importlib.import_module("migrations.versions.0382_usage_events_file_idx")


def test_builds_the_index_in_place_up_to_the_threshold(migration, monkeypatch):
    fake = _Op(False)
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    assert fake.created == [(migration.INDEX_NAME, "usage_events", ("session_file",))]


def test_skips_the_build_above_the_threshold_and_names_the_statement(migration, monkeypatch, caplog):
    fake = _Op(True)
    monkeypatch.setattr(migration, "op", fake)
    with caplog.at_level(logging.WARNING):
        migration.upgrade()
    assert fake.created == []
    assert migration._CONCURRENT_BUILD_SQL in caplog.text
