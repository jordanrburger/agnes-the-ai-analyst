"""Artifact readership — repository contract, on Postgres.

PG-side by necessity, not by preference: ``artifact_reads`` is
Postgres-only (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"). Bootstrap follows ``tests/db_pg/test_artifacts_pg.py``.

The 15-minute window is the property worth most of this file: it is enforced
by a guarded INSERT rather than a constraint, so the tests drive it from both
sides — inside the window nothing is written, outside it a second row is.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _mk, _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, created_at) VALUES ('u1', 'a@example.com', now()) ON CONFLICT DO NOTHING"
            )
        )

    from src.repositories.artifact_reads_pg import ArtifactReadsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine), ArtifactReadsPgRepository(pg_engine)


def _age(engine, pub_id, *, seconds: int) -> None:
    """Backdate every recorded read, which is how a sliding window is tested
    without sleeping through it."""
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_reads SET read_at = read_at - make_interval(secs => :s), "
                "window_bucket = window_bucket - make_interval(secs => :s) WHERE artifact_id = :pid"
            ),
            {"s": seconds, "pid": pub_id},
        )


def test_first_read_is_recorded(repos):
    pubs, reads = repos
    pub = _mk(pubs)
    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1") is True
    assert len(reads.list(pub["id"])) == 1


def test_second_read_inside_the_window_is_not_recorded(repos):
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")

    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1") is False
    assert len(reads.list(pub["id"])) == 1


def test_a_read_outside_the_window_is_recorded_again(repos, pg_engine):
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")
    _age(pg_engine, pub["id"], seconds=901)

    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1") is True
    assert len(reads.list(pub["id"])) == 2


def test_the_window_is_the_default_fifteen_minutes(repos, pg_engine):
    """Exactly the spec's number, checked from both sides of the boundary."""
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")

    _age(pg_engine, pub["id"], seconds=880)
    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1") is False

    _age(pg_engine, pub["id"], seconds=40)  # now 920s old
    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1") is True


def test_window_is_caller_tunable(repos, pg_engine):
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1", window_s=60)
    _age(pg_engine, pub["id"], seconds=90)

    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1", window_s=60) is True


def test_the_window_is_per_reader_not_per_artifact(repos):
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")

    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u2") is True
    assert reads.record(artifact_id=pub["id"], version_number=1, anonymous=True) is True
    assert len(reads.list(pub["id"])) == 3


def test_the_window_is_per_artifact_not_global(repos):
    pubs, reads = repos
    a, b = _mk(pubs), _mk(pubs, title="Other")
    reads.record(artifact_id=a["id"], version_number=1, user_id="u1")

    assert reads.record(artifact_id=b["id"], version_number=1, user_id="u1") is True


def test_anonymous_reads_collapse_onto_one_row_per_window(repos, pg_engine):
    """A public reader has no identity, so every anonymous read in the window
    is the same row — the table stays a count, never a visitor log."""
    pubs, reads = repos
    pub = _mk(pubs)

    assert reads.record(artifact_id=pub["id"], version_number=1, anonymous=True) is True
    assert reads.record(artifact_id=pub["id"], version_number=1, anonymous=True) is False

    _age(pg_engine, pub["id"], seconds=901)
    assert reads.record(artifact_id=pub["id"], version_number=1, anonymous=True) is True

    rows = reads.list(pub["id"])
    assert len(rows) == 2
    assert all(r["user_id"] is None and r["guest_id"] is None and r["anonymous"] for r in rows)


def test_a_new_version_inside_the_window_does_not_re_record(repos):
    """The window is per reader per artifact, deliberately not per version:
    a promote during the window must not hand the same reader a second row."""
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")

    assert reads.record(artifact_id=pub["id"], version_number=2, user_id="u1") is False


def test_source_defaults_to_page_and_is_stored(repos):
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u2", source="review")

    by_user = {r["user_id"]: r["source"] for r in reads.list(pub["id"])}
    assert by_user == {"u1": "page", "u2": "review"}


def test_list_is_newest_first_and_honours_limit(repos, pg_engine):
    pubs, reads = repos
    pub = _mk(pubs)
    for user in ("u1", "u2", "u3"):
        reads.record(artifact_id=pub["id"], version_number=1, user_id=user)
        _age(pg_engine, pub["id"], seconds=10)

    rows = reads.list(pub["id"], limit=2)
    assert len(rows) == 2
    assert rows[0]["read_at"] >= rows[1]["read_at"]


