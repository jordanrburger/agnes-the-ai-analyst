### Added

- **Operating numbers for the people who run an instance, without Admin.** With the new `features.maintainer_ops` switch on (off by default; Postgres-backed instances only; turning it off takes effect at once, turning it on needs a restart) Agnes seeds a `Maintainer` group and an `agnes-ops` data package of eight aggregate tables, `agnes_ops_llm_daily`, `agnes_ops_sessions_daily`, `agnes_ops_actions_daily`, `agnes_ops_active_users_daily`, `agnes_ops_mcp_errors_daily`, `agnes_ops_extraction_runs_daily`, `agnes_ops_issues_daily` and `agnes_ops_users_summary`. They hold counts, sums, rates and latency percentiles per UTC day over the last 90 days (LLM spend and errors, session outcomes, tool and action counts, extraction runs, issue counts, active users, account counts), never a per-user row, an id or free text, and are read with `agnes query` like any other table. The group starts with no members: an admin adds a person or a service account with `agnes admin group add-member`, and the package can be granted to any other group. Chat and agent sessions can never query them.

### Internal

- The setup checklist on `/admin` no longer counts the seeded `agnes-ops` package or its grant as an admin's own, as it already did for `agnes-usage`.
