import json
from pathlib import Path

import pytest

from scripts.bench_extraction.arms.base import ArmResult, merge
from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.errors import BenchError
from scripts.bench_extraction.score import Scoreboard, _entities, _er_collapse, score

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


def test_perfect_arm_scores_one_on_every_metric():
    """Covers attr_accuracy, evidence_validity, fabrication_trap_passed and
    er_collapse -- the four Scoreboard fields that had zero test coverage,
    including the one metric that a last-wins `{id: ...}` dict silently
    breaks (attr_accuracy: ground_truth.json stores claim-rows, not
    entities, so a node's attributes are spread across several rows sharing
    one id -- see the score.py module docstring and `_entities`).
    """
    docs, truth = load_corpus(_ROOT)
    result = _perfect_result(truth)
    board = score(result, truth, docs)

    assert board.node_f1_exact == 1.0
    assert board.edge_f1 == 1.0
    assert board.er_collapse == 1.0
    assert board.fabrication_trap_passed is True

    # Every attribute the ground truth carries scores 1.0 for a perfect arm.
    # Folding claim-rows by id (CRITICAL 1) is what makes this true: an
    # unfolded, last-wins `{id: ...}` dict reports 0.0 on attributes such as
    # `org`/`title`/`sow_date` that only live on a row other than whichever
    # one happened to sort last for that id.
    assert board.attr_accuracy, "expected at least one attribute to be scored"
    for attr, accuracy in board.attr_accuracy.items():
        assert accuracy == 1.0, f"attr {attr!r} scored {accuracy}, expected 1.0"

    # evidence_validity has a real, expected ceiling below 1.0 -- do NOT
    # "fix" this number. Two of the fixture's 47 planted evidence quotes
    # begin with a literal `"` character, which production's
    # `_is_meaningful_quote` structurally rejects (it requires a leading
    # word character). The fixture is a content-hashed, frozen artifact
    # (`doc_id` derives from it), so it cannot be edited to dodge this --
    # the ceiling is handled by a later task, not this one.
    assert board.evidence_count == 47
    assert board.evidence_validity == pytest.approx(45 / 47, abs=1e-9)


def test_merge_combines_per_document_results():
    a = ArmResult(
        nodes=[{"id": "person:a"}],
        edges=[{"src": "person:a", "type": "knows", "dst": "person:b"}],
        input_tokens=10,
        output_tokens=5,
        cache_read_tokens=100,
        cache_creation_tokens=50,
        calls=1,
        seconds=0.5,
        model="claude-x",
        skipped=False,
    )
    b = ArmResult(
        nodes=[{"id": "person:b"}],
        edges=[],
        input_tokens=20,
        output_tokens=7,
        cache_read_tokens=200,
        cache_creation_tokens=0,
        calls=1,
        seconds=0.75,
        model=None,
        skipped=True,
    )

    merged = merge([a, b])

    assert merged.nodes == [{"id": "person:a"}, {"id": "person:b"}]
    assert merged.edges == [{"src": "person:a", "type": "knows", "dst": "person:b"}]
    assert merged.input_tokens == 30
    assert merged.output_tokens == 12
    assert merged.cache_read_tokens == 300
    assert merged.cache_creation_tokens == 50
    assert merged.calls == 2
    assert merged.seconds == pytest.approx(1.25)
    assert merged.model == "claude-x"  # first non-None model wins
    # `skipped` on the merged result is a per-document flag, not an
    # aggregate -- `skipped_docs` is the count merge() must not drop
    # (ADDITION B): one arm's routing rate is the only figure it reports.
    assert merged.skipped_docs == 1


def test_entities_gives_unkeyed_rows_singleton_folds():
    """Open Finding 1: `_entities`'s fold key was `r.get("id")` with no guard
    against a falsy id, so every id-less row collapsed into ONE entity --
    `type` frozen at the first row's value (`setdefault` never updates an
    existing entry) while `attrs` was silently overwritten by the last row's
    values (`dict.update` does). Two unrelated, differently-typed nodes that
    both lack an `id` must survive folding as two distinct entities with
    their own type and attrs intact, not merge into one type-corrupted node.
    """
    nodes = [
        {"type": "person", "attrs": {"name": "Alice"}},
        {"type": "company", "attrs": {"name": "Acme Corp"}},
    ]

    entities = _entities(nodes)

    assert len(entities) == 2
    by_type = {e["type"]: e for e in entities}
    assert set(by_type) == {"person", "company"}
    assert by_type["person"]["attrs"] == {"name": "Alice"}
    assert by_type["company"]["attrs"] == {"name": "Acme Corp"}