def test_summary_counts_distinct_readers_not_rows(repos, pg_engine):
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")
    _age(pg_engine, pub["id"], seconds=901)
    reads.record(artifact_id=pub["id"], version_number=2, user_id="u1")
    reads.record(artifact_id=pub["id"], version_number=2, user_id="u2")
    reads.record(artifact_id=pub["id"], version_number=2, anonymous=True)

    summary = reads.summary(pub["id"])
    assert summary["readers"] == 2
    assert summary["anonymous"] == 1
    assert summary["last_read_at"] is not None
    assert summary["by_version"] == {1: 1, 2: 3}
    # `total` counts every recorded open, anonymous ones included;
    # `unique_readers` is the CLI's name for `readers`.
    assert summary["total"] == 4
    assert summary["unique_readers"] == 2


def test_summary_of_an_artifact_with_no_reads_is_zeroed_not_empty(repos):
    pubs, reads = repos
    pub = _mk(pubs)
    assert reads.summary(pub["id"]) == {
        "readers": 0,
        "unique_readers": 0,
        "anonymous": 0,
        "total": 0,
        "last_read_at": None,
        "by_version": {},
    }


def test_readers_groups_opens_per_reader_newest_first(repos, pg_engine):
    """One row per reader for the Access analytics table: how often they
    opened it, when last, and which version they last saw."""
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")
    reads.record(artifact_id=pub["id"], version_number=1, anonymous=True)
    _age(pg_engine, pub["id"], seconds=901)
    reads.record(artifact_id=pub["id"], version_number=2, user_id="u1")

    rows = reads.readers(pub["id"])
    assert [(r["user_id"], r["anonymous"], r["opens"], r["version_number"]) for r in rows] == [
        ("u1", False, 2, 2),
        (None, True, 1, 1),
    ]
    assert rows[0]["last_read_at"] >= rows[1]["last_read_at"]


def test_deleting_the_artifact_cascades_its_reads(repos):
    pubs, reads = repos
    pub = _mk(pubs)
    reads.record(artifact_id=pub["id"], version_number=1, user_id="u1")

    pubs.delete(pub["id"])
    assert reads.list(pub["id"]) == []


def test_the_window_slot_index_refuses_a_duplicate_the_sliding_check_misses(repos, pg_engine):
    """The race the sliding ``NOT EXISTS`` alone loses: a concurrent insert it
    cannot see. Simulated by hiding the first row from the sliding check
    (``read_at`` moved outside the window) while it keeps its window slot --
    the unique index is then the only guard, and it answers ``False``."""
    pubs, reads = repos
    pub = _mk(pubs)
    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1", window_s=3600) is True
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_reads SET read_at = read_at - interval '2 hours' WHERE artifact_id = :pid"),
            {"pid": pub["id"]},
        )
    assert reads.record(artifact_id=pub["id"], version_number=1, user_id="u1", window_s=3600) is False
    assert len(reads.list(pub["id"])) == 1


def test_concurrent_reads_in_one_window_count_once(repos):
    import threading

    pubs, reads = repos
    pub = _mk(pubs)
    barrier = threading.Barrier(8)
    results: list[bool] = []

    def one() -> None:
        barrier.wait()
        results.append(reads.record(artifact_id=pub["id"], version_number=1, user_id="u1"))

    threads = [threading.Thread(target=one) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) <= 1
    assert len(reads.list(pub["id"])) == 1


def test_reads_straddling_a_window_slot_boundary_count_once(repos, pg_engine):
    """The boundary race: a concurrent read whose uncommitted row sits in the
    PREVIOUS window slot. The unique index cannot catch it (different slot)
    and the sliding NOT EXISTS cannot see it (uncommitted), so only the
    per-(artifact, reader) advisory lock makes the second read wait and then
    count as already-read. Simulated by a transaction that holds that lock
    with its row in flight, exactly as a concurrent ``record`` would."""
    import threading

    from tests._wait import wait_until

    pubs, reads = repos
    pub = _mk(pubs)
    results: list[bool] = []
    with pg_engine.connect() as held:
        tx = held.begin()
        held.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext(CAST(:pid AS TEXT) || ':' || 'u:u1'))"),
            {"pid": pub["id"]},
        )
        held.execute(
            sa.text(
                "INSERT INTO artifact_reads (id, artifact_id, version_number, user_id, anonymous, "
                "source, read_at, window_bucket) VALUES ('ard_held', :pid, 1, 'u1', false, 'page', "
                "now(), to_timestamp(floor(extract(epoch FROM now()) / 900) * 900) - interval '900 seconds')"
            ),
            {"pid": pub["id"]},
        )
        worker = threading.Thread(
            target=lambda: results.append(reads.record(artifact_id=pub["id"], version_number=1, user_id="u1"))
        )
        worker.start()

        def queued() -> int:
            with pg_engine.connect() as probe:
                return probe.execute(
                    sa.text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                        "AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                    )
                ).scalar()

        wait_until(lambda: queued() == 1, timeout=10)
        assert worker.is_alive(), "record() must wait for the in-flight read of the same reader"
        tx.commit()
    worker.join(timeout=10)
    assert results == [False]
    assert len(reads.list(pub["id"])) == 1
