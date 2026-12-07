from __future__ import annotations

import ast
import re
from pathlib import Path

import src.models  # noqa: F401
from src.brain_testing.tagged_tables import GATED_TABLES, SHADOWED_TABLES, TAGGED_TABLES
from src.db_pg import Base

ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIRS = ("src", "app", "services", "connectors", "cli")
DUCKDB_ONLY = {"app/chat/persistence.py", "src/db.py"}


def _alternation(tables) -> str:
    return "|".join(sorted(tables, key=len, reverse=True))


_READ = re.compile(rf"(?<!DELETE )\b(FROM|JOIN)\s+({_alternation(GATED_TABLES)})\b", re.I)
_SHADOWED = re.compile(rf"(?<!DELETE )\b(FROM|JOIN)\s+({_alternation(SHADOWED_TABLES)})\b", re.I)
_SHADOW_GATE = re.compile(rf"shadow_of|visible_sql\([^)]*\b({_alternation(SHADOWED_TABLES)})\b")
_INSERT = re.compile(rf"\bINSERT\s+INTO\s+({_alternation(TAGGED_TABLES)})\b", re.I)


def _sql_literals():
    for directory in SOURCE_DIRS:
        for path in sorted((ROOT / directory).rglob("*.py")):
            if str(path.relative_to(ROOT)) in DUCKDB_ONLY:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            skipped = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr) for part in node.values}
            skipped |= {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
            for node in ast.walk(tree):
                if id(node) in skipped:
                    continue
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    text = node.value
                elif isinstance(node, ast.JoinedStr):
                    text = "".join(
                        part.value if isinstance(part, ast.Constant) else "{" + ast.unparse(part.value) + "}"
                        for part in node.values
                    )
                else:
                    continue
                yield f"{path.relative_to(ROOT)}:{node.lineno}", text


def test_tagged_tables_are_the_tables_with_the_tag():
    tagged = {table.name for table in Base.metadata.tables.values() if "test_run_id" in table.c}
    assert tagged == set(TAGGED_TABLES)
    assert len(TAGGED_TABLES) == len(set(TAGGED_TABLES))


def test_raw_sql_reading_a_brain_table_skips_hidden_test_data():
    ungated = [
        site
        for site, text in _sql_literals()
        if _READ.search(text) and "test_run_id" not in text and "visible_sql(" not in text
    ]
    assert ungated == [], (
        "Raw SQL that reads a Brain table must skip hidden test data: put visible_sql(alias) in the same "
        "literal and run it with with_run(params) (src/brain_testing/visibility.py).\n" + "\n".join(ungated)
    )


def test_raw_sql_reading_a_shadowed_table_reads_the_runs_copy():
    unshadowed = [site for site, text in _sql_literals() if _SHADOWED.search(text) and not _SHADOW_GATE.search(text)]
    assert unshadowed == [], (
        "Raw SQL that reads a table a run may shadow must read the run's copy in place of the real row: "
        "pass the table to visible_sql(alias, table) (src/brain_testing/visibility.py).\n" + "\n".join(unshadowed)
    )


def test_raw_inserts_into_a_tagged_table_stamp_the_run():
    unstamped = [site for site, text in _sql_literals() if _INSERT.search(text) and "test_run_id" not in text]
    assert unstamped == [], (
        "A raw INSERT into a tagged table must write test_run_id from stamp_value() "
        "(src/brain_testing/context.py), or a run's hidden test data would look real.\n" + "\n".join(unstamped)
    )


def test_cleanup_deletes_children_before_their_parents():
    position = {table: index for index, table in enumerate(TAGGED_TABLES)}
    late = [
        f"{table} -> {key.column.table.name}"
        for table in TAGGED_TABLES
        for key in Base.metadata.tables[table].foreign_keys
        if key.column.table.name != table and position.get(key.column.table.name, len(position)) < position[table]
    ]
    assert late == []
