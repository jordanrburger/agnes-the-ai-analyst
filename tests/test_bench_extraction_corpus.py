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


def test_load_corpus_scan_pdf_is_present_with_empty_text():
    # The corpus plants a real, no-text-layer scan PDF
    # (firm-operations/tooling-notes/signoffs/osprey-scope-signoff-scan.pdf,
    # ground_truth "trap": "scan") specifically to test that an extraction
    # arm ABSTAINS on it -- zero ground-truth facts cite its doc_id. The
    # loader must never raw-byte-decode this file into fake "text": that
    # would hand every arm ~10k chars of binary noise disguised as prose and
    # manufacture unearned false positives on the one document designed to
    # have none. It must load through the production extractor, come back
    # empty, and still be one of the returned documents.
    docs, _ = load_corpus(_ROOT)
    scan_doc_id = "document:26c98825f0d69e9e"
    matches = [d for d in docs if d.doc_id == scan_doc_id]
    assert len(matches) == 1
    scan_doc = matches[0]
    assert scan_doc.name == "osprey-scope-signoff-scan.pdf"
    assert scan_doc.text.strip() == ""
    assert scan_doc.chunk_texts == []
