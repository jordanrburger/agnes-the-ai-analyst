from __future__ import annotations

import configparser
import dataclasses
from pathlib import Path

import pytest

from tests.remote import conftest as remote_conftest
from tests.remote._config import ENV_VOLUME, HEAVY_DISABLED_REASON, load_config

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLES_MODULE = remote_conftest.REMOTE_DIR / "test_content_tables.py"


class FakeItem:
    def __init__(self, markers: set[str]) -> None:
        self.path = TABLES_MODULE
        self.nodeid = "tests/remote/test_content_tables.py::test_fake"
        self.markers = markers
        self.added: list[pytest.MarkDecorator] = []

    def get_closest_marker(self, name: str) -> str | None:
        return name if name in self.markers else None

    def add_marker(self, marker: pytest.MarkDecorator) -> None:
        self.added.append(marker)


def _skip_reasons(item: FakeItem) -> list[str]:
    return [m.kwargs.get("reason") for m in item.added if m.name == "skip"]


def _collect(monkeypatch, volume: str, items: list[FakeItem]) -> None:
    cfg = dataclasses.replace(load_config(), base_url="https://rc.example.com", admin_token="token", volume=volume)
    monkeypatch.setattr(remote_conftest, "get_config", lambda: cfg)
    remote_conftest.pytest_collection_modifyitems(None, items)


def test_heavy_marker_is_registered():
    parser = configparser.ConfigParser()
    parser.read(REPO_ROOT / "pytest.ini")
    names = [line.split(":", 1)[0].strip() for line in parser["pytest"]["markers"].strip().splitlines()]
    assert "heavy" in names


def test_volume_defaults_to_standard(monkeypatch):
    monkeypatch.delenv(ENV_VOLUME, raising=False)
    cfg = load_config()
    assert cfg.volume == "standard"
    assert not cfg.heavy


def test_heavy_volume_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv(ENV_VOLUME, "heavy")
    assert load_config().heavy


def test_unknown_volume_is_refused(monkeypatch):
    monkeypatch.setenv(ENV_VOLUME, "huge")
    with pytest.raises(ValueError, match=ENV_VOLUME):
        load_config()


def test_heavy_tests_are_skipped_at_standard_volume(monkeypatch):
    heavy, plain = FakeItem({"heavy"}), FakeItem(set())
    _collect(monkeypatch, "standard", [heavy, plain])
    assert _skip_reasons(heavy) == [HEAVY_DISABLED_REASON]
    assert _skip_reasons(plain) == []


def test_heavy_tests_run_at_heavy_volume(monkeypatch):
    heavy = FakeItem({"heavy"})
    _collect(monkeypatch, "heavy", [heavy])
    assert _skip_reasons(heavy) == []
