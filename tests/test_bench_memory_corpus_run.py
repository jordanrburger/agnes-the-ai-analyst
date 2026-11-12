import pytest

from scripts.bench_memory.corpus_run import UnsafeDatabase, safe_database_url


def test_a_local_bench_database_is_accepted_with_the_psycopg_driver():
    url = safe_database_url("postgresql://bench:pw@localhost:5435/agnes_corpus_bench")
    assert url == "postgresql+psycopg://bench:pw@localhost:5435/agnes_corpus_bench"


@pytest.mark.parametrize(
    "raw",
    [
        "postgresql://agnes@db.example.com:5432/prod_bench",
        "postgresql://agnes@localhost:5432/agnes",
        "postgresql://agnes@10.0.0.5:5432/agnes_bench",
        "sqlite:///tmp/x_bench",
    ],
)
def test_anything_but_a_local_bench_database_is_refused(raw):
    with pytest.raises(UnsafeDatabase):
        safe_database_url(raw)


def test_an_override_outside_the_proposals_evidence_is_refused():
    from scripts.bench_memory.corpus import load_corpus
    from scripts.bench_memory.corpus_run import apply_overrides

    corpus = load_corpus()
    proposals = [{"id": "p1", "conversation_ids": ["bench-taught-cleo"]}]
    assert apply_overrides(corpus, proposals, {"p1": None}, {"p1": "bench-is-flag"}) == {"p1": "bench-is-flag"}
    with pytest.raises(SystemExit, match="fiscal-year-starts-february"):
        apply_overrides(corpus, proposals, {"p1": None}, {"p1": "fiscal-year-starts-february"})


def test_a_partial_or_capped_run_is_incomplete():
    from scripts.bench_memory.corpus_run import incomplete_reasons

    complete = {"analysed": 44, "total": 44, "improvement_stopped_by_cap": False, "judge_skipped": []}
    assert incomplete_reasons(complete) == []
    assert incomplete_reasons({**complete, "spend_cap_reached": True}) == []
    capped = {"analysed": 10, "total": 44, "improvement_stopped_by_cap": True, "judge_skipped": ["p"]}
    assert len(incomplete_reasons(capped)) == 3
    assert incomplete_reasons({"analysed": 44, "total": 44, "spend_cap_reached": True})
