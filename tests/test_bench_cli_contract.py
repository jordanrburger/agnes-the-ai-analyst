import json
from pathlib import Path

import pytest
import yaml

from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.documents import load_document_corpus

_REPO = Path(__file__).resolve().parents[1]


def test_no_default_corpus_path_escapes_the_repo():
    """Real documents never live in this repo — it is the public distribution.
    A convenience default pointing outside it is how a leak starts."""
    source = (_REPO / "scripts/bench_extraction/__main__.py").read_text(encoding="utf-8")
    for marker in ("/Users/", "/home/", "C:\\"):
        assert marker not in source, f"absolute local path {marker!r} in the CLI"


def test_shipped_registry_declares_only_public_model_identifiers():
    reg = yaml.safe_load((_REPO / "scripts/bench_extraction/models.yaml").read_text(encoding="utf-8"))
    for key, entry in (reg.get("models") or {}).items():
        blob = " ".join(str(v) for v in entry.values())
        for marker in ("/Users/", "/home/", "http://", "internal"):
            assert marker not in blob, f"model {key!r} carries a non-public reference"


def test_corpus_argument_is_required_on_every_subcommand():
    """`gold verify` needs the documents too: accept() checks every quote
    against the production gate, which cannot run without them."""
    from scripts.bench_extraction.__main__ import main

    for argv in (
        # `--out` is supplied so `--corpus` is the only thing missing --
        # otherwise argparse would exit on the first missing argument and
        # this would pass even if `--corpus` had a default (finding 4).
        ["run", "--models", "gliner25", "--out", "o"],
        ["gold", "bootstrap", "--models", "gliner25", "--out", "g.json"],
        ["gold", "verify", "--gold", "g.json"],
    ):
        with pytest.raises(SystemExit):
            main(argv)


class _FakeArm:
    """A minimal Arm double: fixed per-document output, or a forced failure,
    with no model checkpoint or network call anywhere near it."""

    def __init__(self, name, node_by_doc_id=None, fail_on=frozenset()):
        self.name = name
        self._node_by_doc_id = node_by_doc_id or {}
        self._fail_on = fail_on

    def run(self, doc):
        if doc.doc_id in self._fail_on:
            raise RuntimeError(f"boom on {doc.doc_id}")
        node = self._node_by_doc_id.get(doc.doc_id)
        return ArmResult(nodes=[node] if node else [], model=self.name, seconds=0.01)


@pytest.fixture
def two_doc_corpus(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "a.md").write_text("Acme Corp is the client.", encoding="utf-8")
    (corpus / "b.md").write_text("Mo Diaz led delivery.", encoding="utf-8")
    docs, _ = load_document_corpus(corpus)
    return corpus, {d.name: d for d in docs}


def _node(doc_id, node_id="client:acme", quote="Acme Corp is the client."):
    return {
        "id": node_id,
        "type": "client",
        "attrs": {"name": "Acme Corp"},
        "evidence": [{"doc_id": doc_id, "quote": quote}],
    }


def test_run_writes_a_report_over_a_fake_arm(tmp_path, two_doc_corpus, monkeypatch):
    """The real ontology gate, the real corpus loader, and the real scorer/
    report writer, wired to a fake arm so no checkpoint or API call is
    needed to prove the CLI's own plumbing works end to end."""
    corpus, docs_by_name = two_doc_corpus
    fake = _FakeArm("fakemodel", node_by_doc_id={docs_by_name["a.md"].doc_id: _node(docs_by_name["a.md"].doc_id)})

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"fakemodel": fake})

    out_dir = tmp_path / "out"
    rc = cli.main(["run", "--corpus", str(corpus), "--models", "fakemodel", "--out", str(out_dir)])
    assert rc == 0

    record = json.loads((out_dir / "bench.json").read_text(encoding="utf-8"))
    assert record["meta"]["models"] == ["fakemodel"]
    assert record["meta"]["docs"] == 2
    assert "fakemodel" in record["arms"]
    assert "fakemodel" in record["per_document"]
    assert set(record["per_document"]["fakemodel"]) == {d.doc_id for d in docs_by_name.values()}


