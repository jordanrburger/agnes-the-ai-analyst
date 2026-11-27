PASSAGE_WINDOW_SQL = """
WITH file_chunks AS NOT MATERIALIZED (
    SELECT c.id, c.ordinal, c.section_path, c.text FROM {chunks}
    WHERE c.corpus_id = {bind}corpus_id AND c.file_id = {bind}file_id
), hit AS (
    SELECT c.id, c.ordinal FROM file_chunks c WHERE c.id = {bind}chunk_id
    AND EXISTS (
        SELECT 1 FROM {files} WHERE f.id = {bind}file_id AND f.corpus_id = {bind}corpus_id
        AND f.sha256 = {bind}revision AND f.processing_status = 'indexed'
    )
), window_ids AS (
    (SELECT c.id FROM file_chunks c JOIN hit h ON c.ordinal < h.ordinal ORDER BY c.ordinal DESC, c.id DESC LIMIT 1)
    UNION ALL SELECT id FROM hit UNION ALL
    (SELECT c.id FROM file_chunks c JOIN hit h ON c.ordinal > h.ordinal ORDER BY c.ordinal, c.id LIMIT 1)
)
SELECT c.id AS chunk_id, c.ordinal, c.section_path, c.text
FROM file_chunks c JOIN window_ids ids ON ids.id = c.id
ORDER BY c.ordinal
"""
