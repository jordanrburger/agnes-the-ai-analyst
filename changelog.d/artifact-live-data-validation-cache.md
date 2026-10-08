### Fixed
- Opening an artifact with many live-data queries no longer stalls the whole instance. Each data request re-checked the SQL of every query in the artifact, so an artifact with 50 queries cost 2,500 SQL parses per page view; the per-query verdicts are now reused until the SQL, the catalog's remote tables or `query.max_sql_bytes` change.