def test_run_rejects_an_undeclared_model(tmp_path, two_doc_corpus):
    corpus, _ = two_doc_corpus
    import scripts.bench_extraction.__main__ as cli

    rc = cli.main(["run", "--corpus", str(corpus), "--models", "not-a-real-model", "--out", str(tmp_path / "out")])
    assert rc == 1


def test_a_model_failing_every_document_aborts_the_run_loudly(tmp_path, two_doc_corpus, monkeypatch, capsys):
    corpus, docs_by_name = two_doc_corpus
    fail_everywhere = _FakeArm("failer", fail_on={d.doc_id for d in docs_by_name.values()})

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"failer": fail_everywhere})
    rc = cli.main(["run", "--corpus", str(corpus), "--models", "failer", "--out", str(tmp_path / "out")])
    assert rc == 1
    assert "failed on all" in capsys.readouterr().err
    assert not (tmp_path / "out" / "bench.json").exists()


def test_a_model_failing_one_document_is_counted_and_the_run_continues(tmp_path, two_doc_corpus, monkeypatch):
    corpus, docs_by_name = two_doc_corpus
    fails_on_one = _FakeArm("partial", fail_on={docs_by_name["a.md"].doc_id})

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"partial": fails_on_one})
    out_dir = tmp_path / "out"
    rc = cli.main(["run", "--corpus", str(corpus), "--models", "partial", "--out", str(out_dir)])
    assert rc == 0
    record = json.loads((out_dir / "bench.json").read_text(encoding="utf-8"))
    assert record["arms"]["partial"]["skipped_docs"] == 1


def test_gold_bootstrap_merges_candidates_and_is_incremental(tmp_path, two_doc_corpus, monkeypatch):
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    model_a = _FakeArm("modelA", node_by_doc_id={doc_a: _node(doc_a)})
    model_b = _FakeArm("modelB", node_by_doc_id={doc_a: _node(doc_a)})

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"modelA": model_a, "modelB": model_b})
    out = tmp_path / "gold.json"
    rc = cli.main(["gold", "bootstrap", "--corpus", str(corpus), "--models", "modelA,modelB", "--out", str(out)])
    assert rc == 0

    gold = json.loads(out.read_text(encoding="utf-8"))
    assert len(gold["nodes"]) == 1
    assert gold["nodes"][0]["_agreement"] == ["modelA", "modelB"]

    # A human has since reviewed it; a later bootstrap run must not clobber that.
    gold["nodes"][0]["_reviewed"] = True
    out.write_text(json.dumps(gold), encoding="utf-8")
    rc = cli.main(["gold", "bootstrap", "--corpus", str(corpus), "--models", "modelA,modelB", "--out", str(out)])
    assert rc == 0
    refreshed = json.loads(out.read_text(encoding="utf-8"))
    assert refreshed["nodes"][0]["_reviewed"] is True


def test_verify_interactive_orders_disagreement_first_and_applies_decisions(two_doc_corpus):
    """Unit-level: the review loop itself, driven by a scripted input_fn
    instead of a real terminal."""
    from scripts.bench_extraction.__main__ import _verify_interactive

    _, docs_by_name = two_doc_corpus
    docs = list(docs_by_name.values())
    doc_a = docs_by_name["a.md"].doc_id

    solo = {**_node(doc_a, node_id="client:solo"), "_agreement": ["modelA"]}
    unanimous = {**_node(doc_a, node_id="client:acme"), "_agreement": ["modelA", "modelB"]}
    # Listed unanimous-first on disk; the walk order below must reverse that.
    gold = {"nodes": [unanimous, solo], "edges": []}

    result, stats = _verify_interactive(gold, docs, input_fn=lambda prompt: "a")
    assert stats == {"accepted": 2, "edited": 0, "rejected": 0, "gate_refused": 0, "skipped": 0}
    ids = [n["id"] for n in result["nodes"]]
    # Disagreement-first: the solo-proposed fact must be visited before the
    # unanimous one, even though it appears second in the input file.
    assert ids.index("client:solo") < ids.index("client:acme")
    assert all(n["_reviewed"] is True for n in result["nodes"])


