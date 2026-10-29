from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

SOURCE = "keboola_kai_memory"
T0 = datetime(2026, 10, 1, 10, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import memory_signals_repo

    return memory_signals_repo()


def _upsert(repo, *, ref="conn1", external_id="n1", statement="Our fiscal year starts in July.", approved=True):
    return repo.upsert_external(
        source=SOURCE,
        source_ref=ref,
        external_id=external_id,
        statement=statement,
        subject="fiscal year",
        pii_findings=[],
        conversation_end=T0,
        approved_upstream=approved,
    )


def _claim(repo):
    return repo.claim_direct(limit=10, lease_seconds=60, max_attempts=5)


def _rows(engine):
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(sa.text("SELECT * FROM memory_signals ORDER BY id"))]


def test_first_upsert_creates_a_claimable_signal(repo, pg_engine_with_schema):
    assert _upsert(repo) == "created"
    (row,) = _rows(pg_engine_with_schema)
    assert row["origin"] == "external_kb"
    assert row["source"] == SOURCE
    assert row["source_ref"] == "conn1"
    assert row["external_id"] == "n1"
    assert row["thread_id"] == "conn1/n1"
    assert row["signal_kind"] == "user_taught"
    assert row["user_id"] is None
    assert row["confirmed_by_user"] is None
    assert row["approved_upstream"] is True
    assert len(row["content_hash"]) == 64
    (claimed,) = _claim(repo)
    assert claimed["id"] == row["id"]


def test_the_same_statement_is_unchanged_and_not_reclaimed(repo, pg_engine_with_schema):
    _upsert(repo)
    (claimed,) = _claim(repo)
    assert repo.mark_direct_consumed(claimed["id"], claimed_until=claimed["claimed_until"], proposal_id="p1")
    assert _upsert(repo) == "unchanged"
    assert _claim(repo) == []
    assert len(_rows(pg_engine_with_schema)) == 1


def test_a_changed_statement_is_claimable_again(repo, pg_engine_with_schema):
    _upsert(repo)
    (claimed,) = _claim(repo)
    repo.mark_direct_consumed(claimed["id"], claimed_until=claimed["claimed_until"], proposal_id="p1")
    assert _upsert(repo, statement="Our fiscal year starts in April.") == "changed"
    (row,) = _rows(pg_engine_with_schema)
    assert row["statement"] == "Our fiscal year starts in April."
    assert row["consumed_at"] is None
    assert row["claimed_until"] is None
    assert row["attempts"] == 0
    (again,) = _claim(repo)
    assert again["id"] == row["id"]


def test_changed_resets_attempts_and_claim(repo, pg_engine_with_schema):
    _upsert(repo)
    _claim(repo)
    _claim(repo)
    assert _upsert(repo, statement="Changed text.") == "changed"
    (row,) = _rows(pg_engine_with_schema)
    assert row["attempts"] == 0
    assert row["claimed_until"] is None


def test_withdraw_returns_rows_and_hides_them(repo, pg_engine_with_schema):
    _upsert(repo, external_id="n1")
    _upsert(repo, external_id="n2")
    assert repo.external_ids(source=SOURCE, source_ref="conn1", reader=MemoryReader.organisation()) == {"n1", "n2"}
    withdrawn = repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=["n1"])
    assert [r["external_id"] for r in withdrawn] == ["n1"]
    assert withdrawn[0]["thread_id"] == "conn1/n1"
    assert repo.external_ids(source=SOURCE, source_ref="conn1", reader=MemoryReader.organisation()) == {"n2"}
    assert [r["external_id"] for r in _claim(repo)] == ["n2"]


def test_withdraw_skips_already_withdrawn_and_unknown(repo):
    _upsert(repo, external_id="n1")
    assert len(repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=["n1", "zz"])) == 1
    assert repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=["n1"]) == []
    assert repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=[]) == []


def test_a_withdrawn_note_read_again_unchanged_is_restored_without_reopening(repo, pg_engine_with_schema):
    _upsert(repo)
    (claimed,) = _claim(repo)
    repo.mark_direct_consumed(claimed["id"], claimed_until=claimed["claimed_until"], proposal_id="p1")
    repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=["n1"])
    assert _upsert(repo) == "restored"
    (row,) = _rows(pg_engine_with_schema)
    assert row["withdrawn_at"] is None
    assert row["consumed_at"] is not None
    assert row["consumed_by_proposal_id"] == "p1"
    assert row["attempts"] == 1
    assert repo.external_ids(source=SOURCE, source_ref="conn1", reader=MemoryReader.organisation()) == {"n1"}
    assert _claim(repo) == []


