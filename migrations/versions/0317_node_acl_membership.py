"""node acl membership: fact counts per collection and SharePoint ACL set

Revision ID: 0317_node_acl_membership
Revises: 0311_sharepoint_chat_marks
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0317_node_acl_membership"
down_revision: str | Sequence[str] | None = "0311_sharepoint_chat_marks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOCK_CLASS_ID = 0x4E43414D
FILE_LOCK_CLASS_ID = 0x4E43414E
FILE_LOCK_BUCKETS = 64

_FUNCTIONS = (
    """
CREATE FUNCTION ncam_read_key(p_sp_origin text, p_binding_state text, p_acl_set_id bigint) RETURNS bigint
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN p_sp_origin <> 'sharepoint' THEN 0::bigint
                WHEN p_binding_state = 'verified' THEN p_acl_set_id END
$$
""",
    f"""
CREATE FUNCTION ncam_lock(p_corpus_ids text[], p_exclusive boolean) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    lock_key integer;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'node_collection_acl_membership is maintained only under READ COMMITTED, not %',
            current_setting('transaction_isolation');
    END IF;
    FOR lock_key IN
        SELECT DISTINCT hashtext(x) FROM unnest(p_corpus_ids) AS x WHERE x IS NOT NULL ORDER BY 1
    LOOP
        IF p_exclusive THEN
            PERFORM pg_advisory_xact_lock({LOCK_CLASS_ID}, lock_key);
        ELSE
            PERFORM pg_advisory_xact_lock_shared({LOCK_CLASS_ID}, lock_key);
        END IF;
    END LOOP;
END
$$
""",
    f"""
CREATE FUNCTION ncam_lock_files(p_corpus_ids text[], p_file_ids text[]) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    lock_key integer;
BEGIN
    FOR lock_key IN
        SELECT DISTINCT hashtext(u.corpus_id || '/' || abs(hashtext(u.file_id) % {FILE_LOCK_BUCKETS}))
        FROM unnest(p_corpus_ids, p_file_ids) AS u(corpus_id, file_id)
        WHERE u.corpus_id IS NOT NULL AND u.file_id IS NOT NULL ORDER BY 1
    LOOP
        PERFORM pg_advisory_xact_lock({FILE_LOCK_CLASS_ID}, lock_key);
    END LOOP;
END
$$
""",
    """
CREATE FUNCTION ncam_lock_claim_files(p_file_ids text[]) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM ncam_lock(ARRAY(SELECT DISTINCT f.corpus_id FROM corpus_files f WHERE f.id = ANY(p_file_ids)), false);
    PERFORM ncam_lock_files(array_agg(f.corpus_id), array_agg(f.id)) FROM corpus_files f WHERE f.id = ANY(p_file_ids);
END
$$
""",
    """
CREATE FUNCTION ncam_apply(p_corpus_ids text[], p_acl_set_ids bigint[], p_fact_ids text[], p_deltas bigint[])
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO node_collection_acl_membership AS m (corpus_id, acl_set_id, fact_id, documents_count)
    SELECT u.corpus_id, u.acl_set_id, u.fact_id, SUM(u.delta)::integer
    FROM unnest(p_corpus_ids, p_acl_set_ids, p_fact_ids, p_deltas) AS u(corpus_id, acl_set_id, fact_id, delta)
    WHERE u.acl_set_id IS NOT NULL
    GROUP BY u.corpus_id, u.acl_set_id, u.fact_id
    HAVING SUM(u.delta) <> 0
    ORDER BY u.corpus_id, u.acl_set_id, u.fact_id
    ON CONFLICT (corpus_id, acl_set_id, fact_id)
    DO UPDATE SET documents_count = m.documents_count + EXCLUDED.documents_count;
    DELETE FROM node_collection_acl_membership m
    USING unnest(p_corpus_ids, p_acl_set_ids, p_fact_ids) AS u(corpus_id, acl_set_id, fact_id)
    WHERE m.corpus_id = u.corpus_id AND m.acl_set_id = u.acl_set_id AND m.fact_id = u.fact_id
      AND m.documents_count <= 0;
END
$$
""",
    """
