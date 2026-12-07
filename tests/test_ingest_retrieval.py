"""Tests for src.ingest.retrieval.search — hybrid + fail-closed RBAC scoping."""

from __future__ import annotations

import pytest

from tests.helpers.read_scope import collection_scope


def _seed(slug: str, chunks: list[dict]) -> str:
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    cid = file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="u")
    fid = corpus_files_repo().add(
        corpus_id=cid,
        filename=f"{slug}.txt",
        sha256="s",
        file_type="txt",
        size_bytes=1,
        storage_path="/x",
    )
    rows = [{"corpus_id": cid, "file_id": fid, **c} for c in chunks]
    corpus_chunks_repo().add_many(rows)
    return cid


def test_search_fail_closed_on_empty_inputs(e2e_env):
    from src.ingest.retrieval import search

    assert search(collection_scope([]), "anything") == []
    cid = _seed("rs-empty", [{"ordinal": 0, "text": "hello world"}])
    assert search(collection_scope([cid]), "   ") == []


def test_search_lexical_ranks_matches(e2e_env):
    from src.ingest.retrieval import search

    cid = _seed(
        "rs-lex",
        [
            {"ordinal": 0, "text": "the quick brown fox jumps over"},
            {"ordinal": 1, "text": "completely unrelated weather report"},
        ],
    )
    res = search(collection_scope([cid]), "brown fox")
    assert res
    assert res[0]["text"].startswith("the quick brown fox")
    assert res[0]["filename"] == "rs-lex.txt"
    assert res[0]["score"] > 0
    assert res[0]["chunk_id"]


def test_search_is_rbac_scoped_to_listed_corpora(e2e_env):
    from src.ingest.retrieval import search

    cid_a = _seed("rs-a", [{"ordinal": 0, "text": "shared keyword apple"}])
    _seed("rs-b", [{"ordinal": 0, "text": "shared keyword apple"}])
    # Only corpus A is granted → corpus B must never appear (fail-closed).
    res = search(collection_scope([cid_a]), "apple")
    assert res
    assert all(r["corpus_id"] == cid_a for r in res)


def test_search_hybrid_uses_embeddings(e2e_env, monkeypatch):
    """Cosine breaks a lexical tie.

    P0 OOM fix (2026-09): candidate SELECTION now happens in SQL
    (``corpus_chunks_repo().search_candidates``), which is lexical-first —
    a query with literally no shared vocabulary in ANY candidate's body
    text no longer reaches the candidate set at all (see the trade-off
    documented on ``search()``). So both chunks here share a query term
    (tying their lexical score exactly, per ``_minmax_normalize``'s
    all-equal case), and only the EMBEDDING distinguishes the winner —
    still the same assertion as before the bounded rewrite: hybrid ranking
    picks the cosine-aligned chunk over its lexical twin.
    """
    from src.ingest import retrieval
    from src.ingest.retrieval import search

    # Query vector aligned with the first chunk's embedding.
    monkeypatch.setattr(retrieval, "embed_query", lambda q: [1.0] + [0.0] * 383)
    cid = _seed(
        "rs-vec",
        [
            {"ordinal": 0, "text": "alpha beta gamma network signal", "embedding": [1.0] + [0.0] * 383},
            {"ordinal": 1, "text": "delta epsilon zeta network signal", "embedding": [0.0] * 384},
        ],
    )
    res = search(collection_scope([cid]), "network signal")
    assert res
    assert res[0]["ordinal"] == 0  # lexical tie; cosine picked the aligned vector


def _seed_files(slug: str, files: list[tuple[str, list[dict]]]) -> str:
    """Seed several *files* (not just chunks) under one corpus, so tests can
    control the corpus's distinct-file count."""
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    cid = file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="u")
    for filename, chunks in files:
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename=filename,
            sha256="s",
            file_type="txt",
            size_bytes=1,
            storage_path="/x",
        )
        rows = [{"corpus_id": cid, "file_id": fid, **c} for c in chunks]
        corpus_chunks_repo().add_many(rows)
    return cid


def test_search_idf_ranks_distinctive_term_over_common_term(e2e_env):
    """#756: a chunk matching only a term that's rare across the candidate
    set must outrank a chunk matching only a term common to most candidates
    — even though both match exactly one of the two query terms (a tie
    under the old "fraction of distinct terms present" score)."""
    from src.ingest.retrieval import search

    cid = _seed_files(
        "rs-idf",
        [
            ("kube.txt", [{"ordinal": 0, "text": "kubernetes cluster autoscaling guide"}]),
            ("data1.txt", [{"ordinal": 0, "text": "data warehouse pipeline overview"}]),
            ("data2.txt", [{"ordinal": 0, "text": "data quality checks nightly"}]),
            ("data3.txt", [{"ordinal": 0, "text": "data retention policy"}]),
            ("data4.txt", [{"ordinal": 0, "text": "data export formats"}]),
        ],
    )
    res = search(collection_scope([cid]), "data kubernetes")
    assert res
    # "kubernetes" is unique to kube.txt (high IDF); "data" is common to the
    # other four files (low IDF) — the distinctive-term match must win.
    assert res[0]["filename"] == "kube.txt"
    assert all(res[0]["score"] > other["score"] for other in res[1:])


