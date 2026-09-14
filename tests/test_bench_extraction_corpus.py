from pathlib import Path

from scripts.bench_extraction.corpus import load_corpus

_ROOT = Path(__file__).resolve().parents[1] / "tests/fixtures/eval/planted_corpus_small"


def test_load_corpus_matches_ground_truth_doc_ids():
    docs, truth = load_corpus(_ROOT)
    assert len(docs) == truth["counts"]["documents"]
    # doc_id is sha256(content)[:16] -- the loader must reproduce the
    # generator's derivation exactly, or every score is keyed on nothing.
    assert {d.doc_id for d in docs} == {d["doc_id"] for d in truth["documents"]}


def test_load_corpus_chunks_with_the_real_chunker():
    docs, _ = load_corpus(_ROOT)
    doc = max(docs, key=lambda d: len(d.text))
    assert doc.chunk_texts
    assert "".join(doc.chunk_texts[:1])[:50] in doc.text
    # Every chunk must be a real substring: the verbatim gate tests
    # membership PER CHUNK, so a chunk that is not a substring of the
    # document would silently break every arm's evidence.
    for chunk in doc.chunk_texts:
        assert chunk in doc.text
