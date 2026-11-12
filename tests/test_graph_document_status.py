from __future__ import annotations

from src import graph_document_status as ds


def _node(node_id: str, doc_id: str, **attrs) -> dict:
    return {"id": node_id, "attrs": attrs, "evidence": [{"doc_id": doc_id, "quote": "q"}]}


def test_the_source_status_wins_then_only_the_documents_own_node_decides():
    nodes = [
        _node("document:a", "a", doc_status="Final"),
        _node("document:b", "b", doc_status="DRAFT, not approved"),
        _node("document:c", "other", doc_status="Draft"),
        _node("document:d", "d", status="Draft"),
        _node("document:d", "d", status="Final"),
        _node("project:p", "e", status="proposed"),
    ]
    documents = [{"doc_id": d} for d in "bcde"] + [{"doc_id": "a", "status": "draft"}]

    statuses = ds.statuses_for_batch(documents, nodes)

    assert statuses == {"a": "draft", "b": "DRAFT, not approved"}
    assert [ds.is_provisional(statuses.get(d)) for d in "abcde"] == [True, True, False, False, False]
    assert not ds.is_provisional("Final, supersedes v2")