def test_er_collapse_catches_true_duplicates_under_distinct_ids():
    """Open Finding 2 regression: round 1 removed `_er_collapse`'s id-suffix
    fallback so it now calls `_node_name` and skips nodes it cannot name --
    but that fix had no negative test, so a future refactor could reinstate
    the id fallback without anything failing. Three `finding` nodes (the
    ontology's `finding` type has no `name` attr, only `finding_type` and
    `text`) sharing identical `text` under three distinct ids is exactly the
    entity-resolution collapse this metric exists to catch: an id-suffix
    fallback would score these as three singleton groups (1.0, "no collapse
    detected"), which is the bug round 1 removed. Naming by `text` instead
    correctly folds them into one 3-member group.
    """
    nodes = [
        {
            "id": "finding:1",
            "type": "finding",
            "attrs": {"finding_type": "risk", "text": "Legacy EDI integration is a single point of failure."},
        },
        {
            "id": "finding:2",
            "type": "finding",
            "attrs": {"finding_type": "risk", "text": "Legacy EDI integration is a single point of failure."},
        },
        {
            "id": "finding:3",
            "type": "finding",
            "attrs": {"finding_type": "risk", "text": "Legacy EDI integration is a single point of failure."},
        },
    ]

    assert _er_collapse(nodes) < 1.0


def test_scoreboard_carries_the_per_document_skipped_flag():
    """Finding 4: a crashed document is passed to `score()` as
    `ArmResult(skipped=True)`. Before this fix `Scoreboard` had no `skipped`
    field at all, so a crashed document rendered identically to a
    legitimate 0.000 in the per-document table -- exactly what that table
    exists to stop hiding."""
    docs, truth = load_corpus(_ROOT)
    crashed = ArmResult(skipped=True)
    board = score(crashed, truth, docs[:1])
    assert board.skipped is True

    board_ok = score(_perfect_result(truth), truth, docs)
    assert board_ok.skipped is False


def test_fabrication_trap_count_distinguishes_no_trap_from_a_passed_trap():
    """Finding 2: `fabrication_trap_passed` is vacuously `True` both when the
    arm avoided every fabricated quote AND when truth carried no
    fabrication trap at all. `fabrication_trap_count` is what lets a
    downstream report tell those two cases apart, the same way
    `evidence_count` already does for `evidence_validity`."""
    docs, truth = load_corpus(_ROOT)
    no_trap_truth = {**truth, "prepared_false_claims": []}
    board = score(_perfect_result(truth), no_trap_truth, docs)
    assert board.fabrication_trap_passed is True
    assert board.fabrication_trap_count == 0

    trapped_truth = {
        **truth,
        "prepared_false_claims": [{"claim_key": "trap-1", "doc_id": docs[0].doc_id, "quote": "a fabricated quote"}],
    }
    board = score(_perfect_result(truth), trapped_truth, docs)
    assert board.fabrication_trap_passed is True
    assert board.fabrication_trap_count == 1


def test_score_raises_a_clean_error_on_a_gold_file_missing_a_required_bucket():
    """Finding 5/9: `score()` used to index `truth["nodes"]`/`truth["edges"]`
    directly, so a hand-authored gold file missing either bucket exited with
    an uncaught `KeyError` instead of a clean, user-facing failure."""
    docs, truth = load_corpus(_ROOT)
    result = _perfect_result(truth)

    missing_edges = {"nodes": truth["nodes"]}
    with pytest.raises(BenchError, match="edges"):
        score(result, missing_edges, docs)

    missing_nodes = {"edges": truth["edges"]}
    with pytest.raises(BenchError, match="nodes"):
        score(result, missing_nodes, docs)


def test_scoreboard_skipped_field_defaults_false():
    assert Scoreboard().skipped is False
