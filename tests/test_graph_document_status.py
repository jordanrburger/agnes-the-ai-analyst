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


def test_the_documents_own_text_marks_a_draft_from_its_opening_never_from_a_body_sentence():
    body = "# Supplier review\nThe draft was rejected, so the proposed terms stand.\nOwner: Sourcing"

    assert ds.status_from_text("# Price list (draft)\nDate: 2024-01-01", "price-list.md") == "draft"
    assert ds.status_from_text("# Contract\n**Status:** DRAFT, not approved.", "contract.md") == "DRAFT, not approved."
    assert ds.status_from_text("# Contract\nDocument status: Final", "contract-draft.md") == "Final"
    assert ds.status_from_text("Notes", "Budget v2 PROPOSED.docx") == "proposed"
    assert ds.status_from_text(body, "supplier-review.md") is None
    assert ds.status_from_text("# Drafting guidelines", "drafting-guide.md") is None
