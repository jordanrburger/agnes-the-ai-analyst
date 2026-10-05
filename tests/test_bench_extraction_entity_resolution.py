import copy
from pathlib import Path

import pytest

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.report import score_per_document
from scripts.bench_extraction.score import Scoreboard, _trap_merges, score

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"

_CANONICAL = "client:corundum-foods"
_VARIANT = "client:corundum-foods-inc"
_VANTABLE = "engagement:vantable-systems-ai-value-backlog"
_OSPREY = "engagement:osprey-fulfillment-group-ai-value-backlog"

_HIGHER_IS_BETTER = (
    "node_precision",
    "node_recall",
    "node_f1_exact",
    "node_f1_relaxed",
    "edge_precision",
    "edge_recall",
    "edge_f1",
    "er_collapse",
    "er_purity",
)
_LOWER_IS_BETTER = ("er_under_merge", "er_over_merge", "er_conflict_rate_per_1000_docs", "er_orphan_rate")


@pytest.fixture(scope="module")
def corpus():
    return load_corpus(_ROOT)


def _result(nodes, edges):
    return ArmResult(nodes=copy.deepcopy(nodes), edges=copy.deepcopy(edges), seconds=1.0)


def _perfect(truth):
    return _result(truth["nodes"], truth["edges"])


def _merged(result, mapping):
    def canon(node_id):
        return mapping.get(node_id, node_id)

    return ArmResult(
        nodes=[{**n, "id": canon(n["id"])} for n in result.nodes],
        edges=[
            {**e, "src": canon(e["src"]), "dst": canon(e["dst"])}
            for e in result.edges
            if canon(e["src"]) != canon(e["dst"]) or e["src"] == e["dst"]
        ],
        seconds=result.seconds,
    )


def _assert_never_lower(after: Scoreboard, before: Scoreboard):
    for name in _HIGHER_IS_BETTER:
        assert getattr(after, name) >= getattr(before, name) - 1e-9, name
    for name in _LOWER_IS_BETTER:
        assert getattr(after, name) <= getattr(before, name) + 1e-9, name
    for attr, accuracy in before.attr_accuracy.items():
        assert after.attr_accuracy[attr] >= accuracy - 1e-9, attr


def test_trap_manifest_maps_each_variant_to_its_canonical(corpus):
    _, truth = corpus
    assert _trap_merges(truth) == {_VARIANT: _CANONICAL}
    assert _trap_merges({"nodes": [], "edges": []}) == {}


def test_resolving_the_planted_trap_lowers_no_score(corpus):
    docs, truth = corpus
    unresolved = _perfect(truth)
    resolved = _merged(unresolved, {_VARIANT: _CANONICAL})

    before = score(unresolved, truth, docs)
    after = score(resolved, truth, docs)

    assert before.node_f1_exact == after.node_f1_exact == 1.0
    assert before.node_f1_relaxed == after.node_f1_relaxed == 1.0
    assert before.edge_f1 == after.edge_f1 == 1.0
    _assert_never_lower(after, before)
    assert after.er_collapse == 1.0
    assert before.er_under_merge == 1.0
    assert before.er_collapse == 0.0


def test_resolving_the_trap_does_not_lower_a_partial_arms_scores(corpus):
    docs, truth = corpus
    keep = {
        _CANONICAL,
        _VARIANT,
        "engagement:corundum-foods-sell-side-it-due-diligence",
        "client:vantable-systems",
    }
    nodes = [n for n in truth["nodes"] if n["id"] in keep]
    edges = [e for e in truth["edges"] if e["src"] in keep and e["dst"] in keep]
    unresolved = _result(nodes, edges)
    resolved = _merged(unresolved, {_VARIANT: _CANONICAL})

    _assert_never_lower(score(resolved, truth, docs), score(unresolved, truth, docs))


def test_an_edge_to_the_variant_spelling_scores_as_the_canonical_edge(corpus):
    docs, truth = corpus
    engagement = "engagement:corundum-foods-sell-side-it-due-diligence"
    canonical_edge = {"src": engagement, "type": "for_client", "dst": _CANONICAL}
    variant_edge = {**canonical_edge, "dst": _VARIANT}

    spelled_canonical = score(_result([], [canonical_edge]), truth, docs)
    spelled_variant = score(_result([], [variant_edge]), truth, docs)

    assert spelled_variant.edge_recall == spelled_canonical.edge_recall > 0.0
    assert spelled_variant.edge_precision == spelled_canonical.edge_precision == 1.0