def test_verify_interactive_walks_an_attribute_conflict_before_a_unanimous_fact(two_doc_corpus):
    """The REVIEWER-VISIBLE order, not the bootstrap file's order.

    `gold._merge_candidates` orders the file it writes; this loop orders what
    a human actually walks. Those two sorts drifted apart once: the merge
    learned that an attribute conflict is not unanimity, and this queue kept
    sorting on `len(_agreement)` alone -- so a 2/2-agreement fact whose models
    proposed DIFFERENT values for the same attribute still landed in the tail
    a reviewer is told they can skim, and the disagreement never reached them.
    A test asserting only `bootstrap()`'s output order passes either way.
    """
    from scripts.bench_extraction.__main__ import _verify_interactive

    _, docs_by_name = two_doc_corpus
    docs = list(docs_by_name.values())
    doc_a = docs_by_name["a.md"].doc_id

    # Both models agreed this node EXISTS, and disagreed on what it says.
    conflicted = {
        **_node(doc_a, node_id="client:acme"),
        "_agreement": ["modelA", "modelB"],
        "_attr_conflicts": {"industry": {"modelA": "logistics", "modelB": "manufacturing"}},
    }
    # Genuinely unanimous: same agreement count, nothing in dispute.
    unanimous = {**_node(doc_a, node_id="client:zeta"), "_agreement": ["modelA", "modelB"]}
    gold = {"nodes": [unanimous, conflicted], "edges": []}

    result, _ = _verify_interactive(gold, docs, input_fn=lambda prompt: "a")
    ids = [n["id"] for n in result["nodes"]]
    assert ids.index("client:acme") < ids.index("client:zeta")


def test_verify_interactive_rejects_and_drops_the_fact(two_doc_corpus):
    from scripts.bench_extraction.__main__ import _verify_interactive

    _, docs_by_name = two_doc_corpus
    docs = list(docs_by_name.values())
    doc_a = docs_by_name["a.md"].doc_id
    gold = {"nodes": [{**_node(doc_a), "_agreement": ["modelA"]}], "edges": []}

    result, stats = _verify_interactive(gold, docs, input_fn=lambda prompt: "r")
    assert stats["rejected"] == 1
    assert result["nodes"] == []


def test_verify_interactive_gate_refuses_a_non_verbatim_quote(two_doc_corpus):
    from scripts.bench_extraction.__main__ import _verify_interactive

    _, docs_by_name = two_doc_corpus
    docs = list(docs_by_name.values())
    doc_a = docs_by_name["a.md"].doc_id
    bad = {**_node(doc_a, quote="Acme Corp is the vendor."), "_agreement": ["modelA"]}
    gold = {"nodes": [bad], "edges": []}

    result, stats = _verify_interactive(gold, docs, input_fn=lambda prompt: "a")
    assert stats["gate_refused"] == 1
    # The candidate SURVIVES, unreviewed. A refusal says the proposed evidence
    # is bad, not that the reviewer rejected the fact -- they pressed accept.
    # This line previously asserted `== []`, codifying a silent deletion:
    # cmd_gold_verify overwrites the gold file with this workspace, so a fact
    # nobody rejected could never be edited on a later pass.
    assert len(result["nodes"]) == 1
    assert not result["nodes"][0].get("_reviewed")