def test_search_tiny_corpus_small_margin_is_low_confidence(e2e_env):
    """#756: on a tiny corpus (2 files) with a tied/near-tied top score, the
    surfaced confidence must be "low" — never presented as a trustworthy
    top pick."""
    from src.ingest.retrieval import search

    cid = _seed_files(
        "rs-tiny",
        [
            ("a.txt", [{"ordinal": 0, "text": "shared keyword apple"}]),
            ("b.txt", [{"ordinal": 0, "text": "shared keyword apple"}]),
        ],
    )
    res = search(collection_scope([cid]), "apple")
    assert res
    assert all(r["confidence"] == "low" for r in res)


def test_search_embeddings_absent_tie_is_deterministic(e2e_env, monkeypatch):
    """#756: with embeddings absent (the default deployment), a lexical-score
    tie must resolve deterministically (stable chunk-id tie-break) instead
    of by arbitrary DB fetch order."""
    from src.ingest import retrieval
    from src.repositories import corpus_chunks_repo

    monkeypatch.setattr(retrieval, "embed_query", lambda q: None)
    cid = _seed_files(
        "rs-det",
        [
            ("z.txt", [{"ordinal": 0, "text": "shared keyword apple"}]),
            ("a.txt", [{"ordinal": 0, "text": "shared keyword apple"}]),
        ],
    )
    chunk_ids = sorted(c["id"] for c in corpus_chunks_repo().list_for_corpus(cid))

    res1 = retrieval.search(collection_scope([cid]), "apple")
    res2 = retrieval.search(collection_scope([cid]), "apple")

    assert [r["chunk_id"] for r in res1] == chunk_ids
    assert [r["chunk_id"] for r in res2] == chunk_ids


def test_search_normalization_handles_single_candidate(e2e_env):
    """#756: min-max normalization over a single-candidate set (or a set
    with no lexical/vector signal) must not divide by zero."""
    from src.ingest.retrieval import search

    cid = _seed("rs-single", [{"ordinal": 0, "text": "hello world"}])
    res = search(collection_scope([cid]), "hello")
    assert res
    assert res[0]["score"] > 0
    assert res[0]["confidence"] == "low"  # a single-file corpus can't discriminate


def test_retrieval_mode_never_loads_the_model(monkeypatch):
    """#898 review follow-up: labeling a response must not pay the model
    instantiation/download cost — `retrieval_mode` goes through the
    `embedding_capability` probe, never `_load_model`."""
    from src.ingest import embeddings
    from src.ingest.retrieval import retrieval_mode

    def _boom():
        raise AssertionError("retrieval_mode must not trigger a model load")

    monkeypatch.setattr(embeddings, "_load_model", _boom)

    monkeypatch.setattr(embeddings, "_model", None)  # unresolved → import probe
    assert retrieval_mode() in ("hybrid", "lexical_only")

    monkeypatch.setattr(embeddings, "_model", False)  # resolved: known-absent
    assert retrieval_mode() == "lexical_only"

    monkeypatch.setattr(embeddings, "_model", object())  # resolved: loaded model
    assert retrieval_mode() == "hybrid"


# ---------------------------------------------------------------------------
# P0 OOM fix (2026-09): bounded candidate selection
# ---------------------------------------------------------------------------


def test_search_reports_capped_when_candidates_exceed_the_configured_limit(e2e_env, monkeypatch):
    """search() must never load more candidate chunks than the configured
    cap, and must say so via `.capped` when the cap was actually hit — the
    signal `app.api.knowledge_search` / `app.api.collections` surface as
    the additive `candidates_capped` response field."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 3)
    cid = _seed_files(
        "rs-cap",
        [(f"f{i}.txt", [{"ordinal": 0, "text": "shared keyword apple"}]) for i in range(6)],
    )
    res = retrieval.search(collection_scope([cid]), "apple")
    assert res
    assert res.capped is True


def test_search_not_capped_when_candidates_are_under_the_limit(e2e_env, monkeypatch):
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 100)
    cid = _seed("rs-nocap", [{"ordinal": 0, "text": "shared keyword apple"}])
    res = retrieval.search(collection_scope([cid]), "apple")
    assert res
    assert res.capped is False


def test_search_results_equal_plain_lists(e2e_env):
    """`SearchResults` is additive: every pre-existing caller compares/
    iterates/indexes the return value as a plain `list[dict]`."""
    from src.ingest.retrieval import search

    cid = _seed("rs-plain", [{"ordinal": 0, "text": "hello world"}])
    res = search(collection_scope([cid]), "hello")
    assert isinstance(res, list)
    assert res == list(res)
    assert res[0]["chunk_id"]


def test_search_candidates_and_search_by_filename_are_sql_bounded():
    """Static guard: both bounded-candidate repo methods, on both backends,
    must carry a SQL ``LIMIT`` — an in-Python slice AFTER an unbounded
    fetch is exactly the OOM shape this fixes."""
    import inspect

    from src.repositories.corpus_chunks import CorpusChunksRepository
    from src.repositories.corpus_chunks_pg import CorpusChunksPgRepository

    for repo_cls in (CorpusChunksRepository, CorpusChunksPgRepository):
        for name in ("search_candidates", "search_by_filename"):
            source = inspect.getsource(getattr(repo_cls, name))
            assert "LIMIT" in source, f"{repo_cls.__name__}.{name} must bound its query with LIMIT"


def test_max_candidate_chunks_default(e2e_env):
    from src.ingest.retrieval import _DEFAULT_MAX_CANDIDATE_CHUNKS, _max_candidate_chunks

    assert _max_candidate_chunks() == _DEFAULT_MAX_CANDIDATE_CHUNKS == 5000


def test_max_candidate_chunks_reads_instance_config(monkeypatch):
    from app import instance_config
    from src.ingest.retrieval import _max_candidate_chunks

    def _fake_get_value(*keys, default=None):
        if keys == ("knowledge", "retrieval", "max_candidate_chunks"):
            return 42
        return default

    monkeypatch.setattr(instance_config, "get_value", _fake_get_value)
    assert _max_candidate_chunks() == 42


def test_search_finds_a_filename_match_with_zero_body_overlap_even_when_capped(e2e_env, monkeypatch):
    """The filename fallback's bounded candidate path (`search_by_filename`)
    is independent of the body cap — a tiny body cap must not disable it."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 1)
    cid = _seed_files("rs-fn-cap", [("quarterly-report.md", [{"ordinal": 0, "text": "alpha bravo"}])])
    res = retrieval.search(collection_scope([cid]), "quarterly-report")
    assert res, "the filename fallback must survive a tiny body candidate cap"
    assert res[0]["matched_on"] == "filename"


