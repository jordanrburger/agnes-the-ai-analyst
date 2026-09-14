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
