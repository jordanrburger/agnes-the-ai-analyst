"""Pin the Jev stage port to the numbers the spike actually measured.

Replays a frozen Haiku run and the Jev verdicts recorded against it
(tests/fixtures/eval/jev_replay/) through the ported stage code and the
bench's own `score()`. No network, no keys, no SDK. If one of these numbers
moves, the port no longer computes what was measured -- that is a finding to
explain, not a threshold to loosen.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.score import score
from scripts.bench_extraction.stages import jev as J

_ROOT = Path(__file__).resolve().parents[1]
_FIX = _ROOT / "tests/fixtures/eval/jev_replay"
_CORPUS = _ROOT / "tests/fixtures/eval/planted_corpus_small"


def _verdicts(name: str) -> dict[str, dict]:
    return {r["key"]: r for r in map(json.loads, (_FIX / name).read_text(encoding="utf-8").splitlines())}


@pytest.fixture(scope="module")
def run():
    docs, truth = load_corpus(_CORPUS)
    base = ArmResult(**json.loads((_FIX / "haiku_result.json").read_text(encoding="utf-8")))
    return {
        "docs": docs,
        "truth": truth,
        "base": base,
        "gate": _verdicts("gate_verdicts.jsonl"),
        "pairs": _verdicts("pair_verdicts.jsonl"),
    }


def _board(run, result):
    return score(result, run["truth"], run["docs"])


def test_the_claims_rebuilt_here_are_the_ones_jev_was_sent(run):
    """Every claim this code builds must be the one Jev was actually asked --
    word for word, against the same document. Comparing only edge keys would
    let a reworded gloss drift silently: the recorded verdicts would then
    describe questions this code no longer asks, and every number pinned
    below would still pass while measuring something else."""
    sent = json.loads((_FIX / "claims_sent.json").read_text(encoding="utf-8"))
    assert J.edge_claims(run["base"], run["docs"]) == sent
    assert {c["key"] for c in sent} == set(run["gate"]), "one recorded verdict per claim sent"


def test_haiku_alone(run):
    b = _board(run, run["base"])
    assert (b.edge_precision, b.edge_recall, b.edge_f1) == pytest.approx((0.317, 0.464, 0.377), abs=5e-4)


def test_gate_at_the_pre_registered_threshold(run):
    """As RECORDED: the spike gated the corpus-merged result, so each edge key
    was judged against its first cited document only (see edge_claims)."""
    b = _board(run, J.apply_gate(run["base"], run["gate"], 0.5))
    assert (b.edge_precision, b.edge_recall, b.edge_f1) == pytest.approx((0.429, 0.429, 0.429), abs=5e-4)


def test_gate_per_citation_as_the_adapter_applies_it(run):
    """What the bench's adapter computes on this sample. It gates per document,
    so every citation is judged against its own document. Four of the recorded
    run's 41 edge keys cite more than one document; the recorded run judged each
    only against its first, and the six citations it never judged are frozen in
    gate_verdicts_other_citations.jsonl. One flips: an edge its first document
    does not state (0.22) and another does (0.95) -- dropped as recorded, kept
    per citation. That edge is counted false only because its id is spelled
    differently from the answer key's (#2957), so precision dips and recall
    holds."""
    other = {
        (r["key"], r["doc_id"]): r["supported"]
        for r in map(
            json.loads, (_FIX / "gate_verdicts_other_citations.jsonl").read_text(encoding="utf-8").splitlines()
        )
    }
    first: dict[str, str | None] = {}
    for e in run["base"].edges:
        first.setdefault(J.edge_key(e), ((e.get("evidence") or [{}])[0]).get("doc_id"))

    def own_verdict(e: dict) -> float:
        key, doc = J.edge_key(e), ((e.get("evidence") or [{}])[0]).get("doc_id")
        return run["gate"][key]["supported"] if doc == first[key] else other[(key, doc)]

    kept = [e for e in run["base"].edges if own_verdict(e) >= 0.5]
    b = _board(run, ArmResult(**{**run["base"].__dict__, "edges": kept}))
    assert (b.edge_precision, b.edge_recall, b.edge_f1) == pytest.approx((0.414, 0.429, 0.421), abs=5e-4)
    lines = (_FIX / "gate_verdicts_other_citations.jsonl").read_text(encoding="utf-8").splitlines()
    assert {json.loads(line)["model"] for line in lines} == {J.MODEL}


def _clusters(mapping: dict[str, str]) -> list[set[str]]:
    out: dict[str, set[str]] = {}
    for member, canonical in mapping.items():
        out.setdefault(canonical, {canonical}).add(member)
    return list(out.values())


_OSPREY = "engagement:osprey-fulfillment-group-ai-value-backlog"
_VANTABLE = "engagement:vantable-systems-ai-value-backlog"


def test_single_linkage_chains_two_clients_engagements(run):
    """The measured failure of the pre-registered policy, pinned so that
    changing it is a decision rather than an accident."""
    mapping = J.merge_map(run["base"], run["pairs"], 0.75, linkage="single")
    assert any({_OSPREY, _VANTABLE} <= c for c in _clusters(mapping))
    b = _board(run, J.apply_merges(run["base"], mapping))
    assert (b.edge_f1, b.node_f1_relaxed) == pytest.approx((0.393, 0.400), abs=5e-4)
    alone = _board(run, run["base"])
    assert b.er_under_merge == 0.0 < b.er_over_merge
    assert b.er_collapse < 1.0
    assert alone.er_collapse == 0.0
    assert b.er_conflict_rate_per_1000_docs > alone.er_conflict_rate_per_1000_docs


def test_complete_linkage_keeps_them_apart_and_resolves_the_planted_trap(run):
    mapping = J.merge_map(run["base"], run["pairs"], 0.75, linkage="complete")
    assert not any({_OSPREY, _VANTABLE} <= c for c in _clusters(mapping)), "no over-merge"
    trap = run["truth"]["planted_elements"]["traps"]["entity_resolution"]
    assert mapping.get(trap["variant_id"], trap["variant_id"]) == mapping.get(
        trap["canonical_id"], trap["canonical_id"]
    ), "the planted entity-resolution trap is an expected merge"
    b = _board(run, J.apply_merges(run["base"], mapping))
    assert (b.edge_f1, b.node_f1_relaxed) == pytest.approx((0.375, 0.435), abs=5e-4)
    alone = _board(run, run["base"])
    assert (b.er_under_merge, b.er_over_merge, b.er_collapse) == (0.0, 0.0, 1.0)
    assert alone.er_under_merge == 1.0
    assert b.node_f1_relaxed > alone.node_f1_relaxed
    assert b.er_purity > alone.er_purity


def test_gate_then_complete_adjudication_is_no_better_than_the_gate(run):
    mapping = J.merge_map(run["base"], run["pairs"], 0.75, linkage="complete")
    b = _board(run, J.apply_merges(J.apply_gate(run["base"], run["gate"], 0.5), mapping))
    assert b.edge_f1 == pytest.approx(0.429, abs=5e-4)


def test_every_verdict_came_from_the_pinned_model(run):
    models = {v.get("model") for v in (*run["gate"].values(), *run["pairs"].values())}
    assert models == {J.MODEL}
