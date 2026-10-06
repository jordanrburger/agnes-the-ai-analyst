from __future__ import annotations

import configparser
import dataclasses
import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from tests.remote import _sadpath as sadpath
from tests.remote import conftest as remote_conftest
from tests.remote._config import (
    DISPOSABLE_DISABLED_REASON,
    ENV_DISPOSABLE,
    ENV_SADPATH,
    SADPATH_DISABLED_REASON,
    load_config,
)
from tests.remote._seed import SeedError

REPO_ROOT = Path(__file__).resolve().parents[1]
REMOTE_DIR = remote_conftest.REMOTE_DIR
CONFIG_MODULE = REMOTE_DIR / "_config.py"
SADPATH_MODULES = sorted(p.name for p in REMOTE_DIR.glob("test_sadpath_*.py"))
REMOTE_ENV = ("AGNES_RC_URL", "AGNES_RC_TOKEN", ENV_SADPATH, ENV_DISPOSABLE)
DISPOSABLE_NODES = {
    "test_sadpath_store.py::test_bundle_round_trip_keeps_title_tagline_and_privacy",
    "test_sadpath_store.py::test_bundle_import_is_atomic_when_one_entry_fails",
}


class FakeItem:
    def __init__(self, markers: set[str]) -> None:
        self.path = REMOTE_DIR / "test_sadpath_store.py"
        self.nodeid = "tests/remote/test_sadpath_store.py::test_fake"
        self.markers = markers
        self.added: list[pytest.MarkDecorator] = []

    def get_closest_marker(self, name: str) -> str | None:
        return name if name in self.markers else None

    def add_marker(self, marker: pytest.MarkDecorator) -> None:
        self.added.append(marker)


def _skip_reasons(item: FakeItem) -> list[str]:
    return [m.kwargs.get("reason") for m in item.added if m.name == "skip"]


def _collect(monkeypatch, items: list[FakeItem], **flags: bool) -> None:
    cfg = dataclasses.replace(load_config(), base_url="https://rc.example.com", admin_token="token", **flags)
    monkeypatch.setattr(remote_conftest, "get_config", lambda: cfg)
    remote_conftest.pytest_collection_modifyitems(None, items)


def _selected(expression: str, *paths: str) -> set[str]:
    env = {k: v for k, v in os.environ.items() if k not in REMOTE_ENV}
    targets = [str(REMOTE_DIR / p) for p in paths] or [str(REMOTE_DIR)]
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", *targets, "--collect-only", "-q", "-m", expression, "-p", "no:cacheprovider"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=50,
        check=False,
    )
    assert completed.returncode in (0, 5), f"collecting failed:\n{completed.stdout[-2000:]}{completed.stderr[-2000:]}"
    prefix = f"{REMOTE_DIR.relative_to(REPO_ROOT).as_posix()}/"
    return {line.removeprefix(prefix) for line in completed.stdout.splitlines() if "::" in line}


@pytest.mark.parametrize("marker", ["sadpath", "disposable"])
def test_marker_is_registered(marker):
    parser = configparser.ConfigParser()
    parser.read(REPO_ROOT / "pytest.ini")
    names = [line.split(":", 1)[0].strip() for line in parser["pytest"]["markers"].strip().splitlines()]
    assert marker in names


def test_flags_default_off(monkeypatch):
    monkeypatch.delenv(ENV_SADPATH, raising=False)
    monkeypatch.delenv(ENV_DISPOSABLE, raising=False)
    cfg = load_config()
    assert not cfg.sadpath_enabled
    assert not cfg.disposable


def test_flags_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv(ENV_SADPATH, "1")
    monkeypatch.setenv(ENV_DISPOSABLE, "1")
    cfg = load_config()
    assert cfg.sadpath_enabled
    assert cfg.disposable


def test_marked_tests_are_skipped_by_default(monkeypatch):
    hypothesis, disposable, plain = FakeItem({"sadpath"}), FakeItem({"sadpath", "disposable"}), FakeItem(set())
    _collect(monkeypatch, [hypothesis, disposable, plain], sadpath_enabled=False, disposable=False)
    assert _skip_reasons(hypothesis) == [SADPATH_DISABLED_REASON]
    assert _skip_reasons(disposable) == [SADPATH_DISABLED_REASON, DISPOSABLE_DISABLED_REASON]
    assert _skip_reasons(plain) == []


def test_sadpath_run_still_needs_the_disposable_flag(monkeypatch):
    hypothesis, disposable = FakeItem({"sadpath"}), FakeItem({"sadpath", "disposable"})
    _collect(monkeypatch, [hypothesis, disposable], sadpath_enabled=True, disposable=False)
    assert _skip_reasons(hypothesis) == []
    assert _skip_reasons(disposable) == [DISPOSABLE_DISABLED_REASON]


def test_both_flags_run_everything(monkeypatch):
    disposable = FakeItem({"sadpath", "disposable"})
    _collect(monkeypatch, [disposable], sadpath_enabled=True, disposable=True)
    assert _skip_reasons(disposable) == []


def test_only_the_config_module_reads_the_flags():
    readers = sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in REMOTE_DIR.rglob("*.py")
        if path != CONFIG_MODULE and any(name in path.read_text() for name in (ENV_SADPATH, ENV_DISPOSABLE))
    )
    assert not readers, f"the sad-path flags must be read only through RemoteConfig, also read in {readers}"


