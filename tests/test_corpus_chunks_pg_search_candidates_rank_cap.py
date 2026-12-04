"""Unit test for the ``search_candidates`` ranking-cap fix (TCRD-296 gap #69).

Live finding: on a 14.5M-chunk production table, a common single term
(``contract``, ~1.07M matches) made ``ORDER BY ts_rank_cd(...)`` heap-fetch
and re-tokenize every matching row before the outer ``LIMIT`` could drop
any of them — 395s for a 20-row result. The fix wraps the FTS predicate in
an inner subquery capped at ``rank_cap`` rows (a real optimization fence in
Postgres — a subquery ``LIMIT`` cannot be flattened into the outer query),
so only a bounded candidate set is ever ranked.

This test inspects the generated SQL text/params via a fake SQLAlchemy
engine — no real Postgres needed (that's what
``tests/db_pg/test_corpus_chunks_contract.py`` and the dedicated PG tests
in this file's sibling module are for). See
``CorpusChunksPgRepository.search_candidates``'s docstring for the full
design and trade-off.
"""

from __future__ import annotations

import logging

import pytest
import sqlalchemy as sa

from src.repositories.corpus_chunks_pg import (
    _RANK_CANDIDATE_FLOOR,
    _RANK_CANDIDATE_MULTIPLIER,
    _SELECT_CC_NO_EMBED,
    CorpusChunksPgRepository,
    PartialCandidates,
)
from tests.helpers.read_scope import collection_scope


class _FakeResult:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _FakeConn:
    def __init__(self, calls):
        self._calls = calls

    def execute(self, stmt, params=None):
        self._calls.append((str(stmt), dict(params or {})))
        return _FakeResult()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class _FakeEngine:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def connect(self):
        return _FakeConn(self.calls)


def _run(limit: int):
    engine = _FakeEngine()
    repo = CorpusChunksPgRepository(engine)
    repo.search_candidates(collection_scope(["col_1"]), "contract", limit=limit)
    calls = [c for c in engine.calls if "statement_timeout" not in c[0]]
    assert len(calls) == 1
    return calls[0]


def test_search_candidates_wraps_fts_predicate_in_a_capped_inner_subquery():
    sql, params = _run(limit=20)

    # The inner subquery carries the FTS predicate AND a LIMIT of its own —
    # the fence that bounds how many rows ever reach ts_rank_cd.
    inner_limit_pos = sql.find(":rank_cap")
    where_pos = sql.find("plainto_tsquery")
    rank_pos = sql.find("ts_rank_cd")
    assert -1 not in (inner_limit_pos, where_pos, rank_pos)
    # Order in the text: WHERE predicate, then the inner LIMIT :rank_cap,
    # then the ranking ORDER BY — i.e. ranking sees an already-capped set.
    assert where_pos < inner_limit_pos < rank_pos

    assert "rank_cap" in params
    assert params["limit"] == 20
    assert params["query"] == "contract"
    assert params["rs_readable"] == ["col_1"]


def test_rank_cap_is_always_at_least_the_result_limit():
    for limit in (1, 20, 5000, 25000):
        _, params = _run(limit=limit)
        assert params["rank_cap"] >= limit


def test_rank_cap_uses_the_documented_multiplier_and_floor():
    # Small limit: the floor dominates.
    _, params = _run(limit=20)
    assert params["rank_cap"] == _RANK_CANDIDATE_FLOOR
    assert params["rank_cap"] == max(20 * _RANK_CANDIDATE_MULTIPLIER, _RANK_CANDIDATE_FLOOR)

    # Large limit: the multiplier dominates.
    _, params = _run(limit=25000)
    assert params["rank_cap"] == 25000 * _RANK_CANDIDATE_MULTIPLIER
    assert params["rank_cap"] == max(25000 * _RANK_CANDIDATE_MULTIPLIER, _RANK_CANDIDATE_FLOOR)


# ---------------------------------------------------------------------------
# Stored tsvector (migration 0114_corpus_chunks_tsv): ranking reads the
# column, with a per-row fallback; the WHERE keeps the index expression.
# ---------------------------------------------------------------------------


