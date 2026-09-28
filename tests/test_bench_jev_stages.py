"""Tests for the Jev stage core (scripts/bench_extraction/stages/jev.py).

No network, no Jev, no keys: these are the pure functions a stage is built
from. Ported with the core from the spike that measured it.
"""

from __future__ import annotations

import pytest

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.stages import jev as J


def _node(nid: str, typ: str = "engagement") -> dict:
    return {"id": nid, "type": typ, "attrs": {"name": nid}, "evidence": []}


def _pair(a: str, b: str, same: float) -> tuple[str, dict]:
    a, b = sorted((a, b))
    return f"{a}||{b}", {"ok": True, "same": same}


# An ambiguous id X judged the same as both A and B, while Jev judged A and B
# DIFFERENT -- the exact shape that chained two clients' engagements on the
# planted corpus.
_CHAIN = ArmResult(nodes=[_node("e:a"), _node("e:b"), _node("e:x")])
_CHAIN_VERDICTS = dict([_pair("e:x", "e:a", 0.97), _pair("e:x", "e:b", 0.98), _pair("e:a", "e:b", 0.35)])


def test_single_linkage_chains_through_an_ambiguous_id():
    """Documents the failure, so a change to it is a decision, not an accident."""
    mapping = J.merge_map(_CHAIN, _CHAIN_VERDICTS, 0.75, linkage="single")
    assert len({mapping.get(i, i) for i in ("e:a", "e:b", "e:x")}) == 1


def test_complete_linkage_refuses_to_bridge_entities_judged_different():
    mapping = J.merge_map(_CHAIN, _CHAIN_VERDICTS, 0.75, linkage="complete")
    assert mapping.get("e:a", "e:a") != mapping.get("e:b", "e:b"), "A and B were judged different"
    # X joins exactly one side -- the more confident pair (x~b, 0.98) wins
    assert mapping.get("e:x", "e:x") == mapping.get("e:b", "e:b")


def test_survivor_is_most_mentioned_then_longest():
    result = ArmResult(
        nodes=[_node("e:short"), _node("e:much-longer-spelling")],
        edges=[{"src": "e:short", "type": "for_client", "dst": "c:z"}],  # 'short' mentioned twice
    )
    mapping = J.merge_map(result, dict([_pair("e:short", "e:much-longer-spelling", 0.9)]))
    assert mapping == {"e:much-longer-spelling": "e:short"}


def test_merge_ignores_failed_calls_and_below_threshold_pairs():
    result = ArmResult(nodes=[_node("e:a"), _node("e:b"), _node("e:c")])
    verdicts = {
        "e:a||e:b": {"ok": False, "error": "timeout"},
        "e:a||e:c": {"ok": True, "same": 0.74},
    }
    assert J.merge_map(result, verdicts, 0.75) == {}


def test_unknown_linkage_is_refused():
    with pytest.raises(ValueError, match="linkage"):
        J.merge_map(_CHAIN, _CHAIN_VERDICTS, linkage="average")


def test_apply_merges_rewrites_nodes_and_both_edge_endpoints():
    result = ArmResult(
        nodes=[_node("e:old")],
        edges=[{"src": "e:old", "type": "for_client", "dst": "e:old"}],
    )
    merged = J.apply_merges(result, {"e:old": "e:new"})
    assert merged.nodes[0]["id"] == "e:new"
    assert (merged.edges[0]["src"], merged.edges[0]["dst"]) == ("e:new", "e:new")
    assert result.nodes[0]["id"] == "e:old", "the input must not be mutated"


def test_gate_keeps_meta_edges_and_edges_it_never_judged():
    """A gate that drops what it was not asked about would score a precision
    gain it did not earn."""
    edges = [
        {"src": "a", "type": "owned_by", "dst": "b"},  # judged, unsupported -> dropped
        {"src": "a", "type": "evidenced_by", "dst": "d"},  # meta -> kept unasked
        {"src": "a", "type": "for_client", "dst": "c"},  # never judged -> kept
        {"src": "a", "type": "in_industry", "dst": "i"},  # call failed -> kept
    ]
    verdicts = {
        "a|owned_by|b": {"ok": True, "supported": 0.01},
        "a|in_industry|i": {"ok": False, "error": "timeout"},
    }
    kept = J.apply_gate(ArmResult(edges=edges), verdicts, 0.5)
    assert [e["type"] for e in kept.edges] == [
        "evidenced_by",
        "for_client",
        "in_industry",
    ]


def test_adjudication_score_maps_level_index_space():
    """Jev returns a Score in LEVEL-INDEX space (0..n-1). Guessing 0..1 would
    silently rescale every merge decision."""
    assert J.same_entity_score(2.0) == 1.0
    assert J.same_entity_score(1.0) == 0.5
    assert J.same_entity_score(0.0) == 0.0


def test_entity_card_never_shows_the_id():
    """Ids are the extractor's slugs of the name; showing them would let Jev
    match on spelling instead of meaning."""
    result = ArmResult(
        nodes=[
            {
                "id": "client:acme-corp",
                "type": "client",
                "attrs": {"name": "Acme"},
                "evidence": [],
            }
        ]
    )
    assert "client:acme-corp" not in str(J.entity_card(result, "client:acme-corp"))


def test_a_merge_drops_the_edges_it_turns_into_self_loops():
    """Review finding: `a possible_duplicate_of b`, once a and b merge, became a
    claim that an entity duplicates itself. A self-loop the extractor emitted
    itself is its own, and stays."""
    result = ArmResult(
        nodes=[_node("c:acme"), _node("c:acme-inc")],
        edges=[
            {"src": "c:acme", "type": "possible_duplicate_of", "dst": "c:acme-inc"},
            {"src": "c:acme", "type": "owned_by", "dst": "s:redwater"},
            {"src": "c:acme", "type": "possible_duplicate_of", "dst": "c:acme"},
        ],
    )
    merged = J.apply_merges(result, {"c:acme": "c:acme-inc"})
    assert [(e["src"], e["type"], e["dst"]) for e in merged.edges] == [
        ("c:acme-inc", "owned_by", "s:redwater"),
        ("c:acme-inc", "possible_duplicate_of", "c:acme-inc"),  # already a self-loop: the extractor's
    ]
