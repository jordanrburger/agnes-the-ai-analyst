import pytest

from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.gold import GoldEvidenceRejected, accept, finalize

_DOCS = [
    Document(
        doc_id="document:aa",
        stable_id="",
        name="a.md",
        path="a.md",
        text="Acme Corp is the client.",
        chunk_texts=["Acme Corp is the client."],
    )
]


def _fact(quote):
    return {
        "id": "client:acme",
        "type": "client",
        "attrs": {"name": "Acme Corp"},
        "evidence": [{"doc_id": "document:aa", "quote": quote}],
        "_agreement": ["haiku"],
    }


def test_a_verbatim_quote_is_accepted():
    got = accept(_fact("Acme Corp is the client."), docs=_DOCS)
    assert got["_reviewed"] is True


def test_a_quote_absent_from_the_document_is_refused():
    with pytest.raises(GoldEvidenceRejected, match="verbatim"):
        accept(_fact("Acme Corp is the vendor."), docs=_DOCS)


def test_a_quote_production_would_reject_is_refused_even_though_it_is_a_substring():
    """The gate requires a quote to start with a word character. A gold set
    containing one that does not would make every arm look like it fabricates
    citations it never made."""
    docs = [
        Document(
            doc_id="document:aa",
            stable_id="",
            name="a.md",
            path="a.md",
            text='"Acme delivered." said the sponsor.',
            chunk_texts=['"Acme delivered." said the sponsor.'],
        )
    ]
    with pytest.raises(GoldEvidenceRejected):
        accept(_fact('"Acme delivered."'), docs=docs)


def test_finalize_strips_bookkeeping_so_the_scorer_sees_a_plain_gold_file():
    gold = {"nodes": [{**_fact("Acme Corp is the client."), "_reviewed": True}], "edges": []}
    out = finalize(gold)
    assert "_agreement" not in out["nodes"][0]
    assert "_reviewed" not in out["nodes"][0]
    assert out["nodes"][0]["evidence"][0]["quote"] == "Acme Corp is the client."
