\set ON_ERROR_STOP on
SET default_transaction_read_only = on;
SET statement_timeout = '120s';

WITH volume AS (
    SELECT
        (SELECT NULLIF(reltuples, -1) FROM pg_class WHERE oid = to_regclass('corpus_files')) AS files,
        (SELECT NULLIF(reltuples, -1) FROM pg_class WHERE oid = to_regclass('corpus_chunks')) AS chunks,
        (SELECT COUNT(*) FROM claims) AS claims,
        (SELECT COUNT(DISTINCT corpus_file_id) FROM claims) AS claim_files
),
size AS (
    SELECT
        pg_total_relation_size('corpus_chunks') AS chunk_bytes,
        (
            SELECT SUM(pg_total_relation_size(to_regclass(name)))
            FROM unnest(ARRAY[
                'claims', 'nodes', 'edges', 'node_aliases', 'node_alias_sources', 'node_alias_file_sources',
                'node_collection_membership', 'node_collection_acl_membership', 'edge_collection_membership',
                'node_collection_type_counts', 'facts_llm_cache', 'graph_ingest_runs', 'graph_collection_stats'
            ]) AS graph_table(name)
        ) AS graph_bytes
),
tokens AS (
    SELECT
        SUM((llm_usage::jsonb ->> 'input_tokens')::numeric)
            / NULLIF(SUM((llm_usage::jsonb ->> 'documents')::numeric), 0) AS input_per_document,
        SUM((llm_usage::jsonb ->> 'output_tokens')::numeric)
            / NULLIF(SUM((llm_usage::jsonb ->> 'documents')::numeric), 0) AS output_per_document
    FROM graph_ingest_runs
),
reads AS (
    SELECT action, percentile_cont(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms
    FROM audit_log
    WHERE "timestamp" > now() - INTERVAL '30 days'
        AND action IN ('graph.search', 'graph.edges', 'graph.neighbors', 'graph.claims')
    GROUP BY action
),
measured(metric, value) AS (
    SELECT 'chunk bytes per chunk', chunk_bytes / NULLIF(chunks, 0) FROM volume, size
    UNION ALL
    SELECT 'chunk bytes per file', chunk_bytes / NULLIF(files, 0) FROM volume, size
    UNION ALL
    SELECT 'graph bytes per claim', graph_bytes / NULLIF(claims, 0) FROM volume, size
    UNION ALL
    SELECT 'graph bytes per file with claims', graph_bytes / NULLIF(claim_files, 0) FROM volume, size
    UNION ALL
    SELECT 'input tokens per extracted document', input_per_document FROM tokens
    UNION ALL
    SELECT 'output tokens per extracted document', output_per_document FROM tokens
    UNION ALL
    SELECT action || ' p95 ms, last 30 days', p95_ms FROM reads
),
baseline(metric, value) AS (
    VALUES
        ('chunk bytes per chunk', 6300),
        ('chunk bytes per file', 322000),
        ('graph bytes per claim', 4900),
        ('graph bytes per file with claims', 207000),
        ('input tokens per extracted document', 11400),
        ('output tokens per extracted document', 1000),
        ('graph.search p95 ms, last 30 days', 3500),
        ('graph.edges p95 ms, last 30 days', 14000),
        ('graph.neighbors p95 ms, last 30 days', 1300),
        ('graph.claims p95 ms, last 30 days', 420)
)
SELECT
    baseline.metric,
    baseline.value AS documented,
    round(measured.value::numeric) AS measured,
    CASE
        WHEN measured.value IS NULL THEN 'no data'
        WHEN (SELECT COALESCE(files, 0) FROM volume) < 10000 THEN 'too few files to compare'
        WHEN measured.value > baseline.value * 1.5 THEN 'OVER'
        ELSE 'ok'
    END AS verdict
FROM baseline
LEFT JOIN measured USING (metric)
ORDER BY baseline.metric;