# #2151: rank_chunks accepts a pre-computed q_vec (search_with_meta's
# two-phase shortlist calls embed_query exactly once, up front, instead of
# letting rank_chunks call it again internally).
# ---------------------------------------------------------------------------


def test_rank_chunks_uses_precomputed_q_vec_over_calling_embed_query(monkeypatch):
    from src.ingest import retrieval

    def _boom(_q):
        raise AssertionError("rank_chunks must not call embed_query when q_vec is given")

    monkeypatch.setattr(retrieval, "embed_query", _boom)
    chunks = [
        {"id": "a", "file_id": "f1", "text": "no lexical overlap", "embedding": [1.0] + [0.0] * 383},
        {"id": "b", "file_id": "f2", "text": "no lexical overlap either", "embedding": [0.0] * 384},
    ]
    top, _confidence = retrieval.rank_chunks(chunks, "zzz-query-with-no-overlap", q_vec=[1.0] + [0.0] * 383)
    assert top
    assert top[0][1]["id"] == "a"


def test_rank_chunks_default_still_calls_embed_query(monkeypatch):
    """Backward compatibility: every existing caller (search_with_meta with
    no embeddings, src.search.local, scripts/bench_retrieval.py) omits
    q_vec and relies on rank_chunks calling embed_query itself."""
    from src.ingest import retrieval

    calls = []
    monkeypatch.setattr(retrieval, "embed_query", lambda q: calls.append(q) or None)
    retrieval.rank_chunks([{"id": "a", "file_id": "f1", "text": "hello"}], "hello")
    assert calls == ["hello"]


# ---------------------------------------------------------------------------
# #2151: search_with_meta's two-phase shortlist — fetch text-only, rank
# lexically to a shortlist, fetch embeddings ONLY for the shortlist.
# ---------------------------------------------------------------------------


def test_search_with_meta_shortlists_before_fetching_embeddings(e2e_env, monkeypatch):
    """With a query vector available, the candidate set handed to the final
    ranking must have come through the embeddings-by-id phase: the bounded
    candidate fetch (``search_candidates``) is column-pruned and never
    returns a vector, so the ONLY way the cosine-aligned chunk can win a
    lexical tie is a real ``list_embeddings_for_ids`` round-trip for the
    shortlist. (Both chunks share the query's words on purpose — candidate
    SELECTION is lexical-first since the P0 OOM fix, so a chunk with zero
    body overlap is not a candidate at all; see ``search_with_meta``.)"""
    from src.ingest import retrieval
    from src.repositories.corpus_chunks import CorpusChunksRepository

    monkeypatch.setattr(retrieval, "embed_query", lambda q: [1.0] + [0.0] * 383)
    fetched: list[list[str]] = []
    real = CorpusChunksRepository.list_embeddings_for_ids

    def _spy(self, scope, ids):
        fetched.append(sorted(ids))
        return real(self, scope, ids)

    monkeypatch.setattr(CorpusChunksRepository, "list_embeddings_for_ids", _spy)
    cid = _seed(
        "rs-shortlist",
        [
            {"ordinal": 0, "text": "alpha beta gamma network signal", "embedding": [1.0] + [0.0] * 383},
            {"ordinal": 1, "text": "delta epsilon zeta network signal", "embedding": [0.0] * 384},
        ],
    )
    meta = retrieval.search_with_meta(collection_scope([cid]), "network signal")
    assert meta["results"]
    assert meta["results"][0]["ordinal"] == 0
    assert meta["truncated"] is False
    assert len(fetched) == 1 and len(fetched[0]) == 2, "one phase-2 fetch, for exactly the shortlist"


