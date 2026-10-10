"""Guard tests for docs/runbooks/wal-recovery.md.

Every code path, log string, file name, and Python symbol cited in the
runbook is verified to exist in the real codebase here.  A failing test
means the runbook references something that has been renamed or removed.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _runbook_text() -> str:
    return (REPO_ROOT / "docs" / "runbooks" / "wal-recovery.md").read_text()


def _db_source() -> str:
    return (REPO_ROOT / "src" / "db.py").read_text()


# ---------------------------------------------------------------------------
# File-existence guards
# ---------------------------------------------------------------------------


def test_wal_recovery_test_file_exists():
    assert (REPO_ROOT / "tests" / "test_db_wal_recovery.py").is_file()


def test_state_dir_doc_exists():
    assert (REPO_ROOT / "docs" / "state-dir.md").is_file()


# ---------------------------------------------------------------------------
# Runbook cites real Python functions
# ---------------------------------------------------------------------------


def _defined_names_in_db_py() -> set[str]:
    """Return the set of all top-level function / class names defined in db.py."""
    tree = ast.parse(_db_source())
    return {
        node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("_try_open_system_db", id="try_open_system_db"),
        pytest.param("_salvage_discard_wal", id="salvage_discard_wal"),
        pytest.param("_move_to_broken", id="move_to_broken"),
        pytest.param("refresh_rolling_snapshot", id="refresh_rolling_snapshot"),
        pytest.param("_peek_schema_version", id="peek_schema_version"),
        pytest.param("_ensure_schema", id="ensure_schema"),
        pytest.param("get_schema_version", id="get_schema_version"),
    ],
)
def test_runbook_cites_a_function_db_py_defines(name):
    assert name in _defined_names_in_db_py()


# ---------------------------------------------------------------------------
# SCHEMA_VERSION constant exists and is an integer
# ---------------------------------------------------------------------------


def test_schema_version_is_int():
    # Parse without executing by searching the source text
    m = re.search(r"^SCHEMA_VERSION\s*=\s*(\d+)", _db_source(), re.MULTILINE)
    assert m is not None, "SCHEMA_VERSION constant not found in src/db.py"
    assert int(m.group(1)) > 0


# Every shape a schema-version literal actually takes in the runbook prose
# (as opposed to a dynamic `{SCHEMA_VERSION}` f-string placeholder, or a
# template variable like `v<N>`, neither of which names a concrete version
# and so cannot go stale). Anchored narrowly so this does not also match
# unrelated numbers — line numbers in the cross-reference table, issue
# numbers, etc.
_SCHEMA_VERSION_LITERAL_PATTERNS = [
    r"SCHEMA_VERSION\s*=\s*(\d+)",  # "land at `SCHEMA_VERSION=115`."
    r"currently\s*`(\d+)`",  # "running binary's `SCHEMA_VERSION` (currently `115`, ...)"
    r"schema_version:\s*(\d+)",  # "# Expected: schema_version: 115"
    r'"current":\s*(\d+)',  # health-endpoint sample: {"current": 115, ...}
    r'"expected":\s*(\d+)',  # health-endpoint sample: {..., "expected": 115, ...}
]


def test_runbook_schema_version_matches_source():
    """Every schema-version literal the runbook writes out must match
    src/db.py's SCHEMA_VERSION — not merely "the right value appears
    somewhere in the file". A single stale occurrence (e.g. the runbook's
    other three sections bumped but the §6 health-endpoint sample left
    behind) must fail this test, not slip through because a different line
    still has the current value.
    """
    src_m = re.search(r"^SCHEMA_VERSION\s*=\s*(\d+)", _db_source(), re.MULTILINE)
    assert src_m, "SCHEMA_VERSION not found in src/db.py"
    src_ver = int(src_m.group(1))

    rb = _runbook_text()
    found_any = False
    stale: list[str] = []
    for pattern in _SCHEMA_VERSION_LITERAL_PATTERNS:
        for m in re.finditer(pattern, rb):
            found_any = True
            value = int(m.group(1))
            if value != src_ver:
                line_no = rb.count("\n", 0, m.start()) + 1
                stale.append(f"line {line_no}: {m.group(0)!r} (expected {src_ver})")

    assert found_any, (
        f"Runbook does not mention SCHEMA_VERSION={src_ver} in any of its usual forms; "
        "update docs/runbooks/wal-recovery.md to match src/db.py"
    )
    assert not stale, (
        "Runbook has schema-version literal(s) that disagree with src/db.py's "
        f"SCHEMA_VERSION={src_ver} — update docs/runbooks/wal-recovery.md:\n" + "\n".join(stale)
    )


@pytest.mark.parametrize(
    "literal",
    [
        pytest.param("Failure while replaying WAL", id="log_failure_while_replaying_wal"),
        pytest.param("ReplayAlter", id="log_replay_alter"),
        pytest.param("GetDefaultDatabase", id="log_get_default_database"),
        pytest.param("auto-restoring from pre-migrate", id="log_auto_restoring_from_pre_migrate"),
        pytest.param("REFUSING auto-recovery", id="log_refusing_auto_recovery"),
        pytest.param("discarded the unreplayable WAL", id="log_discarded_wal_message"),
        pytest.param("WAL salvage: could not move WAL aside", id="log_wal_salvage_could_not_move"),
        pytest.param(".broken.", id="broken_file_pattern"),
        pytest.param(".wal.discarded.", id="wal_discarded_pattern"),
        pytest.param("system.duckdb.pre-migrate", id="pre_migrate_snapshot_name"),
        pytest.param("system.duckdb.rolling-snapshot", id="rolling_snapshot_dirname"),
        pytest.param("version INTEGER", id="schema_version_table_has_version_column"),
        pytest.param("applied_at TIMESTAMP", id="schema_version_table_has_applied_at_column"),
    ],
)
def test_runbook_cites_a_literal_db_py_contains(literal):
    assert literal in _db_source()
