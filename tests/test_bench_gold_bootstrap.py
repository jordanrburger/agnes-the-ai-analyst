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


def test_merge_gold_preserves_unknown_top_level_keys():
    """Finding 1: the gold file also carries a hand-added
    `prepared_false_claims` fabrication trap -- a REQUIRED key in the ground
    truth schema. `merge_gold` rebuilding the file as a bare `{"nodes":
    [...], "edges": [...]}` dict silently destroys it on every bootstrap."""
    existing = {
        "nodes": [{**_node("client:acme"), "_reviewed": True}],
        "edges": [],
        "prepared_false_claims": [{"claim_key": "trap-1", "doc_id": "document:aa", "quote": "fabricated quote"}],
        "generator": {"name": "corpus_gen", "version": "1"},
    }
    new = bootstrap({"haiku": [_node("client:new")]}, docs=_DOCS)

    merged = merge_gold(existing, new)

    assert merged["prepared_false_claims"] == existing["prepared_false_claims"]
    assert merged["generator"] == existing["generator"]
    ids = {n["id"] for n in merged["nodes"]}
    assert ids == {"client:acme", "client:new"}


def test_merge_gold_keeps_several_unkeyed_facts_distinct():
    """Finding 7b: `merge_gold` used to key every id-less node fact to the
    SAME degenerate `("node", None)` bucket, so several distinct hand-added
    facts with no `id` silently collapsed into one on the very next
    bootstrap. `score._entities` already guards against this exact hazard on
    the scoring side (see score.py); `merge_gold` must too."""
    unkeyed_a = {
        "type": "finding",
        "attrs": {"text": "Risk A"},
        "evidence": [{"doc_id": "document:aa", "quote": "Acme Corp is the client."}],
    }
    unkeyed_b = {
        "type": "finding",
        "attrs": {"text": "Risk B"},
        "evidence": [{"doc_id": "document:aa", "quote": "Acme Corp is the client."}],
    }
    existing = {"nodes": [unkeyed_a, unkeyed_b], "edges": []}

    merged = merge_gold(existing, {"nodes": [], "edges": []})

    assert len(merged["nodes"]) == 2
    texts = {n["attrs"]["text"] for n in merged["nodes"]}
    assert texts == {"Risk A", "Risk B"}


def test_bootstrap_does_not_mutate_the_caller_s_evidence_list():
    """Finding 7a: `_merge_candidates` shallow-copies a fact with `{**fact}`,
    so its merged `entry["evidence"]` used to ALIAS the very first model's
    own evidence list. Unioning a second model's corroborating quote then
    silently mutated that caller-owned list in place."""
    haiku_fact = _node("client:acme", quote="Acme Corp is the client.")
    original_evidence = list(haiku_fact["evidence"])
    span_fact = _node("client:acme")
    span_fact["evidence"] = [{"doc_id": "document:aa", "quote": "Acme Corp is the client. Extra detail."}]

    bootstrap({"haiku": [haiku_fact], "span": [span_fact]}, docs=_DOCS)

    assert haiku_fact["evidence"] == original_evidence


def test_attribute_conflict_is_flagged_and_not_treated_as_unanimous():
    """Finding 3: two (or here, three) models agree on a node's IDENTITY but
    propose different values for the SAME attribute. That disagreement must
    be captured (`_attr_conflicts`), and the fact must not sort as if it
    were unanimous just because every model agreed on the id -- it needs
    review attention just as much as a genuine single-proposer fact."""
    conflict_a = _node("client:acme")
    conflict_a["attrs"] = {"name": "Acme Corp", "industry": "logistics"}
    conflict_b = _node("client:acme")
    conflict_b["attrs"] = {"name": "Acme Corp", "industry": "manufacturing"}
    conflict_c = _node("client:acme")
    conflict_c["attrs"] = {"name": "Acme Corp", "industry": "logistics"}

    unanimous = _node("client:zeta")  # all three models agree, no conflict

    got = bootstrap(
        {
            "haiku": [conflict_a, unanimous],
            "span": [conflict_b, unanimous],
            "sonnet": [conflict_c, unanimous],
        },
        docs=_DOCS,
    )

    ids_in_order = [n["id"] for n in got["nodes"]]
    # Full agreement (3/3 models) on IDENTITY, but the disagreement on
    # `industry` must keep it from sorting into the unanimous "skim" tail --
    # it must come before the genuinely unanimous fact.
    assert ids_in_order.index("client:acme") < ids_in_order.index("client:zeta")

    acme = next(n for n in got["nodes"] if n["id"] == "client:acme")
    assert acme["_agreement"] == ["haiku", "sonnet", "span"]
    assert acme["_attr_conflicts"]["industry"] == {
        "haiku": "logistics",
        "sonnet": "logistics",
        "span": "manufacturing",
    }

    zeta = next(n for n in got["nodes"] if n["id"] == "client:zeta")
    assert "_attr_conflicts" not in zeta