def test_search_with_meta_shortlist_excludes_low_lexical_rank_from_vector_rerank(e2e_env, monkeypatch):
    """Documents the accepted approximation (#2151): only the top
    ``_VECTOR_SHORTLIST_SIZE`` lexical candidates ever get a vector fetched
    and considered, so a candidate with weak lexical overlap that would
    have won on pure cosine similarity is invisible once the shortlist is
    smaller than the candidate set — proven with a shortlist forced down
    to 1. (The weaker chunk still shares ONE query word so it reaches the
    lexical-first candidate set at all; it loses the shortlist slot, not
    the SQL prefilter.)"""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_VECTOR_SHORTLIST_SIZE", 1)
    monkeypatch.setattr(retrieval, "embed_query", lambda q: [1.0] + [0.0] * 383)
    cid = _seed(
        "rs-shortlist-miss",
        [
            # Lexically strongest (matches every query term) but orthogonal
            # vector — wins the shortlist slot, then loses on cosine.
            {"ordinal": 0, "text": "shared query terms shared query terms", "embedding": [0.0] * 384},
            # Perfectly aligned vector but only ONE overlapping word —
            # excluded from the size-1 shortlist before it ever gets a
            # vector fetch.
            {"ordinal": 1, "text": "the terms of something else entirely", "embedding": [1.0] + [0.0] * 383},
        ],
    )
    meta = retrieval.search_with_meta(collection_scope([cid]), "shared query terms")
    ordinals = {r["ordinal"] for r in meta["results"]}
    assert 1 not in ordinals  # the vector-best candidate never got a chance


def test_search_with_meta_small_corpus_matches_search(e2e_env):
    """Regression pin: for a corpus under both the shortlist size and the
    chunk cap, search_with_meta's results must be identical to plain
    search() (and, transitively, to the pre-#2151 behavior)."""
    from src.ingest.retrieval import search, search_with_meta

    cid = _seed(
        "rs-parity",
        [
            {"ordinal": 0, "text": "the quick brown fox jumps over"},
            {"ordinal": 1, "text": "completely unrelated weather report"},
        ],
    )
    assert search_with_meta(collection_scope([cid]), "brown fox")["results"] == search(
        collection_scope([cid]), "brown fox"
    )


# ---------------------------------------------------------------------------
# #2151: collections.search_max_chunks cap — over-cap corpora get a SQL-side
# lexical prefilter + truncated:true instead of an unbounded fetch; a query
# with no usable term over the cap is refused (SearchQueryTooBroad).
# ---------------------------------------------------------------------------


def test_search_with_meta_under_cap_is_not_truncated(e2e_env, monkeypatch):
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 10)
    cid = _seed("rs-cap-under", [{"ordinal": i, "text": "kubernetes cluster guide"} for i in range(3)])
    meta = retrieval.search_with_meta(collection_scope([cid]), "kubernetes")
    assert meta["truncated"] is False
    assert meta["cap"] is None


def test_search_with_meta_over_cap_is_truncated_and_prefiltered(e2e_env, monkeypatch):
    """Three chunks match the query's term; the cap admits two → the bounded
    candidate fetch filled its LIMIT and says so (``truncated`` + the cap
    that bound). A chunk that shares no word with the query is not a
    candidate in the first place, so it does not count toward the cap."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 2)
    cid = _seed(
        "rs-cap-over",
        [
            {"ordinal": 0, "text": "kubernetes cluster guide"},
            {"ordinal": 1, "text": "kubernetes weather report"},
            {"ordinal": 2, "text": "another kubernetes row about nothing"},
        ],
    )
    meta = retrieval.search_with_meta(collection_scope([cid]), "kubernetes")
    assert meta["truncated"] is True
    assert meta["cap"] == 2
    assert meta["results"]
    assert all("kubernetes" in r["text"] for r in meta["results"])


def test_search_finds_a_cyrillic_word_on_the_bounded_path(e2e_env, monkeypatch):
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 2)
    rows = ["Где продают лучший квас", "Холодный квас летом", "Домашний квас по рецепту", "Совсем другая тема"]
    cid = _seed("rs-word-ru", [{"ordinal": i, "text": t} for i, t in enumerate(rows)])
    meta = retrieval.search_with_meta(collection_scope([cid]), "квас")
    assert meta["results"]
    assert all("квас" in r["text"] for r in meta["results"])


def test_search_with_meta_cap_is_min_of_both_config_keys(e2e_env, monkeypatch):
    """The P0 SQL-side candidate cap (``knowledge.retrieval.
    max_candidate_chunks``) is applied first; #2151's
    ``collections.search_max_chunks`` is a second ceiling on the same
    candidate set — the effective LIMIT is the smaller of the two, and the
    reported ``cap`` is that number."""
    from src.ingest import retrieval

    cid = _seed("rs-cap-min", [{"ordinal": i, "text": "kubernetes cluster guide"} for i in range(3)])

    monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 1)
    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 100)
    meta = retrieval.search_with_meta(collection_scope([cid]), "kubernetes")
    assert (meta["truncated"], meta["cap"]) == (True, 1)

    monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 100)
    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 2)
    meta = retrieval.search_with_meta(collection_scope([cid]), "kubernetes")
    assert (meta["truncated"], meta["cap"]) == (True, 2)

    monkeypatch.setattr(retrieval, "_max_candidate_chunks", lambda: 100)
    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 100)
    meta = retrieval.search_with_meta(collection_scope([cid]), "kubernetes")
    assert (meta["truncated"], meta["cap"]) == (False, None)
    # And search()'s list-shaped view of the same signal agrees.
    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 2)
    assert retrieval.search(collection_scope([cid]), "kubernetes").capped is True


def test_search_with_meta_over_cap_stopword_only_query_raises(e2e_env, monkeypatch):
    """A stopword-only query whose matches still fill the cap is an
    arbitrary slice of the corpus, not a search — refused, and the
    message carries the corpus-wide count (paid only on this path)."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 1)
    cid = _seed(
        "rs-cap-broad",
        [
            {"ordinal": 0, "text": "the kubernetes cluster guide is here and there"},
            {"ordinal": 1, "text": "the weather report is unrelated and long"},
        ],
    )
    with pytest.raises(retrieval.SearchQueryTooBroad) as excinfo:
        retrieval.search_with_meta(collection_scope([cid]), "the and is")
    assert excinfo.value.cap == 1
    assert excinfo.value.chunk_count == 2
    counted = _seed("rs-cap-counting", [{"ordinal": 0, "text": "all hands"}, {"ordinal": 1, "text": "all reports"}])
    assert retrieval.search_with_meta(collection_scope([counted]), "all")["truncated"] is True


