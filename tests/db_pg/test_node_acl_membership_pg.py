from __future__ import annotations

import threading
import time

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

EXPECTED = """
SELECT c.corpus_id, CASE WHEN f.sp_origin <> 'sharepoint' THEN 0 ELSE b.acl_set_id END AS acl_set_id,
       c.fact_id, count(DISTINCT c.corpus_file_id) AS documents_count
FROM claims c
JOIN corpus_files f ON f.id = c.corpus_file_id
LEFT JOIN sp_file_bindings b ON b.corpus_file_id = f.id
WHERE c.fact_id IS NOT NULL AND c.audience IS NULL
  AND (f.sp_origin <> 'sharepoint' OR (b.binding_state = 'verified' AND b.acl_set_id IS NOT NULL))
GROUP BY 1, 2, 3
"""

MAINTAINED = "SELECT corpus_id, acl_set_id, fact_id, documents_count FROM node_collection_acl_membership"


@pytest.fixture
def engine(pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by) VALUES "
                "('col_a', 'col_a', 'col_a', 'u'), ('col_b', 'col_b', 'col_b', 'u')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO sp_drives (connection_id, drive_id, site_id, web_url, delta_status, delta_synced_at) "
                "VALUES ('conn', 'drv', 'site', 'https://x', 'ok', now()), "
                "('conn', 'drv2', 'site', 'https://x', 'ok', now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO sp_acl_sets (id, connection_id, drive_id, root_item_id, version, status, fetched_at) "
                "OVERRIDING SYSTEM VALUE VALUES (1, 'conn', 'drv', 'r1', 1, 'ok', now()), "
                "(2, 'conn', 'drv', 'r2', 1, 'ok', now()), (3, 'conn', 'drv2', 'r3', 1, 'ok', now())"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status, sp_origin) VALUES "
                "('f_plain', 'col_a', 'p.md', 's', 'indexed', 'non_sharepoint'), "
                "('f_s1', 'col_a', 's1.md', 's', 'indexed', 'sharepoint'), "
                "('f_s1b', 'col_a', 's1b.md', 's', 'indexed', 'sharepoint'), "
                "('f_s2', 'col_a', 's2.md', 's', 'indexed', 'sharepoint'), "
                "('f_s3', 'col_a', 's3.md', 's', 'indexed', 'sharepoint'), "
                "('f_unverified', 'col_a', 'u.md', 's', 'indexed', 'sharepoint'), "
                "('f_unbound', 'col_a', 'n.md', 's', 'indexed', 'sharepoint'), "
                "('f_other', 'col_b', 'o.md', 's', 'indexed', 'non_sharepoint')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO sp_file_bindings (corpus_file_id, corpus_id, connection_id, site_id, drive_id, item_id, "
                "acl_set_id, binding_state, binding_version) VALUES "
                "('f_s1', 'col_a', 'conn', 'site', 'drv', 'i1', 1, 'verified', 1), "
                "('f_s1b', 'col_a', 'conn', 'site', 'drv', 'i1b', 1, 'verified', 1), "
                "('f_s2', 'col_a', 'conn', 'site', 'drv', 'i2', 2, 'verified', 1), "
                "('f_s3', 'col_a', 'conn', 'site', 'drv2', 'i3', 3, 'verified', 1), "
                "('f_unverified', 'col_a', 'conn', 'site', 'drv', 'iu', 2, 'unverified', 1)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO nodes (id, type) VALUES ('n1', 'client'), ('n2', 'client'), ('n3', 'person'), "
                "('n4', 'person')"
            )
        )
        conn.execute(sa.text("INSERT INTO edges (id, src, dst, type) VALUES ('e1', 'n1', 'n2', 'works_with')"))
    return pg_engine_at_head


def _claims(conn, rows: list[tuple]) -> None:
    for claim_id, fact_id, edge_id, file_id, audience in rows:
        conn.execute(
            sa.text(
                "INSERT INTO claims (id, fact_id, edge_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash, "
                "audience) SELECT :id, :fact, :edge, :file, f.corpus_id, 's', 'q', CAST(:qh AS text), :aud "
                "FROM corpus_files f WHERE f.id = :file_key"
            ),
            {
                "id": claim_id,
                "qh": claim_id,
                "file_key": file_id,
                "fact": fact_id,
                "edge": edge_id,
                "file": file_id,
                "aud": audience,
            },
        )