def test_gold_verify_never_finalizes_in_place_even_when_everything_is_reviewed(tmp_path, two_doc_corpus, monkeypatch):
    """Finding 1: the old code called `finalize()` -- stripping `_reviewed`/
    `_agreement` -- exactly when every fact became reviewed. That silently
    broke `merge_gold`'s freezing contract on the very next bootstrap (it
    only freezes a fact `if merged[k].get("_reviewed")`, which is False once
    the key is gone). `gold verify` must keep the bookkeeping on disk
    unconditionally, even once nothing remains unreviewed."""
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(
        json.dumps({"nodes": [{**_node(doc_a), "_agreement": ["modelA"]}], "edges": []}), encoding="utf-8"
    )

    import scripts.bench_extraction.__main__ as cli

    reviewed_fact = {**_node(doc_a), "_agreement": ["modelA"], "_reviewed": True}
    monkeypatch.setattr(
        cli,
        "_verify_interactive",
        lambda gold, docs, **kw: (
            {"nodes": [reviewed_fact], "edges": []},
            {"accepted": 1, "edited": 0, "rejected": 0, "gate_refused": 0, "skipped": 0},
        ),
    )
    rc = cli.main(["gold", "verify", "--corpus", str(corpus), "--gold", str(gold_path)])
    assert rc == 0
    written = json.loads(gold_path.read_text(encoding="utf-8"))
    # Every fact is reviewed -- the OLD code would finalize here and strip
    # both keys. They must survive on disk.
    assert written["nodes"][0]["_reviewed"] is True
    assert written["nodes"][0]["_agreement"] == ["modelA"]


def test_gold_verify_preserves_bookkeeping_when_facts_remain_unreviewed(tmp_path, two_doc_corpus, monkeypatch):
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    gold_path = tmp_path / "gold.json"
    still_pending = {**_node(doc_a), "_agreement": ["modelA"]}
    gold_path.write_text(json.dumps({"nodes": [still_pending], "edges": []}), encoding="utf-8")

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(
        cli,
        "_verify_interactive",
        lambda gold, docs, **kw: (
            {"nodes": [still_pending], "edges": []},
            {"accepted": 0, "edited": 0, "rejected": 0, "gate_refused": 0, "skipped": 1},
        ),
    )
    rc = cli.main(["gold", "verify", "--corpus", str(corpus), "--gold", str(gold_path)])
    assert rc == 0
    written = json.loads(gold_path.read_text(encoding="utf-8"))
    # Bookkeeping (_agreement) must survive so a future verify run can still
    # order this fact disagreement-first instead of it looking brand new.
    assert written["nodes"][0]["_agreement"] == ["modelA"]
    assert "_reviewed" not in written["nodes"][0]


def test_gold_verify_missing_gold_file_fails_cleanly(tmp_path, two_doc_corpus):
    corpus, _ = two_doc_corpus
    import scripts.bench_extraction.__main__ as cli

    rc = cli.main(["gold", "verify", "--corpus", str(corpus), "--gold", str(tmp_path / "missing.json")])
    assert rc == 1


