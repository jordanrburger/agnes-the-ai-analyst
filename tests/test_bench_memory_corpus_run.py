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
