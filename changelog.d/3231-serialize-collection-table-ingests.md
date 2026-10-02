### Fixed

- Several table files (csv, tsv, json, jsonl, parquet, xlsx) uploaded to one collection at about the same time, including as members of a zip bundle, are now ingested one at a time per collection. Previously a valid file could be rejected with "Unique file handle conflict", or reach `indexed` without a query view so `/api/query` answered "Table ... does not exist".
- A table file is marked `indexed` only once its query view answers. If the view is still missing after one retried rebuild, the file is left `needs_review` with a `table_view_unavailable` reason instead of claiming success; reingesting it recovers it.
