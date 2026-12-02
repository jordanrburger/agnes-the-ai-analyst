from __future__ import annotations

import json

import pytest

from src.search import ontology_map
from src.search.ontology_map import Term, expansions, terms_from_models
from tests.helpers.read_scope import collection_scope

MODEL = {
    "model": {
        "datasets": [
            {"name": "service", "source": "ontology_node_type:service", "description": "A running system"},
            {"name": "runbook", "source": "ontology_node_type:runbook"},
            {"name": "orders", "source": "table:orders"},
        ],
        "custom_extensions": [
            {
                "vendor_name": "AGNES",
                "data": json.dumps(
                    {"glossary": [{"term": "service", "definition": "", "see_also": ["microservice", "app"]}]}
                ),
            },
            {
                "vendor_name": "AGNES",
                "data": json.dumps({"glossary": [{"term": "revenue", "definition": "", "see_also": ["gmv"]}]}),
            },
            {"vendor_name": "OTHER", "data": "{}"},
        ],
    }
}


def test_terms_come_from_node_types_and_glossary_synonyms():
    terms = {t.name: t for t in terms_from_models([MODEL])}
    assert set(terms) == {"service", "runbook"}
    assert terms["service"].definition == "A running system"
    assert terms["service"].synonyms == ("microservice", "app")
    assert terms["runbook"].synonyms == ()


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("which service is down", ["microservice", "app"]),
        ("Microservice outage", ["service", "app"]),
        ("service app", ["microservice"]),
        ("runbook for restarts", []),
        ("weather report", []),
        ("", []),
    ],
)
def test_expansions_add_the_other_names_of_a_named_term(query, expected):
    terms = terms_from_models([MODEL])
    assert expansions(query, terms) == expected


def test_a_malformed_glossary_does_not_hide_the_valid_ones():
    broken = {
        "model": {
            "datasets": [{"name": "team", "source": "ontology_node_type:team"}],
            "custom_extensions": [
                {"vendor_name": "AGNES", "data": json.dumps({"glossary": 7})},
                {"vendor_name": "AGNES", "data": json.dumps({"glossary": [{"term": "team", "see_also": 5}, "x"]})},
            ],
        }
    }
    names = {t.name: t.synonyms for t in terms_from_models([broken, MODEL])}
    assert names == {"team": (), "service": ("microservice", "app"), "runbook": ()}


def test_expansions_are_capped():
    term = Term("alpha", "", tuple(f"syn{i}" for i in range(20)))
    assert len(expansions("alpha", [term])) == 8


def test_search_widens_candidates_and_reports_terms(e2e_env, monkeypatch):
    from src.ingest import retrieval
    from tests.test_ingest_retrieval import _seed

    cid = _seed(
        "rs-ontology",
        [
            {"ordinal": 0, "text": "restart procedure for the payments app"},
            {"ordinal": 1, "text": "completely unrelated weather report"},
            {"ordinal": 2, "text": "the payments holiday schedule"},
        ],
    )
    scope = collection_scope([cid])

    monkeypatch.setattr(retrieval, "active_expansions", lambda query, scope: ([], []))
    plain = retrieval.search_with_meta(scope, "service")
    assert plain["results"] == []
    assert "ontology_terms" not in plain

    monkeypatch.setattr(retrieval, "active_expansions", lambda query, scope: (["payments app"], []))
    mapped = retrieval.search_with_meta(scope, "service")
    assert mapped["ontology_terms"] == ["payments app"]
    assert [r["text"] for r in mapped["results"]] == ["restart procedure for the payments app"]


@pytest.mark.parametrize(
    ("may_read", "expected"),
    [(True, (["microservice", "app"], [frozenset({"service", "microservice", "app"})])), (False, ([], []))],
)
def test_terms_come_only_from_models_the_caller_can_read(monkeypatch, may_read, expected):
    from types import SimpleNamespace

    import app.api.semantic_models as semantic_models
    import app.switches as switches

    row = {"id": "m1", "document_json": {"semantic_model": [MODEL["model"]]}}
    state = ([row], terms_from_models([MODEL]))
    monkeypatch.setattr(ontology_map, "_ontology_state", lambda: state)
    monkeypatch.setattr(semantic_models, "_can_read_model", lambda principal, model_row, conn: may_read)
    monkeypatch.setattr(switches, "switch_value", lambda name: True)
    scope = SimpleNamespace(principal={"id": "u"}, conn=None)
    assert ontology_map.active_expansions("which service is down", scope) == expected
    assert ontology_map.active_expansions("weather report", scope) == ([], [])


def test_names_of_one_term_count_once_so_the_specific_word_decides():
    from src.ingest.retrieval import rank_chunks

    chunks = [
        {"id": "digest", "file_id": "a", "text": "outage digest: each outage, disruption and degradation"},
        {"id": "specific", "file_id": "b", "text": "one incident concerned the frankfurt region"},
    ]
    query = "outage frankfurt incident disruption degradation"
    terms = [Term("incident", "", ("outage", "disruption", "degradation"))]
    groups = ontology_map.synonym_groups("outage frankfurt", terms)
    top, _ = rank_chunks(chunks, query, q_vec=None, groups=groups)
    assert [chunk["id"] for _, chunk in top] == ["specific", "digest"]
