### Changed
- **The read-only auto-allow switch says it needs Postgres.** The description
  and help of `chat_passthrough_read_only_autoallow` and its docs now state
  that the admin's read-only mark is stored only on the Postgres app-state
  backend, so on the legacy DuckDB backend every connected-service tool keeps
  asking even with the switch on.
