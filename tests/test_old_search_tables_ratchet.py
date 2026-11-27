from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALLOWLIST = Path(__file__).with_name("old_search_tables_files.json")
SCAN_DIRS = ("app", "cli", "services", "src", "connectors", "scripts")
OLD_TABLES = (
    "corpus_chunks",
    "corpus_chunk_vectors",
    "artifact_search_sections",
    "knowledge_repository_chunks",
    "knowledge_repository_chunk_vectors",
)
NAMES_AN_OLD_TABLE = re.compile(r"\b(?:" + "|".join(OLD_TABLES) + r")\b")


def files_naming_an_old_table() -> set[str]:
    found = subprocess.run(
        ["git", "grep", "-l", "-w", "-E", "|".join(OLD_TABLES), "--", *(f"{d}/**/*.py" for d in SCAN_DIRS)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    return set(found.stdout.split())


def allowed_files() -> set[str]:
    return set(json.loads(ALLOWLIST.read_text(encoding="utf-8"))["files"])


def test_no_new_file_names_an_old_search_table():
    new = files_naming_an_old_table() - allowed_files()
    assert not new, (
        "These files name an old search table (corpus_chunks, corpus_chunk_vectors, artifact_search_sections, "
        "knowledge_repository_chunks, knowledge_repository_chunk_vectors). New search code goes to "
        f"search_documents and search_vectors, never to the old path: {sorted(new)}"
    )


def test_the_allowlist_only_shrinks():
    stale = allowed_files() - files_naming_an_old_table()
    assert not stale, (
        f"These files no longer name an old search table; remove them from {ALLOWLIST.name}: {sorted(stale)}"
    )


def test_the_detector_sees_a_planted_table_name():
    for table in OLD_TABLES:
        assert NAMES_AN_OLD_TABLE.search(f"SELECT 1 FROM {table} WHERE x")
    assert not NAMES_AN_OLD_TABLE.search("corpus_chunks_extra and my_corpus_chunks")