def _assert_consistent(engine) -> set[tuple]:
    with engine.connect() as conn:
        expected = {tuple(r) for r in conn.execute(sa.text(EXPECTED))}
        maintained = {tuple(r) for r in conn.execute(sa.text(MAINTAINED))}
    assert maintained == expected
    return maintained


def _seed_claims(engine) -> None:
    with engine.begin() as conn:
        _claims(
            conn,
            [
                ("c1", "n1", None, "f_plain", None),
                ("c2", "n1", None, "f_plain", None),
                ("c3", "n1", None, "f_s1", None),
                ("c4", "n1", None, "f_s1b", None),
                ("c5", "n2", None, "f_s1", None),
                ("c6", "n2", None, "f_s2", None),
                ("c7", "n3", None, "f_s3", None),
                ("c8", "n3", None, "f_unverified", None),
                ("c9", "n3", None, "f_unbound", None),
                ("c10", "n1", None, "f_s2", "board"),
                ("c11", None, "e1", "f_s1", None),
                ("c12", "n4", None, "f_other", None),
            ],
        )


def test_every_write_path_keeps_the_table_equal_to_a_full_recompute(engine):
    _seed_claims(engine)
    rows = _assert_consistent(engine)
    assert ("col_a", 0, "n1", 1) in rows
    assert ("col_a", 1, "n1", 2) in rows

    steps = [
        "DELETE FROM claims WHERE id = 'c2'",
        "DELETE FROM claims WHERE corpus_file_id = 'f_s1b'",
        "UPDATE sp_file_bindings SET acl_set_id = 2 WHERE corpus_file_id = 'f_s1'",
        "UPDATE sp_file_bindings SET binding_state = 'unverified' WHERE corpus_file_id = 'f_s2'",
        "UPDATE sp_file_bindings SET binding_state = 'verified' WHERE corpus_file_id = 'f_unverified'",
        "DELETE FROM sp_acl_sets WHERE id = 3",
        "UPDATE corpus_files SET sp_origin = 'non_sharepoint' WHERE id = 'f_unbound'",
        "UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = 'f_plain'",
        (
            "INSERT INTO sp_file_bindings (corpus_file_id, corpus_id, connection_id, site_id, drive_id, item_id, "
            "acl_set_id, binding_state, binding_version) "
            "VALUES ('f_plain', 'col_a', 'conn', 'site', 'drv', 'ip', 1, 'verified', 1)"
        ),
        "UPDATE claims SET audience = NULL WHERE id = 'c10'",
        "UPDATE claims SET fact_id = 'n1' WHERE fact_id = 'n2'",
        "DELETE FROM nodes WHERE id = 'n3'",
        "UPDATE claims SET corpus_id = 'col_b' WHERE corpus_id = 'col_a'",
        "UPDATE claims SET corpus_id = 'col_a' WHERE corpus_file_id <> 'f_other'",
        "DELETE FROM corpus_files WHERE id = 'f_s1'",
        "DELETE FROM sp_drives WHERE drive_id = 'drv'",
        "DELETE FROM file_corpora WHERE id = 'col_b'",
        "TRUNCATE sp_file_bindings",
    ]
    for step in steps:
        with engine.begin() as conn:
            conn.execute(sa.text(step))
        _assert_consistent(engine)

    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE node_collection_acl_membership SET documents_count = 99 WHERE corpus_id = 'col_b'")
        )
        conn.execute(sa.text("SELECT ncam_rebuild('col_b')"))
    _assert_consistent(engine)


def _waiting_on_lock(engine, query_prefix: str) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                sa.text(
                    "SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND query LIKE :q "
                    "AND datname = current_database()"
                ),
                {"q": f"{query_prefix}%"},
            ).first()
        )


def _run_blocked(engine, sql: str, query_prefix: str) -> tuple[threading.Thread, list[sa.exc.DBAPIError]]:
    errors: list[sa.exc.DBAPIError] = []

    def work() -> None:
        try:
            with engine.begin() as conn:
                conn.execute(sa.text(sql))
        except sa.exc.DBAPIError as exc:
            errors.append(exc)

    thread = threading.Thread(target=work)
    thread.start()
    deadline = time.monotonic() + 10
    while not _waiting_on_lock(engine, query_prefix):
        assert thread.is_alive(), errors
        assert time.monotonic() < deadline, "second writer never waited on the first"
    return thread, errors


