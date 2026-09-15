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


def _edge(src, dst, quote="Acme Corp is the client."):
    return {
        "src": src,
        "type": "employs",
        "dst": dst,
        "attrs": {},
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


def test_bootstrap_separates_nodes_and_edges_before_merging():
    """Node-shaped and edge-shaped facts must not share a merge key.

    Two client nodes and two employs edges, spread across two models, none
    of the edges carrying an "id" and none of the nodes carrying a
    "src"/"dst" pair. If bootstrap ever merges both buckets over the same
    unfiltered per-model lists, the edges collide with each other under
    _node_key (both lack "id") and the nodes collide with each other under
    _edge_key (both share type="client" with no src/dst) — silently losing
    facts and cross-crediting agreement between unrelated facts.
    """
    node_a = _node("client:acme")
    node_b = _node("client:bravo")
    edge_a = _edge("client:acme", "person:jane")
    edge_b = _edge("client:acme", "person:bob")

    got = bootstrap(
        {"haiku": [node_a, node_b, edge_a], "span": [node_a, edge_b]},
        docs=_DOCS,
    )

    assert len(got["nodes"]) == 2
    assert len(got["edges"]) == 2

    nodes_by_id = {n["id"]: n for n in got["nodes"]}
    assert nodes_by_id.keys() == {"client:acme", "client:bravo"}
    assert nodes_by_id["client:acme"]["_agreement"] == ["haiku", "span"]
    assert nodes_by_id["client:bravo"]["_agreement"] == ["haiku"]
    assert all("src" not in n and "dst" not in n for n in got["nodes"])

    edges_by_dst = {e["dst"]: e for e in got["edges"]}
    assert edges_by_dst.keys() == {"person:jane", "person:bob"}
    assert edges_by_dst["person:jane"]["_agreement"] == ["haiku"]
    assert edges_by_dst["person:bob"]["_agreement"] == ["span"]
    assert all("id" not in e for e in got["edges"])


def test_bootstrap_drops_candidates_citing_an_unknown_document():
    """A model can cite a doc_id that isn't part of the run; such a
    candidate must never reach a reviewer or the gold set."""
    real = _node("client:acme")
    hallucinated = {
        "id": "client:ghost",
        "type": "client",
        "attrs": {"name": "Ghost Inc"},
        "evidence": [{"doc_id": "document:zz", "quote": "Ghost Inc is a client."}],
    }
    got = bootstrap({"haiku": [real, hallucinated]}, docs=_DOCS)
    ids = {n["id"] for n in got["nodes"]}
    assert ids == {"client:acme"}


def test_merge_gold_freezes_reviewed_but_refreshes_unreviewed_facts():
    """Reviewed facts never change. An unreviewed fact re-proposed by a
    later bootstrap must gain the new run's agreement/evidence, or
    disagreement-first ordering never improves as the corpus grows."""
    reviewed = {**_node("client:acme"), "_reviewed": True, "_agreement": ["haiku"]}
    unreviewed = {**_node("client:solo"), "_agreement": ["haiku"]}
    existing = {"nodes": [reviewed, unreviewed], "edges": []}

    # A later bootstrap run re-proposes both, and a second model now
    # corroborates the previously-solo fact.
    new = bootstrap({"haiku": [_node("client:acme"), _node("client:solo")], "span": [_node("client:solo")]}, docs=_DOCS)

    merged = merge_gold(existing, new)
    by_id = {n["id"]: n for n in merged["nodes"]}

    kept = by_id["client:acme"]
    assert kept["_reviewed"] is True
    assert kept["_agreement"] == ["haiku"]  # untouched by the new run

    refreshed = by_id["client:solo"]
    assert "_reviewed" not in refreshed
    assert refreshed["_agreement"] == ["haiku", "span"]  # gained span's corroboration
