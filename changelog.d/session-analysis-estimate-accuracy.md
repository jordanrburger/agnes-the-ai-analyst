### Fixed

- **The session-analysis backfill estimate no longer quotes under the real
  bill.** Its per-conversation token shape was set before the feature had
  ever run and assumed 2000 input tokens; real Claude Code transcripts
  measure 2889 on average and 2943 at the ceiling (the transcript clip means
  input saturates rather than trailing off), so a backfill quote came in
  about 10% under actual. Input is now sized above that measured ceiling,
  and output is priced at `MAX_RESPONSE_TOKENS` — the cap the extractor
  actually enforces — rather than at the largest response yet observed, so a
  verbose-but-valid response cannot come in over the quote. An operator
  sizing a spend should find the bill at or under the quote — the same
  posture `src/llm_pricing.py` takes when it prices an unknown model at the
  most expensive tier.
- **`POST /api/admin/session-analysis/run` no longer reports the chat corpus
  as started on a DuckDB instance.** `jobs` is one of the frozen
  DuckDB/Postgres repo pairs, so the enqueue succeeded and the work was only
  refused later by the handler — leaving the endpoint claiming it had started
  work that could never run. It now reports the corpus as skipped, with the
  reason, before queuing anything.

### Internal

- **`tests/test_sharepoint_crawler.py` no longer lets test order decide the
  result.** `FakeIngestor`'s registries are class-level on purpose, so they
  outlive the test that filled them; `crawl_env` reset them, but the tests
  driving the ingest helpers directly never requested it. A leftover
  `stable_id` made a first-ever ingest report `was_new=False`, so
  `TestIngestTransientRetry` passed in file order and failed on the CI shard
  where it landed after a test that had ingested the same id. Reset for every
  test in the module.
