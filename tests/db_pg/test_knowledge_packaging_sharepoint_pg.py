from __future__ import annotations

import re

import pytest
import sqlalchemy as sa


@pytest.fixture
def pg_state(pg_engine_at_head, tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("src.knowledge_packaging.sharepoint_excluded_now", lambda: True)
    from src import db_pg

    db_pg.dispose()
    try:
        yield db_pg.get_engine()
    finally:
        db_pg.dispose()


def _seed(files: list[tuple[str, int]]) -> str:
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    cid = file_corpora_repo().create(name="c", slug="c", description=None, created_by="u")
    for origin, chunks in files:
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename=f"{origin}.txt",
            sha256="s",
            file_type="txt",
            size_bytes=1,
            storage_path="/x",
            sp_origin=origin,
        )
        corpus_chunks_repo().add_many(
            [{"corpus_id": cid, "file_id": fid, "ordinal": i, "text": f"{origin} {i}"} for i in range(chunks)]
        )
    return cid


def _is_model_probe(statement: str) -> bool:
    text = statement.lstrip()
    bounded = "ORDER BY id LIMIT" in text and "ORDER BY id DESC LIMIT" in text
    return text.startswith("SELECT EXISTS") or (text.startswith("SELECT DISTINCT cardinality(") and bounded)


def _chunk_statements(engine) -> list[str]:
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if "corpus_chunks" in statement and not _is_model_probe(statement):
            seen.append(statement)

    sa.event.listen(engine, "before_cursor_execute", record)
    return seen


def test_a_corpus_of_only_sharepoint_files_is_packaged_empty_without_touching_its_chunks(pg_state):
    from src.knowledge_packaging import load_state, run_packaging_pass

    cid = _seed([("sharepoint", 3), ("sharepoint", 2)])
    statements = _chunk_statements(pg_state)

    summary = run_packaging_pass()

    assert summary["errors"] == [] and summary["built"] == [cid]
    assert statements == []
    assert load_state()[cid]["chunks"] == 0


def test_a_mixed_corpus_packages_only_the_chunks_of_files_outside_sharepoint(pg_state):
    from src.knowledge_packaging import load_state, run_packaging_pass

    cid = _seed([("sharepoint", 3), ("non_sharepoint", 2)])

    summary = run_packaging_pass()

    assert summary["errors"] == [] and summary["built"] == [cid]
    assert load_state()[cid]["chunks"] == 2


def test_a_corpus_whose_sharepoint_chunks_exceed_the_cap_still_packages_its_other_chunks(pg_state, monkeypatch):
    from src.knowledge_packaging import load_state, run_packaging_pass

    monkeypatch.setattr("src.knowledge_packaging.max_chunks", lambda: 3)
    cid = _seed([("sharepoint", 5), ("non_sharepoint", 2)])
    statements = _chunk_statements(pg_state)

    summary = run_packaging_pass()

    assert summary["errors"] == [] and summary["built"] == [cid]
    assert load_state()[cid]["chunks"] == 2
    assert statements and all("sp_origin <> 'sharepoint'" in s for s in statements)


def test_a_corpus_over_the_cap_is_withdrawn_after_counting_only_cap_plus_one_chunks(pg_state, monkeypatch):
    from src.knowledge_packaging import load_state, run_packaging_pass

    monkeypatch.setattr("src.knowledge_packaging.max_chunks", lambda: 3)
    cid = _seed([("sharepoint", 2), ("non_sharepoint", 6)])
    statements = _chunk_statements(pg_state)

    summary = run_packaging_pass()

    assert summary["errors"] == [] and summary["skipped_too_large"] == [cid]
    entry = load_state()[cid]
    assert entry["chunks_at_least"] == 4 and "chunks" not in entry
    assert len(statements) == 1
    count_sql = re.sub(r"%\(\w+\)s|:\w+", "?", statements[0])
    after_limit = re.split(r"\bLIMIT\b", count_sql, flags=re.IGNORECASE)[-1]
    assert re.search(r"COUNT\(\*\)\s+FROM\s*\(", count_sql, re.IGNORECASE)
    assert after_limit.count(")") > after_limit.count("(")
