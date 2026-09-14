from pathlib import Path

from scripts.bench_extraction.corpus import load_corpus
from scripts.bench_extraction.noise import inject

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"


def test_noise_changes_text_but_not_fact_identity():
    docs, truth = load_corpus(_ROOT)
    noised, noised_truth = inject(docs, truth, seed=7)

    assert [d.doc_id for d in noised] == [d.doc_id for d in docs]
    assert any(n.text != o.text for n, o in zip(noised, docs))
    assert {n["id"] for n in noised_truth["nodes"]} == {n["id"] for n in truth["nodes"]}
    assert {(e["src"], e["type"], e["dst"]) for e in noised_truth["edges"]} == {
        (e["src"], e["type"], e["dst"]) for e in truth["edges"]
    }


def test_ground_truth_quotes_are_re_derived_against_the_noised_text():
    docs, truth = load_corpus(_ROOT)
    noised, noised_truth = inject(docs, truth, seed=7)
    by_id = {d.doc_id: d for d in noised}

    for fact in [*noised_truth["nodes"], *noised_truth["edges"]]:
        for entry in fact.get("evidence") or []:
            doc = by_id.get(entry["doc_id"])
            if doc is None:
                continue
            # A ground-truth quote that no longer occurs in its own document
            # would make every arm look broken for the harness's reasons.
            assert entry["quote"] in doc.text


def test_injection_is_deterministic_for_a_seed():
    docs, truth = load_corpus(_ROOT)
    a, _ = inject(docs, truth, seed=7)
    b, _ = inject(docs, truth, seed=7)
    assert [d.text for d in a] == [d.text for d in b]


def test_evidence_survival_rate_is_high_on_the_real_fixture():
    """Merely asserting surviving quotes are substrings is satisfiable by
    dropping everything -- an empty ``kept`` list passes that trivially.
    This checks the SURVIVAL RATE itself, on the real fixture, so a
    relocation strategy that quietly thins out the tier gets caught here
    rather than downstream where it would just look like a bad F1 score.
    """
    docs, truth = load_corpus(_ROOT)
    original_total = sum(len(f.get("evidence") or []) for f in [*truth["nodes"], *truth["edges"]])
    assert original_total > 0

    _, noised_truth = inject(docs, truth, seed=7)
    survival = noised_truth["evidence_survival"]

    assert survival["total"] == original_total
    survived_total = sum(len(f.get("evidence") or []) for f in [*noised_truth["nodes"], *noised_truth["edges"]])
    assert survival["survived"] == survived_total

    # The 80% floor Task 9's runner guard checks for -- exercised directly
    # here against the real fixture rather than only against a synthetic one.
    assert survival["rate"] >= 0.8, f"only {survival['rate']:.1%} of evidence survived noising"


def test_evidence_survival_is_reported_per_seed_not_accumulated_globally():
    """A second call with a different seed must not be influenced by (or
    pollute) a prior call's survival bookkeeping -- each ``inject`` call
    computes its own counts from scratch."""
    docs, truth = load_corpus(_ROOT)
    _, first = inject(docs, truth, seed=1)
    _, second = inject(docs, truth, seed=2)

    assert first["evidence_survival"]["total"] == second["evidence_survival"]["total"]