def test_reviewed_fact_survives_a_verify_then_bootstrap_round_trip_with_a_human_edit(
    tmp_path, two_doc_corpus, monkeypatch
):
    """Finding 1, end to end: a human's correction, once accepted in `gold
    verify`, must survive a LATER `gold bootstrap` run even when the model
    re-proposes its original (wrong) value. Exercises the real `gold.py`
    merge/finalize machinery through the real CLI commands -- only the
    interactive review loop itself is stubbed (its own accept/edit/reject
    decision logic is covered directly by the `_verify_interactive` tests
    above)."""
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id

    typo_node = _node(doc_a)
    typo_node["attrs"] = {**typo_node["attrs"], "name": "Acme Corp TYPO"}
    model_typo = _FakeArm("modelA", node_by_doc_id={doc_a: typo_node})

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"modelA": model_typo})
    gold_path = tmp_path / "gold.json"
    rc = cli.main(["gold", "bootstrap", "--corpus", str(corpus), "--models", "modelA", "--out", str(gold_path)])
    assert rc == 0
    candidate = json.loads(gold_path.read_text(encoding="utf-8"))["nodes"][0]
    assert candidate["attrs"]["name"] == "Acme Corp TYPO"

    # A human reviews: corrects the typo, then accepts it.
    corrected = {**candidate, "attrs": {**candidate["attrs"], "name": "Acme Corp"}, "_reviewed": True}
    monkeypatch.setattr(
        cli,
        "_verify_interactive",
        lambda gold, docs, **kw: (
            {"nodes": [corrected], "edges": []},
            {"accepted": 0, "edited": 1, "rejected": 0, "gate_refused": 0, "skipped": 0},
        ),
    )
    rc = cli.main(["gold", "verify", "--corpus", str(corpus), "--gold", str(gold_path)])
    assert rc == 0
    reviewed_gold = json.loads(gold_path.read_text(encoding="utf-8"))
    assert reviewed_gold["nodes"][0]["attrs"]["name"] == "Acme Corp"
    assert reviewed_gold["nodes"][0]["_reviewed"] is True
    # Finding 1: bookkeeping must survive on disk, or the bootstrap below
    # loses `merge_gold`'s freezing contract.
    assert "_agreement" in reviewed_gold["nodes"][0]

    # The model runs again and still proposes its original typo.
    rc = cli.main(["gold", "bootstrap", "--corpus", str(corpus), "--models", "modelA", "--out", str(gold_path)])
    assert rc == 0
    final_gold = json.loads(gold_path.read_text(encoding="utf-8"))
    # The human's correction must NOT be reverted by the fresh (wrong) proposal.
    assert final_gold["nodes"][0]["attrs"]["name"] == "Acme Corp"
    assert final_gold["nodes"][0]["_reviewed"] is True


def test_run_excludes_unreviewed_gold_candidates_and_reports_the_count(tmp_path, two_doc_corpus, monkeypatch, capsys):
    """Finding 2: `run` must never score a model against its own unvetted
    bootstrap candidates. An unreviewed fact is excluded from truth, and
    the exclusion is reported rather than silent."""
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    doc_b = docs_by_name["b.md"].doc_id

    reviewed = {**_node(doc_a, node_id="client:acme"), "_agreement": ["modelA"], "_reviewed": True}
    unreviewed = {
        **_node(doc_b, node_id="client:other", quote="Mo Diaz led delivery."),
        "_agreement": ["modelA"],
    }
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(json.dumps({"nodes": [reviewed, unreviewed], "edges": []}), encoding="utf-8")

    import scripts.bench_extraction.__main__ as cli

    fake = _FakeArm("fakemodel", node_by_doc_id={doc_a: _node(doc_a, node_id="client:acme")})
    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"fakemodel": fake})

    out_dir = tmp_path / "out"
    rc = cli.main(
        ["run", "--corpus", str(corpus), "--gold", str(gold_path), "--models", "fakemodel", "--out", str(out_dir)]
    )
    assert rc == 0
    assert "excluded 1 unreviewed" in capsys.readouterr().err

    record = json.loads((out_dir / "bench.json").read_text(encoding="utf-8"))
    # A perfect match against the ONE reviewed fact -- if the unreviewed
    # candidate had counted toward truth, recall (and so F1) would be below
    # 1.0 since the fake arm never emits a "client:other" node.
    assert record["arms"]["fakemodel"]["node_f1_exact"] == 1.0


def test_run_refuses_to_score_when_every_gold_fact_is_unreviewed(tmp_path, two_doc_corpus, monkeypatch, capsys):
    """Finding 2: running `run` before ever verifying must not silently
    benchmark a model against its own candidates -- it must refuse."""
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    unreviewed = {**_node(doc_a), "_agreement": ["modelA"]}
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(json.dumps({"nodes": [unreviewed], "edges": []}), encoding="utf-8")

    import scripts.bench_extraction.__main__ as cli

    fake = _FakeArm("fakemodel", node_by_doc_id={doc_a: _node(doc_a)})
    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"fakemodel": fake})

    out_dir = tmp_path / "out"
    rc = cli.main(
        ["run", "--corpus", str(corpus), "--gold", str(gold_path), "--models", "fakemodel", "--out", str(out_dir)]
    )
    assert rc == 1
    assert "reviewed" in capsys.readouterr().err
    assert not (out_dir / "bench.json").exists()