def test_several_id_less_facts_from_one_model_stay_distinct():
    """`key_of` hands every id-less node the same degenerate `("node", None)`,
    so folding on it collapsed a model's distinct id-less proposals into ONE
    candidate -- a Frankenstein fact carrying another fact's attrs and a
    merged evidence list. `merge_gold` was taught this (`_fold_keys`); the
    bootstrap merge one function away was not.
    """
    a = _node(None, quote="Acme Corp is the client.")
    a["attrs"] = {"name": "Acme Corp"}
    b = _node(None, quote="Acme Corp is the client.")
    b["attrs"] = {"name": "Beta Industries"}

    got = bootstrap({"haiku": [a, b]}, docs=_DOCS)

    assert len(got["nodes"]) == 2, "id-less facts must not collapse into one"
    names = sorted(n["attrs"]["name"] for n in got["nodes"])
    assert names == ["Acme Corp", "Beta Industries"]
    # And neither may claim corroboration it never received.
    assert all(n["_agreement"] == ["haiku"] for n in got["nodes"])


def test_an_attribute_only_one_model_proposed_is_not_lost():
    """Devin review: keeping only the first proposer's `attrs` dropped any
    attribute a LATER model alone supplied -- absent from `attrs` (first
    wins) and absent from `_attr_conflicts` (nothing to disagree with), so
    it reached neither the reviewer nor gold. Distinct from a CONTESTED
    attribute, which stays first-wins and is surfaced as a conflict."""
    thin = _node("client:acme")
    thin["attrs"] = {"name": "Acme"}
    rich = _node("client:acme")
    rich["attrs"] = {"name": "Acme", "industry": "Manufacturing"}

    # 'gliner25' sorts before 'haiku', so the thin proposal supplies attrs.
    got = bootstrap({"gliner25": [thin], "haiku": [rich]}, docs=_DOCS)

    acme = next(n for n in got["nodes"] if n["id"] == "client:acme")
    assert acme["attrs"]["industry"] == "Manufacturing"
    assert "_attr_conflicts" not in acme, "complementary attrs are not a disagreement"


def test_a_contested_attribute_is_still_not_silently_unioned():
    """The guard on the fix above: where two models give the SAME attribute
    different values, neither may quietly win -- that is the alphabetical
    accident the conflict machinery exists to remove."""
    a = _node("client:acme")
    a["attrs"] = {"industry": "logistics"}
    b = _node("client:acme")
    b["attrs"] = {"industry": "manufacturing"}

    got = bootstrap({"gliner25": [a], "haiku": [b]}, docs=_DOCS)
    acme = got["nodes"][0]
    assert acme["_attr_conflicts"]["industry"] == {"gliner25": "logistics", "haiku": "manufacturing"}


def test_every_claim_row_a_model_emits_for_one_id_reaches_the_candidate():
    """Review finding: a model's attrs were ASSIGNED per row, so of several
    partial claim rows for one id only the last survived -- an attribute unique
    to a middle row reached neither the reviewer nor gold. They now fold the way
    score._entities folds them."""
    rows = [_node("client:acme"), _node("client:acme"), _node("client:acme")]
    rows[0]["attrs"] = {"name": "Acme"}
    rows[1]["attrs"] = {"industry": "Manufacturing"}  # only the middle row has it
    rows[2]["attrs"] = {"revenue_usd_estimate": 96_000_000}

    got = bootstrap({"haiku": rows}, docs=_DOCS)
    assert got["nodes"][0]["attrs"] == {"name": "Acme", "industry": "Manufacturing", "revenue_usd_estimate": 96_000_000}


def test_within_one_model_the_later_row_wins_as_the_scorer_folds():
    """Gold and scoring must agree on what one model's entity is: the scorer
    folds a model's rows with dict.update, so the later row wins a clash."""
    rows = [_node("client:acme"), _node("client:acme")]
    rows[0]["attrs"] = {"industry": "logistics"}
    rows[1]["attrs"] = {"industry": "manufacturing"}
    got = bootstrap({"haiku": rows}, docs=_DOCS)
    assert got["nodes"][0]["attrs"] == {"industry": "manufacturing"}
    assert "_attr_conflicts" not in got["nodes"][0], "one model is not a disagreement between models"


def test_bootstrap_does_not_rewrite_a_models_own_attributes():
    """Review finding: the candidate is a shallow copy, so adding a later
    model's attribute to its `attrs` wrote into the FIRST model's input dict --
    crediting haiku's `industry` to gliner25's prediction."""
    thin = _node("client:acme")
    thin["attrs"] = {"name": "Acme"}
    rich = _node("client:acme")
    rich["attrs"] = {"name": "Acme", "industry": "Manufacturing"}

    got = bootstrap({"gliner25": [thin], "haiku": [rich]}, docs=_DOCS)

    assert got["nodes"][0]["attrs"]["industry"] == "Manufacturing", "the candidate still carries the union"
    assert thin["attrs"] == {"name": "Acme"}, "gliner25's own prediction must be left as it was"
    assert got["nodes"][0]["attrs"] is not thin["attrs"]