def test_the_survivors_spelling_does_not_decide_credit(corpus):
    docs, truth = corpus
    unresolved = _perfect(truth)
    keeps_canonical = _merged(unresolved, {_VARIANT: _CANONICAL})
    keeps_variant = _merged(unresolved, {_CANONICAL: _VARIANT})

    a = score(keeps_canonical, truth, docs)
    b = score(keeps_variant, truth, docs)

    assert (a.node_f1_exact, a.node_f1_relaxed, a.edge_f1) == (b.node_f1_exact, b.node_f1_relaxed, b.edge_f1)
    assert (a.node_f1_exact, a.edge_f1) == (1.0, 1.0)
    assert a.er_collapse == b.er_collapse == 1.0


def test_merging_two_different_clients_engagements_lowers_the_er_score(corpus):
    docs, truth = corpus
    clean = _merged(_perfect(truth), {_VARIANT: _CANONICAL})
    over_merged = _merged(clean, {_OSPREY: _VANTABLE})

    good = score(clean, truth, docs)
    bad = score(over_merged, truth, docs)

    assert good.er_over_merge == 0.0
    assert bad.er_over_merge > 0.0
    assert bad.er_collapse < good.er_collapse == 1.0
    assert bad.node_f1_exact < good.node_f1_exact


def _same_name_pair(truth, *, merge):
    def row(truth_id, doc_suffix):
        source = next(n for n in truth["nodes"] if n["id"] == truth_id and n["attrs"].get("name"))
        evidence = [e for e in source["evidence"]][:1]
        assert evidence[0]["doc_id"].endswith(doc_suffix)
        return {
            "id": truth_id,
            "type": "engagement",
            "attrs": {"name": "AI Value Backlog"},
            "evidence": evidence,
        }

    rows = [row(_VANTABLE, "6227"), row(_OSPREY, "4735")]
    if merge:
        rows[1]["id"] = rows[0]["id"]
    return _result(rows, [])


def test_a_name_collision_is_not_rewarded_and_a_wrong_merge_of_it_is_penalised(corpus):
    docs, truth = corpus
    kept_apart = score(_same_name_pair(truth, merge=False), truth, docs)
    wrongly_merged = score(_same_name_pair(truth, merge=True), truth, docs)

    assert kept_apart.er_over_merge == 0.0
    assert kept_apart.er_collapse == 1.0
    assert wrongly_merged.er_over_merge > 0.0
    assert wrongly_merged.er_collapse < kept_apart.er_collapse


def test_er_scores_are_one_for_an_empty_arm_without_traps_or_names():
    board = score(ArmResult(), {"nodes": [], "edges": []}, [])
    assert (board.er_under_merge, board.er_over_merge, board.er_collapse) == (0.0, 0.0, 1.0)


def test_resolving_the_trap_raises_purity_and_cuts_orphans(corpus):
    docs, truth = corpus
    unresolved = score(_perfect(truth), truth, docs)
    resolved = score(_merged(_perfect(truth), {_VARIANT: _CANONICAL}), truth, docs)

    assert resolved.er_purity > unresolved.er_purity
    assert resolved.er_purity == 1.0
    assert resolved.er_orphan_rate < unresolved.er_orphan_rate
    assert resolved.er_conflict_rate_per_1000_docs == unresolved.er_conflict_rate_per_1000_docs


def test_a_wrong_merge_that_makes_attributes_disagree_raises_the_conflict_rate(corpus):
    docs, truth = corpus
    base = _merged(_perfect(truth), {_VARIANT: _CANONICAL})
    for node in base.nodes:
        if node["id"] == _OSPREY and node["attrs"].get("name"):
            node["attrs"]["sow_date"] = "2026-02-01"
    wrong = _merged(base, {_OSPREY: _VANTABLE})

    assert (
        score(wrong, truth, docs).er_conflict_rate_per_1000_docs
        > score(base, truth, docs).er_conflict_rate_per_1000_docs
    )


def test_a_correct_merge_whose_names_differ_is_not_a_conflict(corpus):
    docs, truth = corpus
    unresolved = score(_perfect(truth), truth, docs)
    resolved = score(_merged(_perfect(truth), {_VARIANT: _CANONICAL}), truth, docs)
    assert resolved.er_conflict_rate_per_1000_docs == unresolved.er_conflict_rate_per_1000_docs


def test_per_document_boards_see_the_trap_manifest(corpus):
    docs, truth = corpus
    variant_doc_id = next(d["doc_id"] for d in truth["documents"] if d.get("doc_key") == "trap-er-corundum-variant")
    variant_doc = next(d for d in docs if d.doc_id == variant_doc_id)
    resolved_in_that_doc = ArmResult(
        nodes=[
            {
                "id": _CANONICAL,
                "type": "client",
                "attrs": {"name": "Corundum Foods, Inc."},
                "evidence": [{"doc_id": variant_doc_id, "quote": "x"}],
            }
        ]
    )
    per_doc = [resolved_in_that_doc if d is variant_doc else ArmResult() for d in docs]

    boards = score_per_document({"m": per_doc}, truth, docs)

    assert boards["m"][variant_doc_id].node_f1_exact == 1.0
    assert boards["m"][variant_doc_id].node_f1_relaxed == 1.0