def test_run_without_gold_renders_na_instead_of_a_perfect_score(tmp_path, two_doc_corpus, monkeypatch):
    """Finding 3: an extractor that finds nothing must not score 1.000
    against an empty placeholder truth just because --gold was never
    supplied. Quality columns render n/a; cost/wall-clock/citations stay
    real numbers."""
    corpus, _ = two_doc_corpus
    empty_arm = _FakeArm("empty")  # emits nothing for every document

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"empty": empty_arm})
    out_dir = tmp_path / "out"
    rc = cli.main(["run", "--corpus", str(corpus), "--models", "empty", "--out", str(out_dir)])
    assert rc == 0

    record = json.loads((out_dir / "bench.json").read_text(encoding="utf-8"))
    assert record["arms"]["empty"]["node_f1_exact"] == "n/a"
    assert record["arms"]["empty"]["node_f1_relaxed"] == "n/a"
    assert record["arms"]["empty"]["edge_f1"] == "n/a"
    assert record["arms"]["empty"]["attr_accuracy"] == "n/a"
    # Deferred minor 10 / finding 2's masking half: the no-gold placeholder
    # carries no prepared_false_claims, so there is no real trap check --
    # must render "n/a", never the vacuous `True` that would otherwise read
    # as "checked and passed".
    assert record["arms"]["empty"]["fabrication_trap_passed"] == "n/a"
    for field_name in (
        "er_collapse",
        "er_under_merge",
        "er_over_merge",
        "er_purity",
        "er_conflict_rate_per_1000_docs",
        "er_orphan_rate",
    ):
        assert record["arms"]["empty"][field_name] == "n/a"

    report_text = (out_dir / "bench.md").read_text(encoding="utf-8")
    assert "no gold" in report_text.lower()
    assert "n/a" in report_text


def test_gold_bootstrap_preserves_a_hand_added_fabrication_trap(tmp_path, two_doc_corpus, monkeypatch):
    """Finding 1: `prepared_false_claims` is a REQUIRED top-level key in the
    ground-truth schema, planted by hand to catch a model fabricating a
    citation. `gold bootstrap`'s write path used to rebuild the gold file as
    a bare `{"nodes": [...], "edges": [...]}` dict, silently destroying the
    trap on the very next bootstrap run."""
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    gold_path = tmp_path / "gold.json"
    trap = [{"claim_key": "trap-1", "doc_id": doc_a, "quote": "a fabricated quote never in the document"}]
    gold_path.write_text(json.dumps({"nodes": [], "edges": [], "prepared_false_claims": trap}), encoding="utf-8")

    import scripts.bench_extraction.__main__ as cli

    fake = _FakeArm("modelA", node_by_doc_id={doc_a: _node(doc_a)})
    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"modelA": fake})

    rc = cli.main(["gold", "bootstrap", "--corpus", str(corpus), "--models", "modelA", "--out", str(gold_path)])
    assert rc == 0

    written = json.loads(gold_path.read_text(encoding="utf-8"))
    assert written["prepared_false_claims"] == trap