CREATE FUNCTION ncam_apply_claim_groups(p_corpus_ids text[], p_file_ids text[], p_fact_ids text[], p_deltas bigint[])
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    k_corpus text[];
    k_set bigint[];
    k_fact text[];
    k_delta bigint[];
BEGIN
    IF p_corpus_ids IS NULL THEN
        RETURN;
    END IF;
    PERFORM ncam_lock(p_corpus_ids, false);
    PERFORM ncam_lock_files(p_corpus_ids, p_file_ids);
    SELECT array_agg(s.corpus_id), array_agg(s.read_key), array_agg(s.fact_id), array_agg(s.doc_delta)
    INTO k_corpus, k_set, k_fact, k_delta
    FROM (
        SELECT g.corpus_id, ncam_read_key(f.sp_origin, b.binding_state, b.acl_set_id) AS read_key, g.fact_id,
               (p.now_n > 0)::int - ((p.now_n - g.delta) > 0)::int AS doc_delta
        FROM unnest(p_corpus_ids, p_file_ids, p_fact_ids, p_deltas) AS g(corpus_id, file_id, fact_id, delta)
        JOIN corpus_files f ON f.id = g.file_id
        LEFT JOIN sp_file_bindings b ON b.corpus_file_id = g.file_id
        CROSS JOIN LATERAL (
            SELECT count(*) AS now_n FROM claims c
            WHERE c.corpus_file_id = g.file_id AND c.fact_id = g.fact_id
              AND c.corpus_id = g.corpus_id AND c.audience IS NULL
        ) p
    ) s
    WHERE s.doc_delta <> 0 AND s.read_key IS NOT NULL;
    IF k_corpus IS NOT NULL THEN
        PERFORM ncam_apply(k_corpus, k_set, k_fact, k_delta);
    END IF;
END
$$
""",
    """