def test_scoreboard_er_fields_default_to_a_clean_state():
    board = Scoreboard()
    assert (board.er_under_merge, board.er_over_merge) == (0.0, 0.0)
    assert board.er_purity is None
    assert board.er_orphan_rate is None


def test_report_renders_the_entity_resolution_section(tmp_path):
    from scripts.bench_extraction.report import write_report

    board = Scoreboard(docs=1, er_collapse=0.917, er_under_merge=0.0, er_over_merge=0.083, er_purity=None)
    out = write_report({"m": board}, {"tier": "t"}, tmp_path)
    text = out.read_text(encoding="utf-8")
    assert "## Entity resolution" in text
    assert "| m | 0.917 | 0.000 | 0.083 | n/a | n/a | n/a |" in text


def _two_client_truth(*, same_name=False, same_doc=False):
    names = ("Alpha Corp", "Alpha Corp") if same_name else ("Alpha Corp", "Beta Corp")
    docs = ("document:aaaa", "document:aaaa") if same_doc else ("document:aaaa", "document:bbbb")
    return {
        "nodes": [
            {
                "id": f"engagement:{label}",
                "type": "engagement",
                "attrs": {"name": name},
                "evidence": [{"doc_id": doc, "quote": "q"}],
            }
            for label, name, doc in zip("ab", names, docs, strict=True)
        ],
        "edges": [],
    }


def test_purity_drops_when_one_predicted_entity_holds_two_truth_entities():
    truth = _two_client_truth()
    rows = copy.deepcopy(truth["nodes"])
    rows[1]["id"] = rows[0]["id"]

    wrong = score(_result(rows, []), truth, [])
    right = score(_result(truth["nodes"], []), truth, [])

    assert right.er_purity == 1.0
    assert wrong.er_purity < 1.0
    assert wrong.er_over_merge > 0.0


def test_purity_stays_one_for_a_trap_variant_merged_into_its_canonical(corpus):
    docs, truth = corpus
    resolved = score(_merged(_perfect(truth), {_VARIANT: _CANONICAL}), truth, docs)
    assert resolved.er_purity == 1.0


def test_a_same_name_same_document_collision_is_seen_through_merged_from():
    from scripts.bench_extraction.stages import jev as J

    truth = _two_client_truth(same_name=True, same_doc=True)
    unmerged = _result(truth["nodes"], [])
    merged = J.apply_merges(unmerged, {"engagement:b": "engagement:a"})

    assert merged.nodes[1]["merged_from"] == "engagement:b"
    assert "merged_from" not in merged.nodes[0]

    kept_apart = score(unmerged, truth, [])
    wrongly_merged = score(merged, truth, [])

    assert kept_apart.er_over_merge == 0.0
    assert wrongly_merged.er_over_merge > 0.0
    assert wrongly_merged.er_collapse < 1.0


def test_a_merge_that_corrects_a_misidentified_row_is_not_an_over_merge():
    truth = _two_client_truth()
    beta = copy.deepcopy(truth["nodes"][1])
    corrected = {**copy.deepcopy(beta), "merged_from": "engagement:a"}

    board = score(_result([truth["nodes"][0], beta, corrected], []), truth, [])

    assert board.er_over_merge == 0.0
    assert board.er_collapse == 1.0


def test_a_wrong_merge_of_a_misnamed_row_is_seen_through_its_evidence():
    truth = _two_client_truth()
    alpha = copy.deepcopy(truth["nodes"][0])
    misnamed_beta = {
        **copy.deepcopy(truth["nodes"][1]),
        "id": "engagement:a",
        "attrs": {"name": "Alpha Corp"},
        "merged_from": "engagement:b",
    }

    board = score(_result([alpha, misnamed_beta], []), truth, [])

    assert board.er_over_merge > 0.0
    assert board.er_collapse < 1.0


def test_apply_merges_keeps_the_first_original_id_through_a_chain():
    from scripts.bench_extraction.stages import jev as J

    result = _result([{"id": "e:old", "type": "engagement"}], [])
    once = J.apply_merges(result, {"e:old": "e:mid"})
    twice = J.apply_merges(once, {"e:mid": "e:new"})
    assert twice.nodes[0]["id"] == "e:new"
    assert twice.nodes[0]["merged_from"] == "e:old"