def test_search_with_meta_stopword_only_query_under_cap_is_not_refused(e2e_env, monkeypatch):
    """The refusal is about the cap, not the query: a stopword-only query
    over a corpus small enough not to fill the cap is answered normally."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 100)
    cid = _seed("rs-cap-broad-small", [{"ordinal": 0, "text": "the kubernetes cluster guide is here"}])
    meta = retrieval.search_with_meta(collection_scope([cid]), "the is")
    assert meta["truncated"] is False


def test_search_with_meta_over_cap_with_real_terms_never_raises(e2e_env, monkeypatch):
    """A query with at least one non-stopword term is never refused, even
    when it fills the cap — only an all-stopword query is."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 1)
    cid = _seed(
        "rs-cap-ok",
        [
            {"ordinal": 0, "text": "kubernetes cluster guide"},
            {"ordinal": 1, "text": "kubernetes weather report"},
        ],
    )
    meta = retrieval.search_with_meta(collection_scope([cid]), "what is kubernetes")
    assert meta["truncated"] is True


# ---------------------------------------------------------------------------
# Ranking signal, scoping, and honest disclosure (2026-09)
#
# The failure these cover, observed live: a document search whose every hit
# came back at `score: 1.0` — no ranking signal at all, order decided by the
# chunk-id tie-break — and four sibling searches that came back
# `results: []` with the candidate cap disclosed beside them, which an agent
# read as "no such document exists".
# ---------------------------------------------------------------------------


def _seed_with_paths(slug: str, files: list[tuple[str, str, list[str]]]) -> str:
    """Seed one corpus holding several files WITH logical paths.

    ``files`` is ``[(filename, path, [chunk texts])]``. The plain ``_seed``
    helper puts every chunk in one path-less file, which cannot express the
    "one collection holds every client's folder" shape the path-prefix
    scoping exists for.
    """
    from src.repositories import corpus_chunks_repo, corpus_files_repo, file_corpora_repo

    cid = file_corpora_repo().create(name=slug, slug=slug, description=None, created_by="u")
    for filename, path, texts in files:
        fid = corpus_files_repo().add(
            corpus_id=cid,
            filename=filename,
            sha256=f"s-{filename}",
            file_type=filename.rsplit(".", 1)[-1].lower() if "." in filename else None,
            size_bytes=1,
            storage_path="/x",
            path=path,
        )
        corpus_chunks_repo().add_many(
            [{"corpus_id": cid, "file_id": fid, "ordinal": i, "text": t} for i, t in enumerate(texts)]
        )
    return cid


def test_search_does_not_report_every_hit_at_the_same_score(e2e_env):
    """Candidates that all match the same query terms must still be ranked.

    Presence-only scoring gave each of them an identical raw score, which
    min-max normalization's all-equal branch mapped to exactly 1.0 — a
    result set that reports itself as uniformly perfect while its order is
    really the chunk-id tie-break.
    """
    from src.ingest.retrieval import search

    cid = _seed(
        "rs-flat",
        [
            {"ordinal": 0, "text": "northwind scope"},
            {"ordinal": 1, "text": "northwind northwind northwind scope scope of work for northwind"},
            {"ordinal": 2, "text": "northwind and scope mentioned once each"},
        ],
    )

    res = search(collection_scope([cid]), "northwind scope")

    scores = [r["score"] for r in res]
    assert len(set(scores)) > 1, f"every hit scored the same — no ranking signal: {scores}"
    assert res[0]["ordinal"] == 1, "the chunk that says the most about the query should lead"


def test_search_still_ranks_a_distinctive_term_over_a_repeated_common_one(e2e_env):
    """Term frequency must not overpower IDF.

    A chunk hammering the common term cannot outrank one carrying the rare
    term — TF saturates (``tf/(tf+k1)``), so repetition buys steeply less
    each time while rarity keeps its full weight.
    """
    from src.ingest.retrieval import search

    cid = _seed(
        "rs-tf-idf",
        [
            {"ordinal": 0, "text": "scope scope scope scope scope scope scope scope"},
            {"ordinal": 1, "text": "scope for northwind"},
            {"ordinal": 2, "text": "scope of another engagement"},
            {"ordinal": 3, "text": "scope of a third engagement"},
        ],
    )

    res = search(collection_scope([cid]), "northwind scope")

    assert res[0]["ordinal"] == 1, "the chunk with the distinctive term must still lead"


def test_search_with_meta_capped_scan_with_no_match_is_refused_not_empty(e2e_env, monkeypatch):
    """A capped scan that ranked nothing raises instead of returning ``[]``.

    This is the live failure: an empty list is indistinguishable from "no
    such document exists", so an agent handed one stopped looking. The cap
    having eaten the query is a fact the caller can act on.
    """
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 1)
    # Candidate SELECTION is substring-based on this backend while RANKING is
    # whole-word, so `Northwindium` is a candidate for `northwind` and then
    # scores zero — the cap fills with a row nothing can be made of, and the
    # file's name offers no hit either. Exactly the shape that used to
    # return `results: []` with the cap disclosed beside it.
    cid = _seed("rs-capped-empty", [{"ordinal": 0, "text": "Northwindium is a compound"}])

    with pytest.raises(retrieval.SearchQueryTooBroad) as excinfo:
        retrieval.search_with_meta(collection_scope([cid]), "northwind")

    assert excinfo.value.reason == "capped_no_match"
    assert excinfo.value.cap == 1


