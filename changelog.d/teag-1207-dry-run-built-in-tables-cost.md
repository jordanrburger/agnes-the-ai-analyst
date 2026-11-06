### Fixed
- **A dry run on a built-in table is cheap again on Postgres.** `POST /api/query`
  with `dry_run: true` over `agnes_audit` and most other built-in tables no longer
  copies the rows it can read: on 900,000 audit rows it answers in about 0.2 s
  instead of about 5 s. It still refuses what a real run refuses, with the same
  text, and still enforces the 1,000,000-row cap. Tables whose column types depend
  on their values (`agnes_llm_calls`, `agnes_issues`) still copy them.
