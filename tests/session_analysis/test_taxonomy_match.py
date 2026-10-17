import itertools
import math
import random

import pytest

from src.session_analysis.fit import max_weight_assignment
from src.session_analysis.taxonomy import FitCluster, MatchPolicy, TopicNode, match_fit

POLICY = MatchPolicy(match_threshold=0.95, retire_after_cold_refits=2)


def _at(degrees: float) -> list[float]:
    radians = math.radians(degrees)
    return [math.cos(radians), math.sin(radians), 0.0]


def _ids():
    counter = itertools.count(1)
    return lambda: f"new-{next(counter)}"


def _kinds(match):
    return sorted((e.kind, e.node_id, e.related_node_id) for e in match.events)


@pytest.mark.parametrize("seed", range(40))
def test_max_weight_assignment_finds_the_best_total(seed):
    rng = random.Random(seed)
    rows, cols = rng.randint(1, 6), rng.randint(1, 6)
    weights = [[rng.choice([0.0, round(rng.uniform(0.9, 1.0), 3)]) for _ in range(cols)] for _ in range(rows)]
    pairs = max_weight_assignment(weights)
    assert len({r for r, _ in pairs}) == len({c for _, c in pairs}) == len(pairs)
    if rows <= cols:
        best = max(sum(weights[r][p[r]] for r in range(rows)) for p in itertools.permutations(range(cols), rows))
    else:
        best = max(sum(weights[p[c]][c] for c in range(cols)) for p in itertools.permutations(range(rows), cols))
    assert sum(weights[r][c] for r, c in pairs) == pytest.approx(best)


def test_a_cold_refit_keeps_a_close_node_and_refuses_a_neighbour():
    nodes = [TopicNode("a", "active", _at(0)), TopicNode("b", "active", _at(60))]
    clusters = [FitCluster(1, _at(5), "close to a"), FitCluster(2, _at(85), "neighbour of b")]

    match = match_fit(clusters, nodes, fit_mode="cold", policy=POLICY, new_node_id=_ids())

    assert match.links[1].node_id == "a"
    assert match.links[1].match_kind == "matched"
    assert match.links[1].match_cosine == pytest.approx(math.cos(math.radians(5)))
    assert match.links[2].match_kind == "new"
    assert [n.name for n in match.new_nodes] == ["neighbour of b"]
    assert match.updates["a"].status == "active"
    assert match.updates["b"].status == "dormant"
    assert match.updates["b"].absent_cold_refits == 1
    assert _kinds(match) == [("created", "new-1", None), ("dormant", "b", None)]


def test_two_clusters_on_one_node_split_and_the_closer_keeps_it():
    nodes = [TopicNode("a", "active", _at(0))]
    clusters = [FitCluster(1, _at(15)), FitCluster(2, _at(3))]

    match = match_fit(clusters, nodes, fit_mode="cold", policy=POLICY, new_node_id=_ids())

    assert match.links[2].node_id == "a"
    assert match.links[1].node_id == "new-1"
    assert _kinds(match) == [("created", "new-1", None), ("split", "new-1", "a")]


def test_one_cluster_on_two_nodes_merges_the_farther_node():
    nodes = [TopicNode("a", "active", _at(0)), TopicNode("b", "active", _at(14))]
    clusters = [FitCluster(1, _at(4))]

    match = match_fit(clusters, nodes, fit_mode="cold", policy=POLICY, new_node_id=_ids())

    assert match.links[1].node_id == "a"
    assert match.updates["b"].status == "dormant"
    assert _kinds(match) == [("merged", "b", "a")]


def test_a_dormant_node_retires_on_its_second_unmatched_cold_refit_and_reactivates_before():
    dormant = TopicNode("a", "dormant", _at(0), absent_cold_refits=1)

    retired = match_fit([FitCluster(1, _at(90))], [dormant], fit_mode="cold", policy=POLICY, new_node_id=_ids())
    assert retired.updates["a"].status == "retired"
    assert ("retired", "a", None) in _kinds(retired)

    back = match_fit([FitCluster(1, _at(2))], [dormant], fit_mode="cold", policy=POLICY, new_node_id=_ids())
    assert back.links[1].node_id == "a"
    assert back.updates["a"].status == "active"
    assert back.updates["a"].absent_cold_refits == 0
    assert _kinds(back) == [("reactivated", "a", None)]


def test_a_warm_refit_carries_nodes_creates_new_ones_and_never_retires():
    nodes = [
        TopicNode("a", "active", _at(0)),
        TopicNode("b", "active", _at(90)),
        TopicNode("c", "dormant", _at(180), absent_cold_refits=1),
    ]
    clusters = [FitCluster(1, _at(30), carried_node_id="a"), FitCluster(7, _at(270), "grown")]

    match = match_fit(clusters, nodes, fit_mode="warm", policy=POLICY, new_node_id=_ids())

    assert match.links[1].node_id == "a"
    assert match.links[1].match_kind == "warm"
    assert match.links[7].match_kind == "new"
    assert match.updates["b"].status == "dormant"
    assert match.updates["b"].absent_cold_refits == 0
    assert match.updates["c"].status == "dormant"
    assert match.updates["c"].absent_cold_refits == 1
    assert _kinds(match) == [("created", "new-1", None), ("dormant", "b", None)]


def test_a_node_from_another_embedding_space_is_never_matched():
    old_space = TopicNode("a", "active", _at(0), comparable=False)

    match = match_fit([FitCluster(1, _at(0), "same direction")], [old_space], fit_mode="cold", policy=POLICY,
                      new_node_id=_ids())

    assert match.links[1].match_kind == "new"
    assert match.updates["a"].status == "dormant"
    dormant = [e for e in match.events if e.node_id == "a"]
    assert [(e.kind, e.after["reason"]) for e in dormant] == [("dormant", "embedding_changed")]


def test_a_warm_refit_merging_a_node_into_a_carried_cluster_names_the_survivor():
    nodes = [TopicNode("a", "active", _at(0)), TopicNode("b", "active", _at(12))]

    match = match_fit([FitCluster(1, _at(6), carried_node_id="a")], nodes, fit_mode="warm", policy=POLICY,
                      new_node_id=_ids())

    assert match.links[1].node_id == "a"
    assert _kinds(match) == [("merged", "b", "a")]
