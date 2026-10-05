---
paths: ["connectors/**", "src/orchestrator.py", "src/orchestrator_security.py", "src/remote_attach*.py", "src/remote_engines.py", "src/parquet_publish.py"]
---

# Connectors and the extract.duckdb contract

Every source writes `/data/extracts/<source>/extract.duckdb` (+ `data/*.parquet`),
discovered by path; the orchestrator treats it as untrusted input.

1. Give every `extract.duckdb` a `_meta` table with exactly `table_name`,
   `description`, `rows`, `size_bytes`, `extracted_at`, `query_mode`, one row
   per table, each name matching `^[a-zA-Z_][a-zA-Z0-9_]{0,63}$` and backed by
   a view, because the orchestrator skips anything else. Check: the
   connector's own fixture test; `connectors/keboola/extractor.py` is the model.
2. Publish atomically: build `extract.duckdb` beside the target and move it
   over; write a parquet through `atomic_publish` (or `atomic_publish_temp_path`
   + `atomic_publish_finalize`) from `src/parquet_publish.py`, never
   `pq.write_table`/`to_parquet`/`COPY … TO` onto the destination, which the
   hasher, views and `agnes pull` treat as complete. Check:
   `tests/test_review_gate_coverage.py` keeps the architecture reviewer on it.
3. Write one `_remote_attach` row per alias (`alias`, `extension`, `url`,
   `token_env`) for a `query_mode='remote'` table served through an ATTACH
   view; an engine that ships each statement upstream (registered in
   `src/remote_engines.py`, like Databricks) needs one only for its optional
   ATTACH. Check: `scripts/verify_syncmap.py`.
4. Keep credentials out of `extract.duckdb`: the extension must pass
   `is_extension_allowed`, the `token_env` `is_token_env_allowed`, and the
   `url` `is_attach_host_allowed` (`src/orchestrator_security.py`), or the
   ATTACH is refused. Check: `tests/test_orchestrator_remote_attach_security.py`.
5. In `rebuild_from_registry`, call `disarm_remote_attach` on every
   nothing-to-build branch instead of returning with the row intact, and never
   bypass `src/remote_attach_gate.py`, because `table_registry`, not the file,
   decides which source may still authenticate upstream. Delete neither the
   extract directory nor existing `sync_state` rows. Check:
   `tests/test_remote_attach_registry_gate.py`.
6. Leave `connectors/jira/file_lock.py` unchanged (stable locking). Check: review.

Full detail: `.claude/skills/agnes-connectors/SKILL.md` and `docs/architecture.md`
→ *extract.duckdb Contract*, *_remote_attach table*.