def test_a_withdrawn_note_read_again_with_new_text_is_changed(repo, pg_engine_with_schema):
    _upsert(repo)
    repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=["n1"])
    assert _upsert(repo, statement="Our fiscal year starts in April.") == "changed"
    (row,) = _rows(pg_engine_with_schema)
    assert row["withdrawn_at"] is None
    assert len(_claim(repo)) == 1


def test_the_same_external_id_under_two_connections_is_two_rows(repo, pg_engine_with_schema):
    assert _upsert(repo, ref="conn1") == "created"
    assert _upsert(repo, ref="conn2") == "created"
    rows = _rows(pg_engine_with_schema)
    assert sorted(r["thread_id"] for r in rows) == ["conn1/n1", "conn2/n1"]
    assert repo.external_ids(source=SOURCE, source_ref="conn1", reader=MemoryReader.organisation()) == {"n1"}
    repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=["n1"])
    assert repo.external_ids(source=SOURCE, source_ref="conn2", reader=MemoryReader.organisation()) == {"n1"}


def test_the_external_key_is_unique_in_the_database(repo, pg_engine_with_schema):
    _upsert(repo)
    with pytest.raises(sa.exc.IntegrityError):
        with pg_engine_with_schema.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, "
                    "signal_kind, subject, origin, source_ref, external_id) VALUES "
                    "('msig_dup', 'keboola_kai_memory', 'conn1/other', 0, 0, 'user_taught', 'x', "
                    "'external_kb', 'conn1', 'n1')"
                )
            )


def test_claim_direct_skips_withdrawn_signals(repo, pg_engine_with_schema):
    _upsert(repo)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("UPDATE memory_signals SET withdrawn_at = now()"))
    assert _claim(repo) == []


def test_purging_the_external_key_deletes_the_external_signal(repo, pg_engine_with_schema):
    _upsert(repo, external_id="n1")
    _upsert(repo, external_id="n2")
    assert repo.delete_threads([(SOURCE, "conn1/n1")]) == 1
    assert [r["thread_id"] for r in _rows(pg_engine_with_schema)] == ["conn1/n2"]
    assert repo.external_ids(source=SOURCE, source_ref="conn1", reader=MemoryReader.organisation()) == {"n2"}


def test_an_approval_flip_with_the_same_statement_is_unchanged(repo, pg_engine_with_schema):
    _upsert(repo, approved=True)
    (claimed,) = _claim(repo)
    repo.mark_direct_consumed(claimed["id"], claimed_until=claimed["claimed_until"], proposal_id="p1")
    assert _upsert(repo, approved=False) == "unchanged"
    assert _claim(repo) == []
    (row,) = _rows(pg_engine_with_schema)
    assert row["consumed_at"] is not None


def test_evidence_carries_the_upstream_approval(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories.improvement_proposals_pg import _EVIDENCE_FIELDS

    assert "approved_upstream" in _EVIDENCE_FIELDS
    with pg_engine_with_schema.connect() as conn:
        columns = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'improvement_proposal_evidence'"
                )
            )
        }
    assert {"approved_upstream", "withdrawn_at"} <= columns


def test_an_approval_flip_is_stored_without_reopening_the_signal(repo, pg_engine_with_schema):
    _upsert(repo, approved=True)
    (claimed,) = _claim(repo)
    repo.mark_direct_consumed(claimed["id"], claimed_until=claimed["claimed_until"], proposal_id="p1")
    (before,) = _rows(pg_engine_with_schema)
    assert _upsert(repo, approved=False) == "unchanged"
    (after,) = _rows(pg_engine_with_schema)
    assert after["approved_upstream"] is False
    for column in ("consumed_at", "consumed_by_proposal_id", "claimed_until", "attempts", "statement", "content_hash"):
        assert after[column] == before[column]
    assert _claim(repo) == []


def test_withdrawn_external_lists_only_this_connections_withdrawn_rows(repo):
    _upsert(repo, external_id="n1")
    _upsert(repo, external_id="n2")
    _upsert(repo, ref="conn2", external_id="n1")
    (withdrawn,) = repo.withdraw_external(source=SOURCE, source_ref="conn1", external_ids=["n1"])
    repo.withdraw_external(source=SOURCE, source_ref="conn2", external_ids=["n1"])
    assert repo.withdrawn_external(source=SOURCE, source_ref="conn1", reader=MemoryReader.organisation()) == [withdrawn]
    assert _upsert(repo, external_id="n1") == "restored"
    assert repo.withdrawn_external(source=SOURCE, source_ref="conn1", reader=MemoryReader.organisation()) == []
    assert [
        r["thread_id"]
        for r in repo.withdrawn_external(source=SOURCE, source_ref="conn2", reader=MemoryReader.organisation())
    ] == ["conn2/n1"]


def test_external_thread_id_is_the_connection_then_the_note():
    from src.repositories.memory_signals_pg import external_thread_id

    assert external_thread_id("conn1", "n1") == "conn1/n1"