def test_gold_verify_preserves_a_hand_added_fabrication_trap(tmp_path, two_doc_corpus, monkeypatch):
    """Finding 1's second write path: `gold verify` rebuilds the file from
    `_verify_interactive`'s return value, which carries ONLY the reviewed
    `nodes`/`edges` buckets -- every other top-level key, including the
    fabrication trap, must survive the write untouched."""
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    gold_path = tmp_path / "gold.json"
    trap = [{"claim_key": "trap-1", "doc_id": doc_a, "quote": "a fabricated quote never in the document"}]
    gold_path.write_text(
        json.dumps({"nodes": [{**_node(doc_a), "_agreement": ["modelA"]}], "edges": [], "prepared_false_claims": trap}),
        encoding="utf-8",
    )

    import scripts.bench_extraction.__main__ as cli

    reviewed_fact = {**_node(doc_a), "_agreement": ["modelA"], "_reviewed": True}
    monkeypatch.setattr(
        cli,
        "_verify_interactive",
        lambda gold, docs, **kw: (
            {"nodes": [reviewed_fact], "edges": []},
            {"accepted": 1, "edited": 0, "rejected": 0, "gate_refused": 0, "skipped": 0},
        ),
    )
    rc = cli.main(["gold", "verify", "--corpus", str(corpus), "--gold", str(gold_path)])
    assert rc == 0

    written = json.loads(gold_path.read_text(encoding="utf-8"))
    assert written["prepared_false_claims"] == trap
    assert written["nodes"][0]["_reviewed"] is True


def test_a_crashed_document_renders_distinctly_in_the_per_document_table(tmp_path, two_doc_corpus, monkeypatch):
    """Finding 4: a document that raised inside `_run_over_corpus` is
    recorded as `ArmResult(skipped=True)`. Before this fix, `Scoreboard` had
    no `skipped` field, so that crashed document rendered as an ordinary
    (and indistinguishable) 0.000 in the per-document breakdown -- exactly
    what that table was added to stop hiding. Exercises the WITH-gold
    `write_report` path (the no-gold sibling never renders a per-document
    markdown section at all)."""
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    doc_b = docs_by_name["b.md"].doc_id

    fails_on_one = _FakeArm(
        "partial", node_by_doc_id={doc_b: _node(doc_b, quote="Mo Diaz led delivery.")}, fail_on={doc_a}
    )

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"partial": fails_on_one})

    reviewed_fact = {**_node(doc_b, quote="Mo Diaz led delivery."), "_reviewed": True}
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(json.dumps({"nodes": [reviewed_fact], "edges": []}), encoding="utf-8")

    out_dir = tmp_path / "out"
    rc = cli.main(
        ["run", "--corpus", str(corpus), "--gold", str(gold_path), "--models", "partial", "--out", str(out_dir)]
    )
    assert rc == 0

    record = json.loads((out_dir / "bench.json").read_text(encoding="utf-8"))
    assert record["per_document"]["partial"][doc_a]["skipped"] is True
    assert record["per_document"]["partial"][doc_b]["skipped"] is False

    report_text = (out_dir / "bench.md").read_text(encoding="utf-8")
    assert "CRASHED" in report_text


def test_print_fact_surfaces_attribute_conflicts(capsys):
    """Finding 3: the reviewer must see a per-attribute disagreement between
    models, not just whichever value happened to survive the merge."""
    from scripts.bench_extraction.__main__ import _print_fact

    fact = {
        "id": "client:acme",
        "type": "client",
        "attrs": {"name": "Acme Corp", "industry": "logistics"},
        "_agreement": ["haiku", "span"],
        "_attr_conflicts": {"industry": {"haiku": "logistics", "span": "manufacturing"}},
        "evidence": [],
    }
    _print_fact(fact)
    out = capsys.readouterr().out
    assert "industry" in out
    assert "logistics" in out and "manufacturing" in out
    assert "haiku" in out and "span" in out


def test_run_over_corpus_applies_an_arms_corpus_level_finalize(two_doc_corpus):
    """An arm may post-process every per-document result once the corpus has
    run -- the hook entity adjudication needs, since one entity is usually
    mentioned in several documents. Both the per-document results and what
    merges from them must reflect it."""
    from scripts.bench_extraction.__main__ import _run_over_corpus
    from scripts.bench_extraction.arms.base import ArmResult, merge

    _, docs_by_name = two_doc_corpus
    docs = list(docs_by_name.values())
    seen = {}

    class _Arm:
        name = "finalizing"

        def run(self, doc):
            return ArmResult(nodes=[{"id": f"n:{doc.doc_id}", "type": "client", "attrs": {}}])

        def finalize(self, results, all_docs):
            seen["docs"] = len(all_docs)
            return [ArmResult(nodes=[{**n, "id": "n:merged"} for n in r.nodes]) for r in results]

    per_doc = _run_over_corpus(_Arm(), docs)
    assert seen["docs"] == len(docs), "finalize sees the whole corpus"
    assert [n["id"] for r in per_doc for n in r.nodes] == ["n:merged", "n:merged"]
    assert {n["id"] for n in merge(per_doc).nodes} == {"n:merged"}


