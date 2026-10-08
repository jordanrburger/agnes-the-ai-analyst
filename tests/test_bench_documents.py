import hashlib
import json

import pytest

from scripts.bench_extraction.documents import load_document_corpus


@pytest.fixture
def corpus(tmp_path):
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.md").write_text("# Heading\n\nAcme Corp is the client.\n", encoding="utf-8")
    (d / "b.md").write_text("Mo Diaz led delivery.\n", encoding="utf-8")
    # A byte-identical duplicate at a second path — real crawls produce these.
    (d / "a-copy.md").write_text("# Heading\n\nAcme Corp is the client.\n", encoding="utf-8")
    return d


def test_doc_id_uses_the_same_derivation_as_the_planted_loader(corpus):
    docs, gold = load_document_corpus(corpus)
    assert gold is None
    raw = (corpus / "b.md").read_bytes()
    expected = f"document:{hashlib.sha256(raw).hexdigest()[:16]}"
    assert expected in {d.doc_id for d in docs}


def test_byte_identical_files_collapse_to_one_document(corpus):
    """doc_id is a content hash, so two paths with identical bytes are ONE
    document. Returning both breaks every dict[doc_id, Document] lookup
    downstream, including the scorer's own evidence check."""
    docs, _ = load_document_corpus(corpus)
    ids = [d.doc_id for d in docs]
    assert len(ids) == len(set(ids))
    assert len(docs) == 2


def test_chunks_are_real_substrings(corpus):
    docs, _ = load_document_corpus(corpus)
    for doc in docs:
        for chunk in doc.chunk_texts:
            assert chunk in doc.text


def test_gold_is_loaded_when_given(corpus, tmp_path):
    gold_path = tmp_path / "gold.json"
    gold_path.write_text(json.dumps({"nodes": [], "edges": []}), encoding="utf-8")
    _, gold = load_document_corpus(corpus, gold_path)
    assert gold == {"nodes": [], "edges": []}


def test_ground_truth_and_sharing_files_are_skipped_like_the_planted_loader(corpus):
    """Finding 6: pointing this loader at the repo's own planted corpus --
    which its docstring invites, and which is the only corpus anyone can
    smoke-test with locally -- must not silently ingest `ground_truth.json`/
    `sharing.yaml` as empty-text "documents", inflating `meta.docs` and
    adding junk rows. `corpus.py`'s planted-corpus loader already skips
    these two filenames; this loader must apply the same skip list."""
    (corpus / "ground_truth.json").write_text(json.dumps({"nodes": [], "edges": []}), encoding="utf-8")
    (corpus / "sharing.yaml").write_text("groups: []\n", encoding="utf-8")

    docs, _ = load_document_corpus(corpus)

    names = {d.name for d in docs}
    assert "ground_truth.json" not in names
    assert "sharing.yaml" not in names


def test_the_bench_s_own_files_are_not_ingested_as_documents(tmp_path):
    """Devin review: placing --gold or --out inside --corpus made the loader
    read them as documents, inflating the document count and the model-call
    cost. A gold file with a text extension would be sent to the model as
    document content, and `gold bootstrap` rewrites it, so the next run would
    ingest its own last output."""
    corpus = tmp_path / "corpus"
    (corpus / "results").mkdir(parents=True)
    (corpus / "real.md").write_text("Acme Corp is the client.", encoding="utf-8")
    gold = corpus / "gold.json"
    gold.write_text('{"nodes": [], "edges": []}', encoding="utf-8")
    (corpus / "results" / "bench.md").write_text("# stale report", encoding="utf-8")

    unfiltered, _ = load_document_corpus(corpus)
    assert len(unfiltered) == 3, "precondition: without exclusion all three are ingested"

    docs, _ = load_document_corpus(corpus, exclude=(gold, corpus / "results"))
    assert [d.name for d in docs] == ["real.md"]
