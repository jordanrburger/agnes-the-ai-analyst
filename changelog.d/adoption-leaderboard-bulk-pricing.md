### Changed
- **The adoption leaderboard prices a whole page in one query per grain.**
  Each row called the per-user pricing read, and each of those did three
  reads — one a Python fold over that user's ENTIRE session list, because the
  windowed by-model split had no repository aggregate. A `limit=100` page
  therefore issued hundreds of sequential queries and a hundred unpaginated
  history reads. `usage.tokens_by_model_for_users` (both backends of the
  frozen `usage` pair, with a contract test) supplies the windowed
  `(user, model)` split directly, and `usage_stats.costs_for_users` prices
  the page from it. The per-model groups are priced and summed rather than a
  lump total being priced, because prices differ per model, and the bulk read
  selects the same SESSIONS the per-user pricing path does — no
  `REAL_SESSION_PREDICATE`, which belongs to the adoption reads that count
  activity and is applied by none of the four summary reads that price. With
  it, the leaderboard's cost column dropped a token-bearing `<synthetic>`
  placeholder the drill-down still priced, and one user showed two different
  costs for one window.
- **The bulk path keeps the drill-down's pricing GRAIN, not just its
  arithmetic.** Pricing a page from the session summaries alone would have
  changed the figure on a Postgres instance: the summaries carry one
  `primary_model` per session, while the per-user drill-down prefers the
  finer `usage_turns` split whenever that ledger accounts for exactly the
  tokens being reported. A session spanning two models would therefore have
  cost one thing on the leaderboard and another on the user's own page. The
  bulk path now applies the same reconciliation, decided per user rather than
  per page (`usage_turns.totals_by_model_for_users`, PG-only under the A3
  ratchet — a DuckDB instance issues the single summary read it always did and
  keeps the grain it always had). The reconciliation is deliberately the same
  as the drill-down's rather than a better one: it compares two aggregates
  that window on different columns, so equal totals do not prove the turn rows
  belong to the windowed sessions. That unsoundness is unchanged from before
  and is fixable only by moving both surfaces in one change; this one changes
  how many queries the page costs, not what it says.
