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
        ["run", "--models", "gliner25"],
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
    assert result["nodes"] == []


def test_gold_verify_finalizes_only_once_every_fact_is_reviewed(tmp_path, two_doc_corpus, monkeypatch):
    corpus, docs_by_name = two_doc_corpus
    doc_a = docs_by_name["a.md"].doc_id
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(
        json.dumps({"nodes": [{**_node(doc_a), "_agreement": ["modelA"]}], "edges": []}), encoding="utf-8"
    )

    import scripts.bench_extraction.__main__ as cli

    monkeypatch.setattr(
        cli,
        "_verify_interactive",
        lambda gold, docs, **kw: (
            {"nodes": [], "edges": []},
            {
                "accepted": 0,
                "edited": 0,
                "rejected": 1,
                "gate_refused": 0,
                "skipped": 0,
            },
        ),
    )
    rc = cli.main(["gold", "verify", "--corpus", str(corpus), "--gold", str(gold_path)])
    assert rc == 0
    written = json.loads(gold_path.read_text(encoding="utf-8"))
    assert written == {"nodes": [], "edges": []}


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
