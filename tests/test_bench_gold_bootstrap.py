from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.gold import bootstrap, merge_gold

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


def _node(nid, quote="Acme Corp is the client."):
    return {
        "id": nid,
        "type": "client",
        "attrs": {"name": "Acme Corp"},
        "evidence": [{"doc_id": "document:aa", "quote": quote}],
    }


def test_agreement_is_recorded_per_fact():
    got = bootstrap({"haiku": [_node("client:acme")], "span": [_node("client:acme")]}, docs=_DOCS)
    assert got["nodes"][0]["_agreement"] == ["haiku", "span"]


def test_disagreements_are_ordered_first():
    """Unanimous facts are usually right; attention belongs where models differ."""
    got = bootstrap(
        {"haiku": [_node("client:acme"), _node("client:solo")], "span": [_node("client:acme")]},
        docs=_DOCS,
    )
    assert [n["id"] for n in got["nodes"]] == ["client:solo", "client:acme"]
    assert got["nodes"][0]["_agreement"] == ["haiku"]


def test_merge_is_incremental_and_keeps_reviewed_facts():
    """Bootstrap must not re-propose or clobber a document already reviewed —
    the corpus has to grow one document at a time without redoing the rest."""
    existing = {"nodes": [{**_node("client:acme"), "_reviewed": True}], "edges": []}
    new = {"nodes": [_node("client:new")], "edges": []}
    merged = merge_gold(existing, new)
    ids = {n["id"] for n in merged["nodes"]}
    assert ids == {"client:acme", "client:new"}
    kept = next(n for n in merged["nodes"] if n["id"] == "client:acme")
    assert kept["_reviewed"] is True
