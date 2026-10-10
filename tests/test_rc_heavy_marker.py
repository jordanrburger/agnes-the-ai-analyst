from __future__ import annotations

import configparser
import os
import subprocess
import sys
from pathlib import Path


from tests.remote import conftest as remote_conftest
from tests.remote._config import ENV_VOLUME

REPO_ROOT = Path(__file__).resolve().parents[1]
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


def test_heavy_marker_is_registered():
    parser = configparser.ConfigParser()
    parser.read(REPO_ROOT / "pytest.ini")
    names = [line.split(":", 1)[0].strip() for line in parser["pytest"]["markers"].strip().splitlines()]
    assert "heavy" in names


def test_heavy_marker_selects_every_heavy_size_case():
    assert _selected("heavy") == HEAVY_NODES


def test_heavy_volume_does_not_grow_unmarked_cases():
    selected = _selected("remote and not heavy", volume="heavy")
    assert not selected & HEAVY_NODES
    assert STANDARD_NODES <= selected