def test_search_candidates_ranks_on_the_stored_tsvector_with_a_per_row_fallback():
    sql, _ = _run(limit=20)
    where = sql[sql.find("WHERE") : sql.find(":rank_cap")]
    ranked = sql[sql.find("ranked AS (") : sql.find("LIMIT :limit")]

    # The rank expression reads the stored column and falls back per row —
    # never re-tokenizes unconditionally.
    assert "ts_rank_cd(COALESCE(tsv, to_tsvector('simple', text))" in ranked
    # The WHERE stays on the EXPRESSION the 0101 GIN index is over (which a
    # NULL-tsv row still satisfies) — never on the column.
    assert "to_tsvector('simple', text) @@ plainto_tsquery('simple', :query)" in where
    assert "tsv @@" not in sql


def test_search_candidates_sorts_narrow_rows_and_fetches_columns_for_the_top_limit_only():
    """The candidate rows are matched (bounded by :rank_cap), ranked as
    ``(id, rank)`` pairs (bounded by :limit), and only THEN joined back to
    the table for their columns — sorting full text-bearing rows spilled to
    disk at the default work_mem. The returned SELECT list is the same
    column-pruned set as every other candidate fetch: ``tsv`` and ``rank``
    never reach the returned dicts."""
    sql, _ = _run(limit=20)
    matched = sql[sql.find("WITH matched AS (") : sql.find("ranked AS (")]
    ranked = sql[sql.find("ranked AS (") : sql.find(f"SELECT {_SELECT_CC_NO_EMBED}")]
    final = sql[sql.find(f"SELECT {_SELECT_CC_NO_EMBED}") :]

    assert "SELECT id, tsv, text FROM (SELECT * FROM corpus_chunks" in matched and "LIMIT :rank_cap" in matched
    assert (
        ranked.startswith("ranked AS (  SELECT id, ts_rank_cd(")
        and "FROM matched ORDER BY rank DESC, id LIMIT :limit" in ranked
    )
    assert "JOIN corpus_chunks cc ON cc.id = ranked.id" in final
    assert final.rstrip().endswith("ORDER BY ranked.rank DESC, ranked.id")
    assert "tsv" not in final and "text" not in final.replace("cc.text", "")


def _run_filename(limit: int):
    engine = _FakeEngine()
    repo = CorpusChunksPgRepository(engine)
    repo.search_by_filename(collection_scope(["col_1"]), ["quarterly", "report"], limit=limit)
    assert len(engine.calls) == 1
    return engine.calls[0]


def test_search_by_filename_scopes_both_sides_of_the_join_by_corpus():
    """The file table is filtered by the caller's collections BEFORE the
    ILIKE (so `idx_corpus_files_corpus_path`'s leading column can bound the
    pattern scan), and the chunk side keeps its own scope — fail-closed for
    a file whose row moved while its chunk rows did not."""
    sql, params = _run_filename(limit=20)
    assert sql.count("rs_i.corpus_id = ANY(:rs_readable)") == 2
    assert "FROM (SELECT * FROM corpus_files rs_i" in sql and "JOIN (SELECT * FROM corpus_chunks rs_i" in sql
    assert "cf.filename ILIKE :t0" in sql and "cf.filename ILIKE :t1" in sql
    assert sql.rstrip().endswith("LIMIT :limit")
    assert params == {"rs_readable": ["col_1"], "limit": 20, "t0": "%quarterly%", "t1": "%report%"}


class _PgError(Exception):
    def __init__(self, sqlstate):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


class _TopUpFailsConn(_FakeConn):
    def __init__(self, calls, sqlstate, all_terms_rows):
        super().__init__(calls)
        self._sqlstate = sqlstate
        self._all_terms_rows = all_terms_rows
        self.rollbacks = 0

    def execute(self, stmt, params=None):
        text = str(stmt)
        self._calls.append((text, dict(params or {})))
        if "t0" in (params or {}):
            raise sa.exc.OperationalError(text, params, _PgError(self._sqlstate))
        return _FakeResult(self._all_terms_rows)

    def rollback(self):
        self.rollbacks += 1


class _TopUpFailsEngine(_FakeEngine):
    def __init__(self, sqlstate, all_terms_rows=()):
        super().__init__()
        self.conn = _TopUpFailsConn(self.calls, sqlstate, all_terms_rows)

    def connect(self):
        return self.conn