def _ingest(claim_id: str, fact_id: str) -> str:
    return (
        "INSERT INTO claims (id, fact_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash) "
        f"VALUES ('{claim_id}', '{fact_id}', 'f_s1', 'col_a', 's', 'q', '{claim_id}')"
    )


SET_CHANGE = "UPDATE sp_file_bindings SET acl_set_id = 2 WHERE corpus_file_id = 'f_s1'"


@pytest.mark.parametrize(
    ("held_sql", "waiting_sql", "present", "absent"),
    [
        (_ingest("c_new", "n4"), SET_CHANGE, ("col_a", 2, "n4", 1), 1),
        (SET_CHANGE, _ingest("c_new", "n4"), ("col_a", 2, "n4", 1), 1),
        (_ingest("c_new", "n4"), _ingest("c_new2", "n4"), ("col_a", 1, "n4", 1), None),
        ("DELETE FROM claims WHERE id = 'c5'", _ingest("c_new", "n2"), ("col_a", 1, "n2", 1), None),
    ],
    ids=["ingest-then-set-change", "set-change-then-ingest", "two-ingests", "delete-last-then-ingest"],
)
def test_concurrent_writes_on_the_same_file_serialize(engine, held_sql, waiting_sql, present, absent):
    _seed_claims(engine)
    with engine.connect() as held:
        transaction = held.begin()
        held.execute(sa.text(held_sql))
        waiting, errors = _run_blocked(engine, waiting_sql, waiting_sql[:20])
        transaction.commit()
    waiting.join(timeout=10)
    assert not waiting.is_alive()
    assert not errors
    rows = _assert_consistent(engine)
    assert present in rows
    if absent is not None:
        assert not any(r[1] == absent and r[2] == present[2] for r in rows)


def test_a_write_under_repeatable_read_is_refused(engine):
    with (
        pytest.raises(sa.exc.DBAPIError, match="only under READ COMMITTED"),
        engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn,
        conn.begin(),
    ):
        _claims(conn, [("c_rr", "n1", None, "f_s1", None)])
    _assert_consistent(engine)


def _claim_sql(claim_id: str, file_id: str) -> str:
    return (
        "INSERT INTO claims (id, fact_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash) "
        f"VALUES ('{claim_id}', 'n4', '{file_id}', 'col_a', 's', 'q', '{claim_id}')"
    )


def test_multi_file_evidence_writers_in_opposite_order_do_not_deadlock(engine):
    from src.sharepoint_access import acl_facets

    _seed_claims(engine)
    lock = "SELECT ncam_lock_claim_files(ARRAY['f_s1', 'f_s2'])"
    with engine.connect() as held:
        transaction = held.begin()
        acl_facets.lock_claim_files(held, ["f_s2", "f_s1", None])
        held.execute(sa.text(_claim_sql("c_t1a", "f_s1")))
        waiting, errors = _run_blocked(
            engine, f"{lock}; {_claim_sql('c_t2a', 'f_s2')}; {_claim_sql('c_t2b', 'f_s1')}", lock[:20]
        )
        held.execute(sa.text(_claim_sql("c_t1b", "f_s2")))
        transaction.commit()
    waiting.join(timeout=10)
    assert not waiting.is_alive()
    assert not errors
    rows = _assert_consistent(engine)
    assert ("col_a", 1, "n4", 1) in rows
    assert ("col_a", 2, "n4", 1) in rows


def test_a_bulk_claim_write_in_one_collection_does_not_pause_another(engine):
    bulk = (
        "SELECT ncam_lock_files(array_fill('col_a'::text, ARRAY[2000]), "
        "ARRAY(SELECT 'bulk_' || g FROM generate_series(1, 2000) g))"
    )
    with engine.connect() as held:
        transaction = held.begin()
        held.execute(sa.text(bulk))
        with engine.begin() as other:
            other.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
            _claims(other, [("c_b", "n4", None, "f_other", None)])
        transaction.rollback()
    assert ("col_b", 0, "n4", 1) in _assert_consistent(engine)