CREATE FUNCTION ncam_claims_changed() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    g_corpus text[];
    g_file text[];
    g_fact text[];
    g_delta bigint[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(s.corpus_id), array_agg(s.corpus_file_id), array_agg(s.fact_id), array_agg(s.n)
        INTO g_corpus, g_file, g_fact, g_delta
        FROM (
            SELECT corpus_id, corpus_file_id, fact_id, count(*) AS n FROM ncam_new_claims
            WHERE fact_id IS NOT NULL AND audience IS NULL GROUP BY corpus_id, corpus_file_id, fact_id
        ) s;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(s.corpus_id), array_agg(s.corpus_file_id), array_agg(s.fact_id), array_agg(s.n)
        INTO g_corpus, g_file, g_fact, g_delta
        FROM (
            SELECT corpus_id, corpus_file_id, fact_id, -count(*) AS n FROM ncam_old_claims
            WHERE fact_id IS NOT NULL AND audience IS NULL GROUP BY corpus_id, corpus_file_id, fact_id
        ) s;
    ELSE
        SELECT array_agg(s.corpus_id), array_agg(s.corpus_file_id), array_agg(s.fact_id), array_agg(s.n)
        INTO g_corpus, g_file, g_fact, g_delta
        FROM (
            SELECT corpus_id, corpus_file_id, fact_id, SUM(d)::bigint AS n
            FROM (
                SELECT corpus_id, corpus_file_id, fact_id, 1 AS d FROM ncam_new_claims
                WHERE fact_id IS NOT NULL AND audience IS NULL
                UNION ALL
                SELECT corpus_id, corpus_file_id, fact_id, -1 AS d FROM ncam_old_claims
                WHERE fact_id IS NOT NULL AND audience IS NULL
            ) x
            GROUP BY corpus_id, corpus_file_id, fact_id
            HAVING SUM(d) <> 0
        ) s;
    END IF;
    PERFORM ncam_apply_claim_groups(g_corpus, g_file, g_fact, g_delta);
    RETURN NULL;
END
$$
""",
    """
CREATE FUNCTION ncam_move_files(p_file_ids text[], p_old_keys bigint[], p_new_keys bigint[])
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    k_corpus text[];
    k_set bigint[];
    k_fact text[];
    k_delta bigint[];
BEGIN
    SELECT array_agg(m.corpus_id), array_agg(m.read_key), array_agg(m.fact_id), array_agg(m.delta)
    INTO k_corpus, k_set, k_fact, k_delta
    FROM (
        SELECT c.corpus_id, u.old_key AS read_key, c.fact_id, -1::bigint AS delta
        FROM unnest(p_file_ids, p_old_keys, p_new_keys) AS u(file_id, old_key, new_key)
        CROSS JOIN LATERAL (
            SELECT DISTINCT c.corpus_id, c.fact_id FROM claims c
            WHERE c.corpus_file_id = u.file_id AND c.fact_id IS NOT NULL AND c.audience IS NULL
        ) c
        WHERE u.old_key IS NOT NULL
        UNION ALL
        SELECT c.corpus_id, u.new_key, c.fact_id, 1::bigint
        FROM unnest(p_file_ids, p_old_keys, p_new_keys) AS u(file_id, old_key, new_key)
        CROSS JOIN LATERAL (
            SELECT DISTINCT c.corpus_id, c.fact_id FROM claims c
            WHERE c.corpus_file_id = u.file_id AND c.fact_id IS NOT NULL AND c.audience IS NULL
        ) c
        WHERE u.new_key IS NOT NULL
    ) m;
    IF k_corpus IS NOT NULL THEN
        PERFORM ncam_apply(k_corpus, k_set, k_fact, k_delta);
    END IF;
END
$$
""",
    """
CREATE FUNCTION ncam_bindings_changed() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    b_file text[];
    b_old_state text[];
    b_old_set bigint[];
    b_new_state text[];
    b_new_set bigint[];
    b_corpus text[];
    m_file text[];
    m_old bigint[];
    m_new bigint[];
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT array_agg(n.corpus_file_id), array_agg(NULL::text), array_agg(NULL::bigint),
               array_agg(n.binding_state), array_agg(n.acl_set_id), array_agg(n.corpus_id)
        INTO b_file, b_old_state, b_old_set, b_new_state, b_new_set, b_corpus
        FROM ncam_new_bindings n;
    ELSIF TG_OP = 'DELETE' THEN
        SELECT array_agg(o.corpus_file_id), array_agg(o.binding_state), array_agg(o.acl_set_id),
               array_agg(NULL::text), array_agg(NULL::bigint), array_agg(o.corpus_id)
        INTO b_file, b_old_state, b_old_set, b_new_state, b_new_set, b_corpus
        FROM ncam_old_bindings o;
    ELSE
        SELECT array_agg(COALESCE(n.corpus_file_id, o.corpus_file_id)), array_agg(o.binding_state),
               array_agg(o.acl_set_id), array_agg(n.binding_state), array_agg(n.acl_set_id),
               array_agg(COALESCE(n.corpus_id, o.corpus_id))
        INTO b_file, b_old_state, b_old_set, b_new_state, b_new_set, b_corpus
        FROM ncam_old_bindings o FULL JOIN ncam_new_bindings n ON n.corpus_file_id = o.corpus_file_id
        WHERE (o.binding_state, o.acl_set_id) IS DISTINCT FROM (n.binding_state, n.acl_set_id);
    END IF;
    IF b_file IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT array_agg(k.file_id), array_agg(k.old_key), array_agg(k.new_key)
    INTO m_file, m_old, m_new
    FROM (
        SELECT u.file_id, ncam_read_key(f.sp_origin, u.old_state, u.old_set) AS old_key,
               ncam_read_key(f.sp_origin, u.new_state, u.new_set) AS new_key
        FROM unnest(b_file, b_old_state, b_old_set, b_new_state, b_new_set)
             AS u(file_id, old_state, old_set, new_state, new_set)
        JOIN corpus_files f ON f.id = u.file_id
    ) k
    WHERE k.old_key IS DISTINCT FROM k.new_key;
    IF m_file IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM ncam_lock(b_corpus, true);
    PERFORM ncam_move_files(m_file, m_old, m_new);
    RETURN NULL;
END
$$
""",
    """
CREATE FUNCTION ncam_files_changed() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    m_file text[];
    m_old bigint[];
    m_new bigint[];
    m_corpus text[];
BEGIN
    SELECT array_agg(n.id),
           array_agg(ncam_read_key(o.sp_origin, b.binding_state, b.acl_set_id)),
           array_agg(ncam_read_key(n.sp_origin, b.binding_state, b.acl_set_id)),
           array_agg(n.corpus_id) || array_agg(o.corpus_id)
    INTO m_file, m_old, m_new, m_corpus
    FROM ncam_old_files o
    JOIN ncam_new_files n ON n.id = o.id
    LEFT JOIN sp_file_bindings b ON b.corpus_file_id = n.id
    WHERE o.sp_origin IS DISTINCT FROM n.sp_origin
      AND ncam_read_key(o.sp_origin, b.binding_state, b.acl_set_id)
          IS DISTINCT FROM ncam_read_key(n.sp_origin, b.binding_state, b.acl_set_id);
    IF m_file IS NULL THEN
        RETURN NULL;
    END IF;
    PERFORM ncam_lock(m_corpus, true);
    PERFORM ncam_move_files(m_file, m_old, m_new);
    RETURN NULL;
END
$$
""",
    """
CREATE FUNCTION ncam_file_deleting() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    old_key bigint;
BEGIN
    SELECT ncam_read_key(OLD.sp_origin, b.binding_state, b.acl_set_id) INTO old_key
    FROM (SELECT 1) AS one LEFT JOIN sp_file_bindings b ON b.corpus_file_id = OLD.id;
    IF old_key IS NOT NULL AND EXISTS (
        SELECT 1 FROM claims c WHERE c.corpus_file_id = OLD.id AND c.fact_id IS NOT NULL AND c.audience IS NULL
    ) THEN
        PERFORM ncam_lock(ARRAY[OLD.corpus_id], true);
        PERFORM ncam_move_files(ARRAY[OLD.id], ARRAY[old_key], ARRAY[NULL::bigint]);
    END IF;
    RETURN OLD;
END
$$
""",
    """
CREATE FUNCTION ncam_truncated() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'sp_file_bindings' THEN
        DELETE FROM node_collection_acl_membership WHERE acl_set_id <> 0;
    ELSE
        DELETE FROM node_collection_acl_membership;
    END IF;
    RETURN NULL;
END
$$
""",
    """
CREATE FUNCTION ncam_rebuild(p_corpus_id text) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    written integer;
BEGIN
    PERFORM ncam_lock(ARRAY[p_corpus_id], true);
    DELETE FROM node_collection_acl_membership WHERE corpus_id = p_corpus_id;
    INSERT INTO node_collection_acl_membership (corpus_id, acl_set_id, fact_id, documents_count)
    SELECT c.corpus_id, k.read_key, c.fact_id, count(DISTINCT c.corpus_file_id)
    FROM claims c
    JOIN corpus_files f ON f.id = c.corpus_file_id
    LEFT JOIN sp_file_bindings b ON b.corpus_file_id = c.corpus_file_id
    CROSS JOIN LATERAL (SELECT ncam_read_key(f.sp_origin, b.binding_state, b.acl_set_id) AS read_key) k
    WHERE c.corpus_id = p_corpus_id AND c.fact_id IS NOT NULL AND c.audience IS NULL AND k.read_key IS NOT NULL
    GROUP BY c.corpus_id, k.read_key, c.fact_id;
    GET DIAGNOSTICS written = ROW_COUNT;
    RETURN written;
END
$$
""",
)

_TRIGGERS = (
    ("trg_claims_ncam_insert", "AFTER INSERT", "claims", "NEW TABLE AS ncam_new_claims", "ncam_claims_changed"),
    ("trg_claims_ncam_delete", "AFTER DELETE", "claims", "OLD TABLE AS ncam_old_claims", "ncam_claims_changed"),
    (
        "trg_claims_ncam_update",
        "AFTER UPDATE",
        "claims",
        "OLD TABLE AS ncam_old_claims NEW TABLE AS ncam_new_claims",
        "ncam_claims_changed",
    ),
    (
        "trg_sp_file_bindings_ncam_insert",
        "AFTER INSERT",
        "sp_file_bindings",
        "NEW TABLE AS ncam_new_bindings",
        "ncam_bindings_changed",
    ),
    (
        "trg_sp_file_bindings_ncam_delete",
        "AFTER DELETE",
        "sp_file_bindings",
        "OLD TABLE AS ncam_old_bindings",
        "ncam_bindings_changed",
    ),
    (
        "trg_sp_file_bindings_ncam_update",
        "AFTER UPDATE",
        "sp_file_bindings",
        "OLD TABLE AS ncam_old_bindings NEW TABLE AS ncam_new_bindings",
        "ncam_bindings_changed",
    ),
    (
        "trg_corpus_files_ncam_update",
        "AFTER UPDATE",
        "corpus_files",
        "OLD TABLE AS ncam_old_files NEW TABLE AS ncam_new_files",
        "ncam_files_changed",
    ),
    ("trg_corpus_files_ncam_delete", "BEFORE DELETE", "corpus_files", None, "ncam_file_deleting"),
    ("trg_claims_ncam_truncate", "AFTER TRUNCATE", "claims", "", "ncam_truncated"),
    ("trg_corpus_files_ncam_truncate", "AFTER TRUNCATE", "corpus_files", "", "ncam_truncated"),
    ("trg_sp_file_bindings_ncam_truncate", "AFTER TRUNCATE", "sp_file_bindings", "", "ncam_truncated"),
)

_FUNCTION_SIGNATURES = (
    "ncam_rebuild(text)",
    "ncam_truncated()",
    "ncam_file_deleting()",
    "ncam_files_changed()",
    "ncam_bindings_changed()",
    "ncam_move_files(text[], bigint[], bigint[])",
    "ncam_claims_changed()",
    "ncam_apply_claim_groups(text[], text[], text[], bigint[])",
    "ncam_apply(text[], bigint[], text[], bigint[])",
    "ncam_lock_claim_files(text[])",
    "ncam_lock_files(text[], text[])",
    "ncam_lock(text[], boolean)",
    "ncam_read_key(text, text, bigint)",
)

_BACKFILL = """
INSERT INTO node_collection_acl_membership (corpus_id, acl_set_id, fact_id, documents_count)
SELECT c.corpus_id, k.read_key, c.fact_id, count(DISTINCT c.corpus_file_id)
FROM claims c
JOIN corpus_files f ON f.id = c.corpus_file_id
LEFT JOIN sp_file_bindings b ON b.corpus_file_id = c.corpus_file_id
CROSS JOIN LATERAL (SELECT ncam_read_key(f.sp_origin, b.binding_state, b.acl_set_id) AS read_key) k
WHERE c.fact_id IS NOT NULL AND c.audience IS NULL AND k.read_key IS NOT NULL
GROUP BY c.corpus_id, k.read_key, c.fact_id
"""


def upgrade() -> None:
    op.create_table(
        "node_collection_acl_membership",
        sa.Column("corpus_id", sa.String(), nullable=False),
        sa.Column("acl_set_id", sa.BigInteger(), nullable=False),
        sa.Column("fact_id", sa.String(), nullable=False),
        sa.Column("documents_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("corpus_id", "acl_set_id", "fact_id", name="pk_node_collection_acl_membership"),
    )
    for function in _FUNCTIONS:
        op.execute(function)
    for name, event, table, referencing, function in _TRIGGERS:
        level = "ROW" if referencing is None else "STATEMENT"
        transition = f"REFERENCING {referencing} " if referencing else ""
        op.execute(
            f"CREATE TRIGGER {name} {event} ON {table} {transition}FOR EACH {level} EXECUTE FUNCTION {function}()"
        )
    op.execute(_BACKFILL)
    op.create_index(
        "ix_node_collection_acl_membership_fact",
        "node_collection_acl_membership",
        ["fact_id", "acl_set_id", "corpus_id"],
    )


def downgrade() -> None:
    for trigger, _event, table, _referencing, _function in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
    for signature in _FUNCTION_SIGNATURES:
        op.execute(f"DROP FUNCTION IF EXISTS {signature}")
    op.drop_table("node_collection_acl_membership")
