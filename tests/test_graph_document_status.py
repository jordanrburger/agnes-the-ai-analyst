from __future__ import annotations

from src import graph_document_status as ds


def _node(node_id: str, doc_id: str, **attrs) -> dict:
    return {"id": node_id, "attrs": attrs, "evidence": [{"doc_id": doc_id, "quote": "q"}]}


def test_the_source_status_wins_then_only_the_documents_own_node_decides(monkeypatch):
    nodes = [
        _node("document:a", "a", doc_status="Final"),
        _node("document:b", "b", doc_status="DRAFT, not approved"),
        _node("document:c", "other", doc_status="Draft"),
        _node("document:d", "d", status="Draft"),
        _node("document:d", "d", status="Final"),
        _node("project:p", "e", status="proposed"),
    ]
    documents = [{"doc_id": d, "corpus_id": "col"} for d in "bcde"] + [
        {"doc_id": "a", "corpus_id": "col", "status": "draft"},
        {"doc_id": "a", "corpus_id": "other", "status": "Final"},
    ]

    sources, owned = ds.source_statuses(documents), ds.node_statuses(documents, nodes)

    assert sources == {("col", "a"): "draft", ("other", "a"): "Final"}
    assert owned == {"a": "Final", "b": "DRAFT, not approved"}
    assert ds.decide(sources.get(("col", "a")), owned.get("a"), lambda: ("", None)) == ("draft", "source")
    assert [ds.is_provisional(owned.get(d)) for d in "abcde"] == [False, True, False, False, False]
    assert not ds.is_provisional("Final, supersedes v2")
    monkeypatch.setattr(ds, "provisional_values", lambda: ("předběžný",))
    assert ds.is_provisional("Předběžný návrh") and not ds.is_provisional("předběžnýx")


def test_the_documents_own_text_marks_a_draft_from_its_opening_never_from_a_body_sentence(monkeypatch):
    body = "# Supplier review\nThe draft was rejected, so the proposed terms stand.\nOwner: Sourcing"

    assert ds.status_from_text("# Price list (draft)\nDate: 2024-01-01", "price-list.md") == ("draft", "heading")
    assert ds.status_from_text("# Contract\n**Status:** DRAFT, not approved.", "c.md") == (
        "DRAFT, not approved.",
        "status_line",
    )
    assert ds.status_from_text("# Contract\nDocument status: Final", "contract-draft.md") == ("Final", "status_line")
    assert ds.status_from_text("Notes", "Budget v2 PROPOSED.docx") == ("proposed", "filename")
    assert ds.status_from_text(body, "supplier-review.md") is None
    assert ds.status_from_text("# Drafting guidelines", "drafting-guide.md") is None

    monkeypatch.setattr(ds, "routes", lambda: ("source", "node", "status_line", "heading"))
    assert ds.status_from_text("Notes", "Budget v2 PROPOSED.docx") is None


def test_a_heading_line_of_many_spaces_is_read_in_linear_time(monkeypatch):
    monkeypatch.setattr(ds, "routes", lambda: ("source", "node", "status_line", "heading"))
    assert ds.status_from_text("# a" + " " * 20000 + "b", "a.md") is None
    assert ds.status_from_text("# Price list (draft) ##  ", "a.md") == ("draft", "heading")
