### Fixed
- **A query dry run on a built-in table (`agnes_sessions`, `agnes_audit`, ...)
  now refuses a statement the real run refuses before running it.**
  `POST /api/query` with `dry_run` used to answer 200 for a statement that
  names an unknown column or fails to bind, while the real run answered 400.
  The dry run now plans the statement over the same tables the real run
  reads, and returns the same 400 and message. As on other tables, an error
  that appears only while the statement runs, such as a failed `CAST`, is not
  caught by a dry run. A refused statement over built-in tables (a bind or run
  error, an access or row-cap refusal, or an interrupt) is now recorded as
  `query.dry_run` (dry run) or `query.internal` (real run) with an error
  result, the SQL hash and the tables, never the SQL text.