def test_search_query_too_broad_reports_which_reason(e2e_env, monkeypatch):
    """The two refusal reasons are distinguishable — a caller renders a
    different next step for "your query has no real word" than for "the cap
    ate your query"."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 1)
    cid = _seed(
        "rs-reason",
        [
            {"ordinal": 0, "text": "the kubernetes cluster guide is here and there"},
            {"ordinal": 1, "text": "the weather report is unrelated and long"},
        ],
    )

    with pytest.raises(retrieval.SearchQueryTooBroad) as excinfo:
        retrieval.search_with_meta(collection_scope([cid]), "the and is")

    assert excinfo.value.reason == "no_usable_term"


def test_search_with_meta_says_which_candidate_path_filled_the_cap(e2e_env, monkeypatch):
    """``truncated_source`` separates "too many passages matched your words"
    from "too many FILE NAMES matched" — the disclosure built from a single
    `truncated` flag claimed the former while the latter was true, telling an
    agent its query was too broad when no passage had matched at all."""
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 1)
    cid = _seed(
        "rs-trunc-source",
        [
            {"ordinal": 0, "text": "kubernetes cluster guide"},
            {"ordinal": 1, "text": "kubernetes weather report"},
        ],
    )

    meta = retrieval.search_with_meta(collection_scope([cid]), "kubernetes")

    assert meta["truncated"] is True
    assert meta["truncated_source"] == "body"


def test_search_with_meta_reports_no_truncation_source_when_under_cap(e2e_env, monkeypatch):
    from src.ingest import retrieval

    monkeypatch.setattr(retrieval, "_search_max_chunks", lambda: 100)
    cid = _seed("rs-trunc-none", [{"ordinal": 0, "text": "kubernetes cluster guide"}])

    meta = retrieval.search_with_meta(collection_scope([cid]), "kubernetes")

    assert (meta["truncated"], meta["truncated_source"]) == (False, None)


def test_search_path_prefix_narrows_to_one_folder(e2e_env):
    """One collection holding every client's files is the normal shape of a
    crawled bucket; a caller who knows the folder must be able to say so."""
    from src.ingest.retrieval import search

    cid = _seed_with_paths(
        "rs-scope",
        [
            ("northwind-sow.md", "00_Customers/Northwind/northwind-sow.md", ["statement of work and fees"]),
            ("acme-invoice.md", "00_Customers/Acme/acme-invoice.md", ["statement of work and fees"]),
        ],
    )

    res = search(collection_scope([cid]), "statement of work", path_prefix="00_Customers/Northwind/")

    assert [r["filename"] for r in res] == ["northwind-sow.md"]


def test_search_formats_narrow_body_and_filename_paths(e2e_env):
    """``formats`` filters candidate SELECTION on both the body and the
    filename path, case-insensitively, and composes with ``path_prefix``."""
    from src.ingest.retrieval import search

    cid = _seed_with_paths(
        "rs-formats",
        [
            ("brief-sow.pdf", "a/brief-sow.pdf", ["statement of work and fees"]),
            ("brief-sow.docx", "a/brief-sow.docx", ["statement of work and fees"]),
            ("brief-sow.PDF.md", "b/brief-sow.PDF.md", ["statement of work and fees"]),
        ],
    )
    scope = collection_scope([cid])

    assert {r["filename"] for r in search(scope, "statement of work", formats=["PDF"])} == {"brief-sow.pdf"}
    assert {r["filename"] for r in search(scope, "statement of work", formats=["pdf", "md"])} == {
        "brief-sow.pdf",
        "brief-sow.PDF.md",
    }
    assert {r["filename"] for r in search(scope, "statement of work", formats=["pdf", "docx"], path_prefix="a/")} == {
        "brief-sow.pdf",
        "brief-sow.docx",
    }
    assert len(search(scope, "statement of work", formats=[])) == 3
    by_name = search(scope, "brief sow", formats=["docx"])
    assert by_name and all(r["filename"] == "brief-sow.docx" for r in by_name)


def test_search_path_prefix_also_scopes_the_filename_fallback(e2e_env):
    """A scoped search that let a NAME from outside the scope answer would
    not be scoped at all."""
    from src.ingest.retrieval import search

    cid = _seed_with_paths(
        "rs-scope-name",
        [
            ("northwind-sow.md", "00_Customers/Northwind/northwind-sow.md", ["body text"]),
            ("northwind-advisor.md", "00_Customers/HIG/northwind-advisor.md", ["body text"]),
        ],
    )

    res = search(collection_scope([cid]), "northwind sow", path_prefix="00_Customers/Northwind/")

    assert res, "the in-scope file should still be findable by name"
    assert all(r["filename"] == "northwind-sow.md" for r in res)


def test_search_without_path_prefix_is_unscoped(e2e_env):
    """The parameter is additive — omitting it searches everything granted,
    exactly as before."""
    from src.ingest.retrieval import search

    cid = _seed_with_paths(
        "rs-scope-off",
        [
            ("a.md", "00_Customers/Northwind/a.md", ["statement of work"]),
            ("b.md", "00_Customers/Acme/b.md", ["statement of work"]),
        ],
    )

    res = search(collection_scope([cid]), "statement of work")

    assert {r["filename"] for r in res} == {"a.md", "b.md"}


def test_search_with_meta_tokenizes_each_chunk_text_once(e2e_env, monkeypatch):
    from collections import Counter

    from src.ingest import retrieval

    texts = [f"network routing note {i} about packet loss" for i in range(6)]
    cid = _seed("rs-tokenize-once", [{"ordinal": i, "text": t} for i, t in enumerate(texts)])
    monkeypatch.setattr(retrieval, "_VECTOR_SHORTLIST_SIZE", 2)
    monkeypatch.setattr(retrieval, "embed_query", lambda q: [1.0] + [0.0] * 383)
    real = retrieval._tokenize
    calls: Counter[str] = Counter()

    def _counting(text):
        calls[text] += 1
        return real(text)

    monkeypatch.setattr(retrieval, "_tokenize", _counting)

    meta = retrieval.search_with_meta(collection_scope([cid]), "network routing packet loss")

    assert meta["results"]
    assert {t: calls[t] for t in texts} == {t: 1 for t in texts}


def test_rank_chunks_exact_token_beats_narrow_cosine_band():
    import math

    from src.ingest import retrieval

    def unit(cosine: float) -> list[float]:
        return [cosine, math.sqrt(1 - cosine * cosine)] + [0.0] * 382

    decoys = [
        {"id": f"d{i:02d}", "file_id": f"decoy-{i}", "text": f"Bulk warehouse note {i} weekly", "embedding": unit(0.77)}
        for i in range(12)
    ]
    target = {
        "id": "target",
        "file_id": "bulk-00047",
        "text": "Bulk record BULK-4101X00047: bay 37 holds 72369 units.",
        "embedding": unit(0.63),
    }
    top, _confidence = retrieval.rank_chunks([*decoys, target], "BULK-4101X00047", k=10, q_vec=unit(1.0))
    assert top[0][1]["id"] == "target"


@pytest.mark.parametrize(("model", "kept"), [("bge-m3", True), ("bge-small", False)])
def test_the_default_cosine_floor_follows_the_embedding_model(monkeypatch, model, kept):
    from src.ingest import retrieval

    monkeypatch.setattr("src.ingest.embeddings.builtin_model_key", lambda: model)
    chunks = [{"id": "c", "file_id": "f", "text": "unrelated words only", "embedding": [0.54, 0.8417]}]

    top, _ = retrieval.rank_chunks(chunks, "sourdough starter", q_vec=[1.0, 0.0], relevance_floor=True)

    assert bool(top) is kept


def test_relevance_floor_drops_weak_chunks():
    from src.ingest import retrieval

    q_vec = [1.0] + [0.0] * 383
    weak = [0.4, 0.917] + [0.0] * 382
    chunks = [
        {"id": "match", "file_id": "f1", "text": "sourdough starter feeding schedule", "embedding": weak},
        {"id": "weak", "file_id": "f2", "text": "what is the plan for the quarter", "embedding": weak},
        {"id": "unembedded", "file_id": "f3", "text": "starter motor wiring diagram for the plan", "embedding": None},
    ]
    for query in (
        "what is the sourdough starter",
        "every sourdough starter",
        "how many sourdough starter",
        "kolik sourdough starter",
    ):
        on, _ = retrieval.rank_chunks(chunks, query, q_vec=q_vec)
        assert [ch["id"] for _s, ch in on] == ["match", "unembedded"], query


def test_collection_ranking_follows_the_endpoint_vector_and_falls_back_to_words(embedding_endpoint):
    from src.ingest import retrieval

    served, _ = embedding_endpoint
    chunks = [
        {"id": "a", "file_id": "f1", "text": "alpha network signal", "embedding": [0.0, 1.0] + [0.0] * 6},
        {"id": "b", "file_id": "f2", "text": "alpha network signal", "embedding": [1.0] + [0.0] * 7},
    ]

    served["vector"] = [1.0] + [0.0] * 7
    served["mode"] = "error"
    words, _ = retrieval.rank_chunks(chunks, "network signal")
    assert [chunk["id"] for _, chunk in words] == ["a", "b"]

    served["mode"] = "ok"
    meaning, _ = retrieval.rank_chunks(chunks, "network signal")
    assert [chunk["id"] for _, chunk in meaning] == ["b", "a"]


def test_a_hit_carries_its_page_and_null_source_change_for_an_upload(e2e_env):
    """`page` is passed through when the index knows it; an uploaded file has
    no source system, so who changed it and when are null, never guessed
    from the upload time."""
    from src.ingest.retrieval import search

    cid = _seed(
        "rs-page",
        [
            {"ordinal": 0, "text": "renewal term is twenty four months", "page": 3},
            {"ordinal": 1, "text": "renewal fee schedule appendix"},
        ],
    )
    hits = {h["ordinal"]: h for h in search(collection_scope([cid]), "renewal")}
    assert hits[0]["page"] == 3
    assert hits[1]["page"] is None
    assert all(h["modified_at"] is None and h["modified_by"] is None for h in hits.values())


def test_page_of_keeps_only_real_page_numbers():
    from src.ingest.retrieval import _page_of

    assert _page_of(2) == 2
    assert [_page_of(v) for v in (None, 0, -1, True, "2", 2.0)] == [None] * 6


@pytest.fixture
def rerank_endpoint(monkeypatch):
    import http.server
    import json
    import threading

    from src.artifacts import search_models

    served = {"mode": "ok", "requests": [], "favour": ""}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            served["requests"].append(body)
            results = [
                {"index": i, "relevance_score": 1.0 if served["favour"] in doc else 0.0}
                for i, doc in enumerate(body["documents"])
            ]
            self.send_response(500 if served["mode"] == "error" else 200)
            out = json.dumps({"results": results}).encode()
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    settings = {
        ("reranker", "url"): f"http://127.0.0.1:{server.server_port}/v1/rerank",
        ("reranker", "model"): "m",
        ("reranker", "timeout_ms"): 5_000,
        ("deadline_ms",): 10_000,
    }
    served["settings"] = settings
    served["port"] = server.server_port
    monkeypatch.setattr(search_models, "_value", lambda *k: settings.get(k))
    monkeypatch.setattr(search_models, "_require_allowed", lambda url: None)
    monkeypatch.setattr(search_models, "_api_key", lambda: None)
    yield served
    server.shutdown()
    server.server_close()


def test_search_reranks_the_candidates_and_keeps_the_order_when_the_reranker_fails(
    e2e_env, rerank_endpoint, monkeypatch
):
    from app import switches
    from src.ingest.retrieval import search

    real = switches.switch_value
    on = {"collections_rerank": False}
    monkeypatch.setattr(switches, "switch_value", lambda name: on[name] if name in on else real(name))

    cid = _seed(
        "rerank",
        [
            {"ordinal": 0, "text": "invoice payment terms and invoice payment terms again"},
            {"ordinal": 1, "text": "invoice payment terms"},
            {"ordinal": 2, "text": "invoice payment"},
            {"ordinal": 3, "text": "invoice zzmarker weather sports travel garden kitchen music holiday"},
        ],
    )
    scope = collection_scope([cid])
    query = "which invoice payment terms apply to this contract"
    plain = search(scope, query, k=2)
    lookups = (
        "invoice payment terms",
        "Invoice Payment Terms Contract Overview",
        "which invoice payment terms apply to INV-42",
        "invoice payment terms apply",
        "which Invoice Payment terms apply",
        "what\u2019s the invoice payment",
    )
    questions = (
        "which invoice payment terms apply",
        "which Invoice Payment terms apply to this contract",
        "Which Acme invoice payment terms apply",
    )
    lookup_plain = [search(scope, text, k=2) for text in lookups]
    assert len(plain) == 2
    assert 3 not in [h["ordinal"] for h in plain]
    assert rerank_endpoint["requests"] == []

    on["collections_rerank"] = True
    rerank_endpoint.update(mode="ok", favour="zzmarker")
    assert [search(scope, text, k=2) for text in lookups] == lookup_plain
    assert rerank_endpoint["requests"] == []
    for text in questions:
        before = len(rerank_endpoint["requests"])
        search(scope, text, k=2)
        assert len(rerank_endpoint["requests"]) == before + 1, text

    rerank_endpoint.update(mode="error")
    failed = search(scope, query, k=2)
    assert [h["chunk_id"] for h in failed] == [h["chunk_id"] for h in plain]

    rerank_endpoint.update(mode="ok")
    hits = search(scope, query, k=2)
    assert len(hits) == 2
    assert hits[0]["ordinal"] == 3
    assert [h["score"] for h in hits] == [h["score"] for h in plain]

    rerank_endpoint["settings"][("reranker", "top_n")] = 2
    before = len(rerank_endpoint["requests"])
    wide = search(scope, query, k=3)
    assert len(wide) == 3
    assert [len(r["documents"]) for r in rerank_endpoint["requests"][before:]] == [2]

    rerank_endpoint["settings"].pop(("reranker", "top_n"))
    tied = _seed(
        "rerank-tie",
        [
            {"ordinal": 0, "text": "invoice payment terms alpha"},
            {"ordinal": 1, "text": "invoice payment terms beta"},
        ],
    )
    rerank_endpoint.update(favour="beta")
    pair = search(collection_scope([tied]), query, k=2)
    assert [h["ordinal"] for h in pair] == [1, 0]
    assert pair[0]["score"] > pair[1]["score"]

    rerank_endpoint["settings"][("reranker", "top_n")] = 2
    rerank_endpoint.update(favour="gamma")
    triple = _seed(
        "rerank-tail",
        [{"ordinal": n, "text": f"invoice payment terms {word}"} for n, word in enumerate(("alpha", "beta", "gamma"))],
    )
    rows = search(collection_scope([triple]), query, k=3)
    scores = [h["score"] for h in rows]
    assert len(rows) == 3
    assert scores == sorted(set(scores), reverse=True)


def test_rerank_never_pushes_a_score_below_zero(rerank_endpoint):
    from src.artifacts.search_models import reranker_config
    from src.ingest.retrieval import _rerank_top

    rerank_endpoint["settings"][("reranker", "top_n")] = 2
    rerank_endpoint.update(favour="b")
    top = [(0.5, {"text": "a"}), (0.0, {"text": "b"}), (0.0, {"text": "c"}), (0.0, {"text": "d"})]
    ranked = _rerank_top(top, "q", reranker_config())
    assert [chunk["text"] for _score, chunk in ranked][:2] == ["b", "a"]
    assert all(score >= 0 for score, _chunk in ranked)
