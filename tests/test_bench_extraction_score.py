import json
from pathlib import Path

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.score import score

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"


def _perfect_result(truth):
    return ArmResult(
        nodes=[json.loads(json.dumps(n)) for n in truth["nodes"]],
        edges=[json.loads(json.dumps(e)) for e in truth["edges"]],
        input_tokens=0,
        output_tokens=0,
        calls=0,
        seconds=1.0,
        model=None,
    )


def test_perfect_arm_scores_one():
    docs, truth = load_corpus(_ROOT)
    board = score(_perfect_result(truth), truth, docs)
    assert board.node_f1_exact == 1.0
    assert board.edge_f1 == 1.0


def test_missing_half_the_edges_halves_recall_not_precision():
    docs, truth = load_corpus(_ROOT)
    result = _perfect_result(truth)
    result.edges = result.edges[: len(result.edges) // 2]
    board = score(result, truth, docs)
    assert board.edge_precision == 1.0
    assert 0.4 < board.edge_recall < 0.6


def test_relaxed_node_match_forgives_a_wrong_slug():
    docs, truth = load_corpus(_ROOT)
    result = _perfect_result(truth)
    for node in result.nodes:
        node["id"] = node["id"].replace(":", ":x-")  # every id now wrong
    board = score(result, truth, docs)
    assert board.node_f1_exact == 0.0
    assert board.node_f1_relaxed == 1.0  # names still match -> "found it, mis-IDed it"
