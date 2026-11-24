"""unified_search — fan-out over chunks + knowledge + tables + metrics + glossary (K2, #1108)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from tests.helpers.read_scope import collection_scope

TABLES = [
    {"id": "t_orders", "name": "orders", "description": "customer orders and revenue", "columns_json": None},
    {"id": "t_web", "name": "web_sessions", "description": "web analytics sessions", "columns_json": None},
]

METRICS = [
    {
        "id": "finance/mrr",
        "name": "mrr",
        "display_name": "Monthly Recurring Revenue",
        "description": "normalized monthly subscription revenue",
        "synonyms": ["MRR", "recurring revenue"],
        "category": "finance",
    },
    {
        "id": "product/wau",
        "name": "wau",
        "display_name": "Weekly Active Users",
        "description": "distinct users with a session in 7 days",
        "synonyms": ["WAU"],
        "category": "product",
    },
]


def _fake_chunks(scope, query, k=10):
    if not scope.accessible_collection_ids:
        return []
    return [
        {
            "chunk_id": "ch1",
            "corpus_id": "c1",
            "file_id": "f1",
            "filename": "billing.md",
            "ordinal": 0,
            "section_path": None,
            "text": "invoices are monthly",
            "score": 0.9,
            "confidence": "high",
        }
    ]


_KNOWLEDGE_HITS = [
    {
        "type": "knowledge",
        "id": "ki1",
        "title": "Billing policy",
        "snippet": "We invoice monthly in EUR.",
        "domain": "finance",
        "score": 1.0,
    }
]


def _always_hit_spies():
    calls = []

    def chunks(corpus_ids, query, k=10):
        calls.append("chunk")
        return [dict(_CHUNK_HIT)]

    return chunks, calls


_CHUNK_HIT = {
    "chunk_id": "ch1",
    "corpus_id": "c1",
    "file_id": "f1",
    "filename": "billing.md",
    "ordinal": 0,
    "section_path": None,
    "text": "invoices are monthly revenue",
    "score": 0.9,
    "confidence": "high",
}


def _no_glossary(query, limit=10):
    """Default glossary mock — empty, so the base tests keep their 3-type shape."""
    return []


def _fake_glossary(query, limit=10):
    return [{"id": "g_mrr", "term": "Recurring revenue", "definition": "Revenue that recurs each period."}]


def test_merges_all_five_sources():
    from src.search.unified import unified_search

    with (
        patch("src.search.unified._chunk_search", _fake_chunks),
        patch("src.search.unified._glossary_search", _fake_glossary),
    ):
        hits = unified_search(
            "invoices orders revenue",
            scope=collection_scope(["c1"]),
            tables=TABLES,
            metrics=METRICS,
            knowledge_hits=_KNOWLEDGE_HITS,
            k=10,
        )
    types = {h["type"] for h in hits}
    assert types == {"chunk", "knowledge", "table", "metric", "glossary"}
    table_hit = next(h for h in hits if h["type"] == "table")
    assert table_hit["table_id"] == "t_orders"
    assert "agnes query" in table_hit["pivot_hint"]
    metric_hit = next(h for h in hits if h["type"] == "metric")
    assert metric_hit["id"] == "finance/mrr"
    assert metric_hit["display_name"] == "Monthly Recurring Revenue"
    glossary_hit = next(h for h in hits if h["type"] == "glossary")
    assert glossary_hit["term"] == "Recurring revenue"
    # The DEFINITION text rides along on both types, not just the name. The
    # header search dropdown renders it as a second line under the hit
    # (definitionFor() in global_search.js) so that looking a term up finishes
    # in the panel instead of costing a page load — drop these fields and the
    # dropdown silently degrades back to a bare link.
    assert glossary_hit["definition"] == "Revenue that recurs each period."
    assert metric_hit["description"]


def test_glossary_is_public_independent_of_grants():
    """Glossary is fetched inside (no RBAC), so it appears even with zero grants
    where the knowledge source is fail-closed."""
    from src.search.unified import unified_search

    chunks, calls = _always_hit_spies()
    with (
        patch("src.search.unified._chunk_search", chunks),
        patch("src.search.unified._glossary_search", _fake_glossary),
    ):
        hits = unified_search("revenue", scope=collection_scope([]), tables=[], metrics=[], k=10)
    types = {h["type"] for h in hits}
    assert "glossary" in types  # public
    assert "knowledge" not in types
    assert calls == []


def test_metrics_absent_when_not_passed():
    """Metric RBAC pre-filter is the caller's job — an empty/omitted metrics list
    yields no metric hits."""
    from src.search.unified import unified_search

    with (
        patch("src.search.unified._chunk_search", _fake_chunks),
        patch("src.search.unified._glossary_search", _no_glossary),
    ):
        hits = unified_search("revenue", scope=collection_scope([]), tables=[], metrics=[], k=10)
        # omitted entirely (default None) behaves the same
        hits2 = unified_search("revenue", scope=collection_scope([]), tables=[], k=10)
    assert not any(h["type"] == "metric" for h in hits)
    assert not any(h["type"] == "metric" for h in hits2)


def test_fail_closed_per_source():
    from src.search.unified import unified_search

    chunks, calls = _always_hit_spies()
    with (
        patch("src.search.unified._chunk_search", chunks),
        patch("src.search.unified._glossary_search", _no_glossary),
    ):
        hits = unified_search("invoices", scope=collection_scope([]), tables=[], metrics=[], k=10)
    assert hits == []
    assert calls == []


def test_metric_scoring_prefers_term_overlap():
    from src.search.unified import _metric_scores

    scored = _metric_scores("monthly recurring revenue", METRICS)
    assert scored[0]["id"] == "finance/mrr"
    assert scored[0]["score"] > 0
    # matches on a synonym too
    syn = _metric_scores("wau", METRICS)
    assert syn and syn[0]["id"] == "product/wau"


def test_semantic_buckets_capped_so_legacy_types_not_displaced():
    """Metric + glossary buckets are capped at max(2, k//5) so their top-1
    _minmax score of 1.0 cannot crowd out legacy chunk/knowledge/table hits."""
    from src.search.unified import unified_search

    # Build many matching metrics and glossary terms to stress the cap.
    many_metrics = [
        {
            "id": f"cat/m{i}",
            "name": f"metric{i}",
            "display_name": f"Metric {i}",
            "description": "revenue orders",
            "synonyms": [],
            "category": "cat",
        }
        for i in range(10)
    ]

    def many_glossary(query, limit=10):
        return [{"id": f"g{i}", "term": f"Term {i}", "definition": "revenue"} for i in range(limit)]

    with (
        patch("src.search.unified._chunk_search", _fake_chunks),
        patch("src.search.unified._glossary_search", many_glossary),
    ):
        hits = unified_search(
            "revenue orders",
            scope=collection_scope(["c1"]),
            tables=TABLES,
            metrics=many_metrics,
            knowledge_hits=_KNOWLEDGE_HITS,
            k=10,
        )

    by_type: dict = {}
    for h in hits:
        by_type.setdefault(h["type"], 0)
        by_type[h["type"]] += 1

    # Cap is max(2, 10//5) = 2 — neither new bucket may take more than 2 slots.
    assert by_type.get("metric", 0) <= 2
    assert by_type.get("glossary", 0) <= 2
    # Legacy types must still appear.
    assert by_type.get("chunk", 0) >= 1
    assert by_type.get("table", 0) >= 1


def _chunks_of_one_file(n):
    """One document, n matching passages — the shape that crowded the list.

    The web combobox asks for k=8, so eight passages of a single file is
    exactly enough to fill the result list on their own.
    """

    def _search(corpus_ids, query, k=10):
        return [
            {
                "chunk_id": f"ch{i}",
                "corpus_id": "c1",
                "file_id": "f_handbook",
                "filename": "handbook.md",
                "ordinal": i,
                "section_path": None,
                "text": f"passage {i} mentioning bi_chargeability in passing",
                "score": 0.9 - i * 0.01,
                "confidence": "high",
                "matched_on": "body",
            }
            for i in range(n)
        ]

    return _search


_six_chunks_of_one_file = _chunks_of_one_file(6)


CHARGEABILITY_TABLES = [
    {
        "id": "bi_chargeability",
        "name": "bi_chargeability",
        "description": "consultant chargeability by week",
        "columns_json": None,
    },
]


def test_one_document_yields_one_hit_not_one_per_chunk():
    """When another source also matched, a document contributes ONE hit.

    A table is in play here on purpose. Dedup is gated on "did anything else
    match at all", the same question the name cap beside it asks, so a lone
    document is deliberately left alone — see the test below.
    """
    from src.search.unified import unified_search

    with (
        patch("src.search.unified._chunk_search", _six_chunks_of_one_file),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(
            "bi_chargeability",
            scope=collection_scope(["c1"]),
            tables=CHARGEABILITY_TABLES,
            k=8,
        )

    chunks = [h for h in hits if h["type"] == "chunk"]
    assert len(chunks) == 1, f"one document should contribute one hit, got {len(chunks)}"
    # The surviving hit is the document's BEST passage, not an arbitrary one.
    assert chunks[0]["chunk_id"] == "ch0"


def test_a_lone_document_keeps_every_passage():
    """Nothing else matched, so there is nothing the passages could crowd out.

    This is the guarantee #1267 was written for — "what is in this file?"
    deserves more than one passage of it when the file is the only answer in
    the instance — and deduping unconditionally would silently take it back.
    Dedup and the name cap are gated on the same condition precisely so this
    case survives both.
    """
    from src.search.unified import unified_search

    with (
        patch("src.search.unified._chunk_search", _six_chunks_of_one_file),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(
            "bi_chargeability",
            scope=collection_scope(["c1"]),
            tables=[],
            k=8,
        )

    chunks = [h for h in hits if h["type"] == "chunk"]
    assert len(chunks) > 1, f"a lone document was collapsed to {len(chunks)} hit(s)"


def test_a_matching_table_is_not_crowded_out_by_one_documents_chunks():
    from src.search.unified import unified_search

    with (
        # Eight passages, k=8: without dedup the document fills every slot.
        patch("src.search.unified._chunk_search", _chunks_of_one_file(8)),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(
            "bi_chargeability",
            scope=collection_scope(["c1"]),
            tables=CHARGEABILITY_TABLES,
            k=8,
        )

    assert any(h["type"] == "table" and h["table_id"] == "bi_chargeability" for h in hits), (
        f"the table named in the query is missing; got {[(h['type'], h.get('table_id') or h.get('chunk_id')) for h in hits]}"
    )


def test_distinct_documents_are_all_kept():
    """Dedup is per DOCUMENT — two files matching stay two hits."""
    from src.search.unified import unified_search

    def _two_files(corpus_ids, query, k=10):
        return [
            dict(_six_chunks_of_one_file(corpus_ids, query)[0], chunk_id="a1", file_id="fa", filename="a.md"),
            dict(_six_chunks_of_one_file(corpus_ids, query)[1], chunk_id="b1", file_id="fb", filename="b.md"),
        ]

    with (
        patch("src.search.unified._chunk_search", _two_files),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search("bi_chargeability", scope=collection_scope(["c1"]), tables=[], k=8)

    assert {h["file_id"] for h in hits if h["type"] == "chunk"} == {"fa", "fb"}


# ── #1956 item 5, second half: plugins were not a source at all ─────────────
#
# "Searching sales_proposal (an installed plugin) returns a metric and
# documents, never the plugin."

PLUGINS = [
    {
        "marketplace_id": "acme",
        "name": "sales_proposal",
        "display_name": "Sales Proposal",
        "description": "drafts a proposal from a deal record",
        "category": "sales",
    },
    {
        "marketplace_id": "acme",
        "name": "invoice_check",
        "display_name": "Invoice Check",
        "description": "validates invoices",
        "category": "finance",
    },
]


def test_an_installed_plugin_is_findable_by_name():
    from src.search.unified import unified_search

    with (
        patch("src.search.unified._chunk_search", lambda *a, **k: []),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(
            "sales_proposal",
            scope=collection_scope([]),
            tables=[],
            plugins=PLUGINS,
            k=8,
        )

    plugins = [h for h in hits if h["type"] == "plugin"]
    assert [p["name"] for p in plugins] == ["sales_proposal"]
    # Carries what the UI needs to link to the plugin's own page.
    assert plugins[0]["marketplace_id"] == "acme"
    assert plugins[0]["id"] == "acme/sales_proposal"


@pytest.mark.parametrize(
    ("description", "query"),
    [
        ("Где продают лучший квас", "квас"),
        ("Monthly churn¹ based on cancellations", "churn"),
        ("Phase Ⅲ trial results", "Ⅲ"),
    ],
)
def test_a_table_is_findable_by_a_word_in_any_script_next_to_a_marker(description, query):
    from src.search.unified import unified_search

    tables = [
        {"id": "t_kvas", "name": "kvas", "description": description, "columns_json": None},
        *TABLES,
    ]
    with (
        patch("src.search.unified._chunk_search", lambda *a, **k: []),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(query, scope=collection_scope([]), tables=tables, k=8)

    assert [h["table_id"] for h in hits if h["type"] == "table"] == ["t_kvas"]


def test_the_named_plugin_outranks_a_metric_that_merely_mentions_it():
    """The reported symptom was a metric winning over the plugin itself."""
    from src.search.unified import unified_search

    metrics = [
        {
            "id": "sales/proposals_sent",
            "name": "proposals_sent",
            "display_name": "Proposals sent",
            "description": "count of sales proposal documents sent",
            "synonyms": [],
            "category": "sales",
        }
    ]
    with (
        patch("src.search.unified._chunk_search", lambda *a, **k: []),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(
            "sales_proposal",
            scope=collection_scope([]),
            tables=[],
            metrics=metrics,
            plugins=PLUGINS,
            k=8,
        )

    assert hits[0]["type"] == "plugin", [(h["type"], h.get("name")) for h in hits]


def test_plugins_are_absent_when_the_caller_was_granted_none():
    """The bucket is caller-prefiltered; an empty set contributes nothing."""
    from src.search.unified import unified_search

    with (
        patch("src.search.unified._chunk_search", lambda *a, **k: []),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search("sales_proposal", scope=collection_scope([]), tables=[], plugins=[], k=8)

    assert not [h for h in hits if h["type"] == "plugin"]


# ---------------------------------------------------------------------------
# #2151: an explicit chunk_hits lets the caller pre-resolve (and, on
# failure, degrade) the chunk leg itself instead of unified_search fetching
# it internally — app.api.knowledge_search needs this to catch a chunk
# engine failure without losing the other legs.
# ---------------------------------------------------------------------------


def test_chunk_hits_override_skips_internal_chunk_search():
    from src.search.unified import unified_search

    def _boom(*_a, **_kw):
        raise AssertionError("_chunk_search must not run when chunk_hits is given")

    with (
        patch("src.search.unified._chunk_search", _boom),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(
            "invoices",
            scope=collection_scope(["c1"]),
            tables=[],
            chunk_hits=[
                {
                    "chunk_id": "ch1",
                    "corpus_id": "c1",
                    "file_id": "f1",
                    "filename": "billing.md",
                    "ordinal": 0,
                    "section_path": None,
                    "text": "invoices are monthly",
                    "score": 0.9,
                    "confidence": "high",
                }
            ],
            k=10,
        )
    assert [h for h in hits if h["type"] == "chunk"]


def test_chunk_hits_empty_list_means_no_chunk_results_not_default_fetch():
    """An explicit empty list (the degraded-leg case) must not fall back to
    fetching internally — `is not None`, not truthiness, is the switch."""
    from src.search.unified import unified_search

    def _boom(*_a, **_kw):
        raise AssertionError("_chunk_search must not run when chunk_hits=[] is given")

    with (
        patch("src.search.unified._chunk_search", _boom),
        patch("src.search.unified._glossary_search", lambda q, limit=10: []),
    ):
        hits = unified_search(
            "invoices",
            scope=collection_scope(["c1"]),
            tables=[],
            chunk_hits=[],
            k=10,
        )
    assert not [h for h in hits if h["type"] == "chunk"]


def test_relevance_floor_keeps_each_hits_own_score_and_ignores_question_words(monkeypatch):
    from src.ingest import retrieval
    from src.search import unified

    monkeypatch.setattr(retrieval, "relevance_floor_enabled", lambda: True)
    assert unified._table_scores("what is the capital", TABLES) == []
    scored = unified._table_scores("orders revenue", TABLES)
    assert [h["score"] for h in scored] == [1.0]

    monkeypatch.setattr(unified, "_chunk_search", lambda scope, query, k=10: [])
    one = unified.unified_search(
        "web analytics", scope=collection_scope([]), tables=TABLES, glossary_visible=lambda _row: False
    )
    table_hits = [h for h in one if h["type"] == "table"]
    assert table_hits and table_hits[0]["score"] == 1.0
    two = unified.unified_search(
        "web sessions orders", scope=collection_scope([]), tables=TABLES, glossary_visible=lambda _row: False
    )
    scores = {h["name"]: h["score"] for h in two if h["type"] == "table"}
    assert 0.0 < scores["orders"] < scores["web_sessions"]


def test_relevance_floor_scores_a_glossary_hit_by_term_overlap(monkeypatch):
    from src.ingest import retrieval
    from src.search import unified

    monkeypatch.setattr(retrieval, "relevance_floor_enabled", lambda: True)
    monkeypatch.setattr(unified, "_chunk_search", lambda scope, query, k=10: [])
    monkeypatch.setattr(unified, "_glossary_search", _fake_glossary)
    partial = unified.unified_search("recurring churn", scope=collection_scope([]), tables=[])
    assert [h["score"] for h in partial if h["type"] == "glossary"] == [0.5]
    none = unified.unified_search("sourdough bread", scope=collection_scope([]), tables=[])
    assert not [h for h in none if h["type"] == "glossary"]


def test_relevance_floor_looks_past_glossary_rows_that_only_stem_match(monkeypatch):
    from src.ingest import retrieval
    from src.search import unified

    rows = [
        {"id": "g1", "term": "Running costs", "definition": "Spend on operations."},
        {"id": "g2", "term": "Runtime", "definition": "Time a job takes."},
        {"id": "g3", "term": "Run", "definition": "One execution."},
    ]
    monkeypatch.setattr(retrieval, "relevance_floor_enabled", lambda: True)
    monkeypatch.setattr(unified, "_chunk_search", lambda scope, query, k=10: [])
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: rows)
    hits = unified.unified_search("run", scope=collection_scope([]), tables=[])
    assert [h["id"] for h in hits if h["type"] == "glossary"] == ["g3"]


def test_relevance_floor_glossary_cap_keeps_the_best_overlap_not_the_first_rows(monkeypatch):
    from src.ingest import retrieval
    from src.search import unified

    rows = [
        {"id": "g1", "term": "Revenue", "definition": "Money in."},
        {"id": "g2", "term": "Churn", "definition": "Customers lost."},
        {"id": "g3", "term": "Recurring revenue churn", "definition": "Lost recurring revenue."},
    ]
    monkeypatch.setattr(retrieval, "relevance_floor_enabled", lambda: True)
    monkeypatch.setattr(unified, "_chunk_search", lambda scope, query, k=10: [])
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: rows)
    hits = unified.unified_search("recurring revenue churn", scope=collection_scope([]), tables=[])
    assert [h["id"] for h in hits if h["type"] == "glossary"] == ["g3", "g1"]
