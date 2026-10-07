from __future__ import annotations

import configparser
import dataclasses
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.remote import conftest as remote_conftest
from tests.remote._config import ENV_VOLUME, HEAVY_DISABLED_REASON, load_config

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLES_MODULE = remote_conftest.REMOTE_DIR / "test_content_tables.py"
CONFIG_MODULE = remote_conftest.REMOTE_DIR / "_config.py"
REMOTE_ENV = ("AGNES_RC_URL", "AGNES_RC_TOKEN", ENV_VOLUME)
HEAVY_NODES = {
    "test_content_chat.py::test_sized_upload_near_volume_target[heavy-csv]",
    "test_content_chat.py::test_sized_upload_near_volume_target[heavy-pdf]",
    "test_content_collections.py::test_bulk_documents_in_one_request[heavy]",
    "test_content_collections.py::test_bulk_zip_members[heavy]",
    "test_content_collections.py::test_bulk_delete_file_by_file_empties_the_collection[heavy]",
    "test_content_collections.py::test_sample_tables_load_with_expected_row_counts[heavy]",
    "test_content_collections.py::test_near_limit_file_is_processed[txt]",
    "test_content_collections.py::test_near_limit_file_is_processed[pdf]",
    "test_content_collections.py::test_near_limit_file_is_processed[png]",
    "test_content_collections.py::test_near_limit_file_is_processed[csv]",
    "test_content_tables.py::test_sample_tables_load_with_expected_rows[m]",
}
STANDARD_NODES = {
    "test_content_chat.py::test_sized_upload_near_volume_target[standard-csv]",
    "test_content_chat.py::test_sized_upload_near_volume_target[standard-pdf]",
    "test_content_collections.py::test_bulk_documents_in_one_request[standard]",
    "test_content_collections.py::test_bulk_zip_members[standard]",
    "test_content_collections.py::test_bulk_delete_file_by_file_empties_the_collection[standard]",
    "test_content_collections.py::test_sample_tables_load_with_expected_row_counts[standard]",
    "test_content_tables.py::test_sample_tables_load_with_expected_rows[xs]",
    "test_content_tables.py::test_sample_tables_load_with_expected_rows[s]",
}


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


def _selected(expression: str, volume: str | None = None) -> set[str]:
    env = {k: v for k, v in os.environ.items() if k not in REMOTE_ENV}
    if volume is not None:
        env[ENV_VOLUME] = volume
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", str(remote_conftest.REMOTE_DIR), "--collect-only", "-q", "-m", expression]
        + ["-p", "no:cacheprovider"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=50,
        check=False,
    )
    assert completed.returncode == 0, (
        f"collecting tests/remote failed:\n{completed.stdout[-2000:]}{completed.stderr[-2000:]}"
    )
    prefix = f"{remote_conftest.REMOTE_DIR.relative_to(REPO_ROOT).as_posix()}/"
    return {line.removeprefix(prefix) for line in completed.stdout.splitlines() if "::" in line}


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


def test_only_the_config_module_reads_the_volume():
    readers = sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in remote_conftest.REMOTE_DIR.rglob("*.py")
        if path != CONFIG_MODULE and ("AGNES_RC_VOLUME" in path.read_text() or "ENV_VOLUME" in path.read_text())
    )
    assert not readers, f"the volume must be read only through RemoteConfig, also read in {readers}"


def test_heavy_marker_selects_every_heavy_size_case():
    assert _selected("heavy") == HEAVY_NODES


def test_heavy_volume_does_not_grow_unmarked_cases():
    selected = _selected("remote and not heavy", volume="heavy")
    assert not selected & HEAVY_NODES
    assert STANDARD_NODES <= selected