_TRAP = {"canonical_id": "client:corundum-foods", "variant_id": "client:corundum-foods-inc"}


def _trap_node(doc_id, node_id, name, quote):
    return {"id": node_id, "type": "client", "attrs": {"name": name}, "evidence": [{"doc_id": doc_id, "quote": quote}]}


def _reviewed_trap_gold(docs_by_name, *, variant_reviewed=True):
    doc_a, doc_b = docs_by_name["a.md"].doc_id, docs_by_name["b.md"].doc_id
    canonical = {
        **_trap_node(doc_a, _TRAP["canonical_id"], "Corundum Foods", "Acme Corp is the client."),
        "_agreement": ["modelA"],
        "_reviewed": True,
    }
    variant = {
        **_trap_node(doc_b, _TRAP["variant_id"], "Corundum Foods, Inc.", "Mo Diaz led delivery."),
        "_agreement": ["modelA"],
    }
    if variant_reviewed:
        variant["_reviewed"] = True
    planted = {"traps": {"entity_resolution": {**_TRAP, "claim_key": "trap-er-1"}}}
    return {"nodes": [canonical, variant], "edges": [], "planted_elements": planted}


def test_run_credits_a_merge_the_reviewed_gold_marks_as_expected(tmp_path, two_doc_corpus, monkeypatch):
    corpus, docs_by_name = two_doc_corpus
    doc_a, doc_b = docs_by_name["a.md"].doc_id, docs_by_name["b.md"].doc_id
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(json.dumps(_reviewed_trap_gold(docs_by_name)), encoding="utf-8")

    import scripts.bench_extraction.__main__ as cli

    fake = _FakeArm(
        "fakemodel",
        node_by_doc_id={
            doc_a: _trap_node(doc_a, _TRAP["canonical_id"], "Corundum Foods", "Acme Corp is the client."),
            doc_b: _trap_node(doc_b, _TRAP["canonical_id"], "Corundum Foods, Inc.", "Mo Diaz led delivery."),
        },
    )
    monkeypatch.setattr(cli, "_resolve_arms", lambda *a, **kw: {"fakemodel": fake})

    out_dir = tmp_path / "out"
    rc = cli.main(
        ["run", "--corpus", str(corpus), "--gold", str(gold_path), "--models", "fakemodel", "--out", str(out_dir)]
    )
    assert rc == 0

    arm = json.loads((out_dir / "bench.json").read_text(encoding="utf-8"))["arms"]["fakemodel"]
    assert arm["node_f1_exact"] == 1.0
    assert arm["node_f1_relaxed"] == 1.0
    assert arm["er_under_merge"] == 0.0
    assert arm["er_collapse"] == 1.0


def test_score_ready_gold_keeps_a_trap_only_when_both_ids_were_reviewed(two_doc_corpus):
    import scripts.bench_extraction.__main__ as cli

    _, docs_by_name = two_doc_corpus

    both, _, _ = cli._score_ready_gold(_reviewed_trap_gold(docs_by_name))
    assert both["planted_elements"]["traps"]["entity_resolution"][0]["variant_id"] == _TRAP["variant_id"]

    rejected, _, unreviewed = cli._score_ready_gold(_reviewed_trap_gold(docs_by_name, variant_reviewed=False))
    assert unreviewed == 1
    assert not (rejected.get("planted_elements") or {}).get("traps", {}).get("entity_resolution")