@pytest.mark.parametrize("all_terms_rows", [[{"id": "c1"}], []], ids=["with-rows", "without-rows"])
def test_any_term_top_up_timeout_returns_the_all_terms_rows_marked_partial(caplog, all_terms_rows):
    engine = _TopUpFailsEngine("57014", all_terms_rows=all_terms_rows)
    repo = CorpusChunksPgRepository(engine)
    with caplog.at_level(logging.WARNING, logger="src.repositories.corpus_chunks_pg"):
        rows = repo.search_candidates(collection_scope(["col_1"]), "quarterly report", limit=20)
    assert isinstance(rows, PartialCandidates)
    assert [r["id"] for r in rows] == [r["id"] for r in all_terms_rows]
    assert engine.conn.rollbacks == 1
    assert any("any-term top-up timed out" in r.getMessage() for r in caplog.records)
    timeouts = [c[0] for c in engine.calls if "statement_timeout" in c[0]]
    assert len(timeouts) == 2 and timeouts[0] != timeouts[1]


def test_searches_that_finish_without_a_timeout_and_find_nothing_return_an_empty_result():
    repo = CorpusChunksPgRepository(_FakeEngine())
    rows = repo.search_candidates(collection_scope(["col_1"]), "quarterly report", limit=20)
    assert rows == [] and not isinstance(rows, PartialCandidates)


@pytest.mark.parametrize(
    ("sqlstate", "all_terms_rows"),
    [
        pytest.param("08006", [{"id": "c1"}], id="other-db-error-with-rows"),
        pytest.param("08006", [], id="other-db-error-without-rows"),
    ],
)
def test_any_term_top_up_error_other_than_a_timeout_propagates(sqlstate, all_terms_rows):
    repo = CorpusChunksPgRepository(_TopUpFailsEngine(sqlstate, all_terms_rows))
    with pytest.raises(sa.exc.OperationalError):
        repo.search_candidates(collection_scope(["col_1"]), "quarterly report", limit=20)


def test_any_term_top_up_drops_stop_words_and_is_skipped_when_only_stop_words_remain():
    engine = _FakeEngine()
    repo = CorpusChunksPgRepository(engine)
    repo.search_candidates(collection_scope(["col_1"]), "what is", limit=20)
    assert not any("t0" in c[1] for c in engine.calls)

    engine = _FakeEngine()
    repo = CorpusChunksPgRepository(engine)
    repo.search_candidates(collection_scope(["col_1"]), "what is the acl check", limit=20)
    top_up = [c[1] for c in engine.calls if "t0" in c[1]]
    assert len(top_up) == 1
    assert [top_up[0][k] for k in sorted(k for k in top_up[0] if k.startswith("t") and k[1:].isdigit())] == [
        "acl",
        "check",
    ]

    engine = _FakeEngine()
    CorpusChunksPgRepository(engine).search_candidates(collection_scope(["col_1"]), "how many", limit=20)
    assert [c[1]["t0"] for c in engine.calls if "t0" in c[1]] == ["many"]


_SIX = "alpha contract bravo agreement delta settlement"
_NINE = "quarterly finance budget vendor audit invoice ledger report indemnification"


@pytest.mark.parametrize(
    ("query", "cap", "expected"),
    [
        (_SIX, None, ["alpha", "contract", "bravo", "agreement", "delta", "settlement"]),
        (_SIX, 3, ["contract", "agreement", "settlement"]),
        (_SIX, 1, ["settlement"]),
        (_NINE, None, ["quarterly", "finance", "budget", "vendor", "audit", "invoice", "ledger", "report"]),
        (_NINE, 4, ["quarterly", "finance", "invoice", "indemnification"]),
    ],
)
def test_any_term_top_up_keeps_the_longest_terms_up_to_the_configured_cap(monkeypatch, query, cap, expected):
    from app import instance_config

    original = instance_config.get_value

    def configured(*path, **kwargs):
        if path == ("collections", "search_any_term_max_terms") and cap is not None:
            return cap
        return original(*path, **kwargs)

    monkeypatch.setattr(instance_config, "get_value", configured)
    engine = _FakeEngine()
    repo = CorpusChunksPgRepository(engine)
    repo.search_candidates(collection_scope(["col_1"]), query, limit=20)
    top_up = [c[1] for c in engine.calls if "t0" in c[1]]
    assert len(top_up) == 1
    assert [top_up[0][k] for k in sorted(k for k in top_up[0] if k.startswith("t") and k[1:].isdigit())] == expected