def test_every_sadpath_module_test_is_marked():
    assert SADPATH_MODULES
    assert _selected("not sadpath", *SADPATH_MODULES) == set()


def test_disposable_marker_selects_the_store_imports():
    assert _selected("disposable") == DISPOSABLE_NODES


def test_no_known_issue_points_at_an_unconfirmed_hypothesis():
    unconfirmed = {node.partition("[")[0] for node in _selected("sadpath")}
    stale = sorted(n for n in remote_conftest.load_known_issues() if n.partition("[")[0] in unconfirmed)
    assert not stale, f"a confirmed hypothesis drops its sadpath marker when it gets a known_issues entry: {stale}"


ROWS = [
    {"id": "collection_c1_orders_aaaa1111", "bucket": "c1"},
    {"id": "collection_c1_moved_bbbb2222", "bucket": "c2"},
    {"id": "collection_c3_report_cccc3333", "bucket": "c1"},
    {"id": "collection_c10_other_dddd4444", "bucket": "c10"},
    {"id": "sales", "bucket": "in.c-main"},
    {"bucket": "c1"},
]


def test_collection_table_ids_match_bucket_or_derived_prefix():
    assert sadpath.collection_table_ids(ROWS, ["c1"]) == [
        "collection_c1_moved_bbbb2222",
        "collection_c1_orders_aaaa1111",
        "collection_c3_report_cccc3333",
    ]


def test_collection_table_ids_touch_nothing_without_owners():
    assert sadpath.collection_table_ids(ROWS, []) == []
    assert sadpath.collection_table_ids(ROWS, [""]) == []


class _RegistryClient:
    def __init__(self, rows: list[dict], job_status: int = 202, purges: bool = True) -> None:
        self.rows = rows
        self.job_status = job_status
        self.purges = purges
        self.jobs: list[dict] = []

    def get(self, path: str) -> httpx.Response:
        assert path == sadpath.REGISTRY_PATH
        return httpx.Response(200, json={"tables": self.rows}, request=httpx.Request("GET", f"https://rc.test{path}"))

    def post(self, path: str, json: dict) -> httpx.Response:
        assert path == sadpath.JOBS_PATH
        self.jobs.append(json)
        if self.job_status == 202 and self.purges:
            corpus_id = json["payload"]["corpus_id"]
            self.rows = [t for t in self.rows if t.get("bucket") != corpus_id]
        return httpx.Response(self.job_status, json={}, request=httpx.Request("POST", f"https://rc.test{path}"))


class _Seeder:
    def __init__(self) -> None:
        self.cleanups: list = []

    def register_cleanup(self, label: str, action) -> None:
        self.cleanups.append((label, action))


def _fast_config(monkeypatch) -> None:
    cfg = dataclasses.replace(load_config(), view_wait_s=0.0, poll_interval_s=0.0)
    monkeypatch.setattr(sadpath, "get_config", lambda: cfg)


def test_track_tables_purges_only_the_collections_tables(monkeypatch):
    _fast_config(monkeypatch)
    admin, seeder = _RegistryClient(list(ROWS)), _Seeder()
    sadpath.track_tables(admin, seeder, "c1", "c2")
    assert len(seeder.cleanups) == 1
    seeder.cleanups[0][1]()
    assert admin.jobs == [
        {"kind": sadpath.PURGE_JOB_KIND, "payload": {"corpus_id": "c1"}},
        {"kind": sadpath.PURGE_JOB_KIND, "payload": {"corpus_id": "c2"}},
    ]
    assert [t.get("id") for t in admin.rows] == ["collection_c10_other_dddd4444", "sales"]


def test_track_tables_does_nothing_when_no_table_is_left(monkeypatch):
    _fast_config(monkeypatch)
    admin, seeder = _RegistryClient([{"id": "sales", "bucket": "in.c-main"}]), _Seeder()
    sadpath.track_tables(admin, seeder, "c10")
    seeder.cleanups[0][1]()
    assert admin.jobs == []


def test_track_tables_never_purges_a_collection_it_did_not_create(monkeypatch):
    _fast_config(monkeypatch)
    admin, seeder = _RegistryClient(list(ROWS)), _Seeder()
    sadpath.track_tables(admin, seeder, "c3")
    with pytest.raises(SeedError, match="collection_c3_report_cccc3333: registered under 'c1'"):
        seeder.cleanups[0][1]()
    assert admin.jobs == []


def test_track_tables_reports_a_refused_purge_job(monkeypatch):
    _fast_config(monkeypatch)
    admin, seeder = _RegistryClient(list(ROWS), job_status=400), _Seeder()
    sadpath.track_tables(admin, seeder, "c10")
    with pytest.raises(SeedError, match="collections-purge c10"):
        seeder.cleanups[0][1]()


def test_track_tables_reports_a_table_the_purge_left(monkeypatch):
    _fast_config(monkeypatch)
    admin, seeder = _RegistryClient(list(ROWS), purges=False), _Seeder()
    sadpath.track_tables(admin, seeder, "c10")
    with pytest.raises(SeedError, match="collection_c10_other_dddd4444"):
        seeder.cleanups[0][1]()
